"""Microsoft Outlook / Graph API client using MSAL Device Code Flow."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Any

import msal
import requests

from app.canvas_client import classify_event_type
from app.config import MS_TOKEN_CACHE_PATH, ensure_data_dir

GRAPH_SCOPES = ["Calendars.ReadWrite", "Mail.Read"]
GRAPH_BASE = "https://graph.microsoft.com/v1.0"

_pending_flow: dict[str, Any] | None = None


def _load_cache() -> msal.SerializableTokenCache:
    ensure_data_dir()
    cache = msal.SerializableTokenCache()
    if MS_TOKEN_CACHE_PATH.exists():
        cache.deserialize(MS_TOKEN_CACHE_PATH.read_text(encoding="utf-8"))
    return cache


def _save_cache(cache: msal.SerializableTokenCache) -> None:
    if cache.has_state_changed:
        ensure_data_dir()
        MS_TOKEN_CACHE_PATH.write_text(cache.serialize(), encoding="utf-8")


def _build_app(client_id: str, tenant_id: str, cache: msal.SerializableTokenCache) -> msal.PublicClientApplication:
    authority = f"https://login.microsoftonline.com/{tenant_id or 'common'}"
    return msal.PublicClientApplication(
        client_id=client_id,
        authority=authority,
        token_cache=cache,
    )


def get_access_token(client_id: str, tenant_id: str = "common") -> str | None:
    """Silently acquire a cached Microsoft Graph access token if signed in."""
    if not client_id:
        return None
    cache = _load_cache()
    app = _build_app(client_id, tenant_id, cache)
    accounts = app.get_accounts()
    if not accounts:
        return None
    result = app.acquire_token_silent(GRAPH_SCOPES, account=accounts[0])
    _save_cache(cache)
    if result and "access_token" in result:
        return result["access_token"]
    return None


def start_device_flow(client_id: str, tenant_id: str = "common") -> dict[str, Any]:
    """Initiate MSAL Device Code Flow so the user can sign in via browser."""
    global _pending_flow
    cache = _load_cache()
    app = _build_app(client_id, tenant_id, cache)
    flow = app.initiate_device_flow(scopes=GRAPH_SCOPES)
    if "user_code" not in flow:
        raise RuntimeError(flow.get("error_description", "Failed to start Microsoft device flow."))
    _pending_flow = {"flow": flow, "client_id": client_id, "tenant_id": tenant_id}
    return {
        "user_code": flow["user_code"],
        "verification_uri": flow["verification_uri"],
        "message": flow.get("message", ""),
        "expires_in": flow.get("expires_in", 900),
    }


def complete_device_flow() -> dict[str, Any]:
    """Complete the pending MSAL Device Code Flow and save token cache."""
    global _pending_flow
    if not _pending_flow:
        raise RuntimeError("No active Microsoft login flow. Start login first.")
    cache = _load_cache()
    app = _build_app(_pending_flow["client_id"], _pending_flow["tenant_id"], cache)
    result = app.acquire_token_by_device_flow(_pending_flow["flow"])
    _save_cache(cache)
    if "access_token" not in result:
        raise RuntimeError(result.get("error_description", "Microsoft login was not completed."))
    _pending_flow = None
    account = (result.get("id_token_claims") or {}).get("preferred_username", "Connected")
    return {"status": "connected", "account": account}


def fetch_outlook_events(client_id: str, tenant_id: str = "common") -> list[dict[str, Any]]:
    """Fetch upcoming events (e.g. lectures) from Outlook Calendar."""
    token = get_access_token(client_id, tenant_id)
    if not token:
        return []

    now = datetime.now(timezone.utc)
    start_dt = (now - timedelta(hours=2)).strftime("%Y-%m-%dT%H:%M:%SZ")
    end_dt = (now + timedelta(days=14)).strftime("%Y-%m-%dT%H:%M:%SZ")

    headers = {
        "Authorization": f"Bearer {token}",
        "Prefer": 'outlook.timezone="UTC"',
    }
    url = (
        f"{GRAPH_BASE}/me/calendarview"
        f"?startDateTime={start_dt}&endDateTime={end_dt}&$top=50&$orderby=start/dateTime"
    )
    resp = requests.get(url, headers=headers, timeout=20)
    resp.raise_for_status()

    results: list[dict[str, Any]] = []
    for item in resp.json().get("value", []):
        ev_id = item.get("id", "")
        subject = (item.get("subject") or "Outlook Event").strip()
        if subject.startswith("[Canvas]"):
            continue
        start_raw = (item.get("start") or {}).get("dateTime", "")
        end_raw = (item.get("end") or {}).get("dateTime", "")
        if not start_raw:
            continue
        start_iso = datetime.fromisoformat(start_raw).replace(tzinfo=timezone.utc).isoformat()
        end_iso = (
            datetime.fromisoformat(end_raw).replace(tzinfo=timezone.utc).isoformat()
            if end_raw
            else start_iso
        )
        results.append(
            {
                "id": f"outlook_{ev_id}",
                "source": "outlook",
                "event_type": classify_event_type(subject, "lecture"),
                "title": subject,
                "course": (item.get("location") or {}).get("displayName", ""),
                "description": (item.get("bodyPreview") or "")[:300],
                "start_at": start_iso,
                "end_at": end_iso,
                "url": item.get("webLink", ""),
            }
        )
    return results


def create_outlook_event(
    client_id: str,
    tenant_id: str,
    event: dict[str, Any],
) -> str | None:
    """Create a Canvas event in Outlook Calendar with a reminder."""
    token = get_access_token(client_id, tenant_id)
    if not token:
        return None

    start_iso = event["start_at"].replace("+00:00", "Z")
    end_iso = (event.get("end_at") or event["start_at"]).replace("+00:00", "Z")
    prefix = f"[Canvas {event['event_type'].title()}]"
    payload = {
        "subject": f"{prefix} {event['title']}",
        "body": {
            "contentType": "Text",
            "content": f"Course: {event.get('course', '')}\nLink: {event.get('url', '')}\n\n{event.get('description', '')}",
        },
        "start": {"dateTime": start_iso.rstrip("Z"), "timeZone": "UTC"},
        "end": {"dateTime": end_iso.rstrip("Z"), "timeZone": "UTC"},
        "isReminderOn": True,
        "reminderMinutesBeforeStart": 60,
    }
    resp = requests.post(
        f"{GRAPH_BASE}/me/events",
        headers={"Authorization": f"Bearer {token}", "Content-Type": "application/json"},
        json=payload,
        timeout=20,
    )
    resp.raise_for_status()
    return resp.json().get("id")


def fetch_outlook_unread_emails(
    client_id: str, tenant_id: str = "common"
) -> list[dict[str, Any]]:
    """Fetch recent unread emails from Outlook Inbox."""
    token = get_access_token(client_id, tenant_id)
    if not token:
        return []

    headers = {"Authorization": f"Bearer {token}"}
    url = (
        f"{GRAPH_BASE}/me/mailFolders/inbox/messages"
        "?$filter=isRead eq false&$top=10&$orderby=receivedDateTime desc"
        "&$select=id,subject,bodyPreview,from,webLink"
    )
    resp = requests.get(url, headers=headers, timeout=20)
    resp.raise_for_status()

    emails: list[dict[str, Any]] = []
    for item in resp.json().get("value", []):
        msg_id = item.get("id", "")
        if not msg_id:
            continue
        sender = ((item.get("from") or {}).get("emailAddress") or {}).get("name", "")
        emails.append(
            {
                "id": f"outlook_mail_{msg_id}",
                "source": "outlook_mail",
                "title": (item.get("subject") or "إيميل جديد").strip(),
                "sender": sender,
                "body": (item.get("bodyPreview") or "")[:300],
                "url": item.get("webLink", ""),
            }
        )
    return emails
