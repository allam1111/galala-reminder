"""Canvas LMS client supporting both REST API Token and .ics Calendar Feed."""

from __future__ import annotations

import hashlib
from datetime import date, datetime, timedelta, timezone
from typing import Any

import requests
from icalendar import Calendar

from app.config import get_timezone


def classify_event_type(title: str, raw_type: str = "") -> str:
    """Classify an event as project, quiz, assignment, lecture, or event."""
    text = f"{title} {raw_type}".lower()
    if any(k in text for k in ("project", "capstone", "graduation", "بروجكت", "مشروع")):
        return "project"
    if any(k in text for k in ("quiz", "exam", "midterm", "final", "test", "كويز", "امتحان")):
        return "quiz"
    if any(k in text for k in ("assignment", "homework", "hw", "task", "submission", "واجب")):
        return "assignment"
    if any(k in text for k in ("lecture", "section", "lab", "tutorial", "class", "session", "محاضرة", "سكشن")):
        return "lecture"
    return "event"


def _to_utc_iso(value: Any, tz_fallback: timezone | Any = timezone.utc) -> str:
    """Convert datetime/date/ISO string into a UTC ISO-8601 string."""
    if value is None:
        return ""
    if isinstance(value, str):
        dt = datetime.fromisoformat(value.replace("Z", "+00:00"))
    elif isinstance(value, datetime):
        dt = value
    elif isinstance(value, date):
        dt = datetime(value.year, value.month, value.day, 23, 59, tzinfo=tz_fallback)
    else:
        return ""

    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=tz_fallback)
    return dt.astimezone(timezone.utc).isoformat()


def fetch_canvas_api_events(base_url: str, token: str) -> list[dict[str, Any]]:
    """Fetch upcoming events, assignments, and quizzes from Canvas REST API."""
    base = base_url.rstrip("/")
    headers = {"Authorization": f"Bearer {token}"}
    events_by_id: dict[str, dict[str, Any]] = {}

    now = datetime.now(timezone.utc)
    start_str = (now - timedelta(hours=2)).strftime("%Y-%m-%dT%H:%M:%SZ")
    end_str = (now + timedelta(days=21)).strftime("%Y-%m-%dT%H:%M:%SZ")

    endpoints = [
        f"{base}/api/v1/users/self/upcoming_events",
        f"{base}/api/v1/calendar_events?all_events=true&start_date={start_str}&end_date={end_str}&per_page=50",
        f"{base}/api/v1/calendar_events?type=assignment&all_events=true&start_date={start_str}&end_date={end_str}&per_page=50",
    ]

    for url in endpoints:
        resp = requests.get(url, headers=headers, timeout=20)
        resp.raise_for_status()
        items = resp.json()
        if not isinstance(items, list):
            continue
        for item in items:
            raw_id = str(item.get("id") or item.get("assignment", {}).get("id") or "")
            if not raw_id:
                continue
            event_id = f"canvas_api_{raw_id}"
            title = (item.get("title") or "Untitled Canvas Event").strip()
            assignment = item.get("assignment") or {}
            start_raw = (
                assignment.get("due_at")
                or item.get("start_at")
                or item.get("end_at")
            )
            end_raw = item.get("end_at") or start_raw
            start_iso = _to_utc_iso(start_raw)
            if not start_iso:
                continue
            end_iso = _to_utc_iso(end_raw)

            raw_type = item.get("type", "")
            if assignment.get("is_quiz_assignment"):
                raw_type = "quiz"
            elif assignment:
                raw_type = "assignment"

            events_by_id[event_id] = {
                "id": event_id,
                "source": "canvas_api",
                "event_type": classify_event_type(title, raw_type),
                "title": title,
                "course": item.get("context_name", ""),
                "description": (item.get("description") or "")[:500],
                "start_at": start_iso,
                "end_at": end_iso,
                "url": item.get("html_url", ""),
            }

    # Also pull To-Do items (catches unsubmitted assignments/quizzes)
    todo_resp = requests.get(f"{base}/api/v1/users/self/todo", headers=headers, timeout=20)
    if todo_resp.ok:
        for item in todo_resp.json():
            assignment = item.get("assignment") or {}
            due_at = assignment.get("due_at")
            if not due_at:
                continue
            raw_id = str(assignment.get("id") or "")
            if not raw_id:
                continue
            event_id = f"canvas_todo_{raw_id}"
            if any(k.endswith(f"_{raw_id}") for k in events_by_id):
                continue
            title = (assignment.get("name") or item.get("type", "Canvas Task")).strip()
            start_iso = _to_utc_iso(due_at)
            raw_type = "quiz" if assignment.get("is_quiz_assignment") else "assignment"
            events_by_id[event_id] = {
                "id": event_id,
                "source": "canvas_api",
                "event_type": classify_event_type(title, raw_type),
                "title": title,
                "course": item.get("context_name", ""),
                "description": "",
                "start_at": start_iso,
                "end_at": start_iso,
                "url": item.get("html_url") or assignment.get("html_url", ""),
            }

    # Also pull assignments directly from each active course (catches items missing from Calendar)
    courses_resp = requests.get(
        f"{base}/api/v1/courses?enrollment_state=active&per_page=30",
        headers=headers,
        timeout=20,
    )
    if courses_resp.ok:
        for course in courses_resp.json():
            cid = course.get("id")
            cname = course.get("name", "")
            if not cid:
                continue
            assign_resp = requests.get(
                f"{base}/api/v1/courses/{cid}/assignments?include[]=submission&per_page=50",
                headers=headers,
                timeout=20,
            )
            if not assign_resp.ok:
                continue
            for a in assign_resp.json():
                raw_id = str(a.get("id") or "")
                submission = a.get("submission") or {}
                workflow = submission.get("workflow_state", "unsubmitted")
                is_submitted = workflow in ("submitted", "graded")
                due_raw = a.get("due_at") or a.get("lock_at") or a.get("unlock_at")
                if not raw_id or not due_raw:
                    continue
                if any(k.endswith(f"_{raw_id}") for k in events_by_id):
                    continue
                event_id = f"canvas_assign_{raw_id}"
                title = (a.get("name") or "Canvas Assignment").strip()
                start_iso = _to_utc_iso(due_raw)
                raw_type = "quiz" if a.get("is_quiz_assignment") else "assignment"
                events_by_id[event_id] = {
                    "id": event_id,
                    "source": "canvas_api",
                    "event_type": classify_event_type(title, raw_type),
                    "title": title,
                    "course": cname,
                    "description": f"submitted={is_submitted}",
                    "start_at": start_iso,
                    "end_at": start_iso,
                    "url": a.get("html_url", ""),
                }

    return list(events_by_id.values())


def fetch_canvas_ics_events(ics_url: str, settings: dict[str, Any] | None = None) -> list[dict[str, Any]]:
    """Fetch and parse events from a Canvas .ics Calendar Feed URL."""
    resp = requests.get(ics_url, timeout=20)
    resp.raise_for_status()

    cal = Calendar.from_ical(resp.content)
    tz = get_timezone(settings)
    now = datetime.now(timezone.utc)
    horizon = now + timedelta(days=21)
    cutoff = now - timedelta(hours=3)

    results: list[dict[str, Any]] = []
    for component in cal.walk():
        if component.name != "VEVENT":
            continue
        summary = str(component.get("summary", "Canvas Event")).strip()
        dtstart_prop = component.get("dtstart")
        if not dtstart_prop:
            continue
        start_iso = _to_utc_iso(dtstart_prop.dt, tz)
        if not start_iso:
            continue

        start_dt = datetime.fromisoformat(start_iso)
        if start_dt < cutoff or start_dt > horizon:
            continue

        dtend_prop = component.get("dtend")
        end_iso = _to_utc_iso(dtend_prop.dt, tz) if dtend_prop else start_iso

        uid = str(component.get("uid") or "")
        if not uid:
            uid = hashlib.sha1(f"{summary}:{start_iso}".encode("utf-8")).hexdigest()[:16]

        results.append(
            {
                "id": f"canvas_ics_{uid}",
                "source": "canvas_ics",
                "event_type": classify_event_type(summary),
                "title": summary,
                "course": "",
                "description": str(component.get("description", ""))[:500],
                "start_at": start_iso,
                "end_at": end_iso,
                "url": str(component.get("url", "")),
            }
        )

    return results


def fetch_all_canvas_events(settings: dict[str, Any]) -> list[dict[str, Any]]:
    """Fetch Canvas events using configured API Token and/or .ics feed."""
    base_url = settings.get("canvas_base_url", "").strip()
    token = settings.get("canvas_api_token", "").strip()
    ics_url = settings.get("canvas_ics_url", "").strip()

    if base_url and token:
        return fetch_canvas_api_events(base_url, token)
    if ics_url:
        return fetch_canvas_ics_events(ics_url, settings)
    return []


def fetch_canvas_messages(base_url: str, token: str) -> list[dict[str, Any]]:
    """Fetch unread Canvas inbox messages and recent course announcements."""
    if not base_url or not token:
        return []
    base = base_url.rstrip("/")
    headers = {"Authorization": f"Bearer {token}"}
    messages: list[dict[str, Any]] = []

    # 1. Unread Inbox Conversations
    conv_resp = requests.get(
        f"{base}/api/v1/conversations?scope=unread&per_page=10",
        headers=headers,
        timeout=20,
    )
    if conv_resp.ok:
        for conv in conv_resp.json():
            conv_id = str(conv.get("id") or "")
            if not conv_id:
                continue
            messages.append(
                {
                    "id": f"canvas_msg_{conv_id}",
                    "source": "canvas_inbox",
                    "title": (conv.get("subject") or "رسالة جديدة على كانفاس").strip(),
                    "body": (conv.get("last_message") or "")[:300],
                    "url": f"{base}/conversations",
                }
            )

    # 2. Recent Announcements / Activity Stream
    stream_resp = requests.get(
        f"{base}/api/v1/users/self/activity_stream?only_active_courses=true&per_page=15",
        headers=headers,
        timeout=20,
    )
    if stream_resp.ok:
        for item in stream_resp.json():
            if item.get("type") not in ("Announcement", "Message", "Conversation"):
                continue
            item_id = str(item.get("id") or "")
            if not item_id:
                continue
            messages.append(
                {
                    "id": f"canvas_stream_{item_id}",
                    "source": "canvas_announcement",
                    "title": (item.get("title") or "إعلان جديد على كانفاس").strip(),
                    "body": (item.get("message") or "")[:300],
                    "url": item.get("html_url") or base,
                }
            )

    return messages
