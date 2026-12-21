"""Core sync and reminder evaluation engine."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Any

from app import db
from app.canvas_client import fetch_all_canvas_events, fetch_canvas_messages
from app.config import get_timezone, load_settings, load_weekly_schedule
from app.notifier import dispatch_ring_alert
from app.outlook_client import (
    create_outlook_event,
    fetch_outlook_events,
    fetch_outlook_unread_emails,
    get_access_token,
)


def _format_local_time(iso_str: str, settings: dict[str, Any]) -> str:
    dt = datetime.fromisoformat(iso_str).astimezone(get_timezone(settings))
    return dt.strftime("%a %d %b, %I:%M %p")


def _expand_weekly_lectures(settings: dict[str, Any]) -> list[dict[str, Any]]:
    """Generate upcoming lecture events for the next 7 days from weekly_schedule.json."""
    schedule = load_weekly_schedule()
    if not schedule:
        return []
    tz = get_timezone(settings)
    today_local = datetime.now(tz).date()
    events: list[dict[str, Any]] = []

    for offset in range(7):
        day = today_local + timedelta(days=offset)
        weekday = day.weekday()  # 0=Mon .. 6=Sun
        for idx, item in enumerate(schedule):
            if int(item.get("weekday", -1)) != weekday:
                continue
            time_str = (item.get("start_time") or "").strip()
            if ":" not in time_str:
                continue
            hour, minute = [int(p) for p in time_str.split(":", 1)]
            start_local = datetime(day.year, day.month, day.day, hour, minute, tzinfo=tz)
            start_utc = start_local.astimezone(timezone.utc)
            end_utc = start_utc + timedelta(minutes=int(item.get("duration_minutes", 90)))
            title = (item.get("title") or "محاضرة").strip()
            events.append(
                {
                    "id": f"weekly_{day.isoformat()}_{idx}_{hour:02d}{minute:02d}",
                    "source": "weekly_schedule",
                    "event_type": "lecture",
                    "title": title,
                    "course": item.get("location", ""),
                    "description": "محاضرة من الجدول الأسبوعي",
                    "start_at": start_utc.isoformat(),
                    "end_at": end_utc.isoformat(),
                    "url": "",
                }
            )
    return events


def sync_all_sources(settings: dict[str, Any] | None = None) -> dict[str, Any]:
    """Pull events from Canvas, Outlook, and weekly schedule, and sync Canvas -> Outlook."""
    cfg = settings or load_settings()
    db.init_db()

    canvas_events: list[dict[str, Any]] = []
    outlook_events: list[dict[str, Any]] = []
    weekly_events: list[dict[str, Any]] = _expand_weekly_lectures(cfg)
    errors: list[str] = []

    try:
        canvas_events = fetch_all_canvas_events(cfg)
    except Exception as exc:
        errors.append(f"Canvas sync error: {exc}")

    ms_client_id = cfg.get("ms_client_id", "").strip()
    ms_tenant_id = cfg.get("ms_tenant_id", "common").strip()
    if ms_client_id and get_access_token(ms_client_id, ms_tenant_id):
        try:
            outlook_events = fetch_outlook_events(ms_client_id, ms_tenant_id)
        except Exception as exc:
            errors.append(f"Outlook fetch error: {exc}")

    all_events = canvas_events + outlook_events + weekly_events
    if all_events:
        db.upsert_events(all_events)

    # Sync Canvas events into Outlook Calendar if connected
    synced_to_outlook = 0
    if ms_client_id and get_access_token(ms_client_id, ms_tenant_id):
        stored = db.list_events()
        for ev in stored:
            if ev["source"].startswith("canvas") and not ev["synced_to_outlook"]:
                try:
                    outlook_id = create_outlook_event(ms_client_id, ms_tenant_id, ev)
                    if outlook_id:
                        db.mark_outlook_synced(ev["id"], outlook_id)
                        synced_to_outlook += 1
                except Exception as exc:
                    errors.append(f"Outlook push error ({ev['title']}): {exc}")

    return {
        "canvas_count": len(canvas_events),
        "outlook_count": len(outlook_events),
        "synced_to_outlook": synced_to_outlook,
        "errors": errors,
    }


def _event_type_ar(event_type: str) -> str:
    return {
        "project": "بروجكت",
        "quiz": "كويز",
        "assignment": "أسايمنت",
        "lecture": "محاضرة",
        "event": "موعد",
    }.get(event_type, "موعد")


def _is_project_text(text: str) -> bool:
    low = text.lower()
    return any(k in low for k in ("project", "capstone", "بروجكت", "مشروع"))


def evaluate_and_notify(settings: dict[str, Any] | None = None) -> dict[str, Any]:
    """Check stored events for upcoming deadlines or late lectures and send alerts."""
    cfg = settings or load_settings()
    db.init_db()
    now = datetime.now(timezone.utc)
    thresholds = sorted(cfg.get("remind_before_minutes", [1440, 120, 15, 10]), reverse=True)
    late_grace = int(cfg.get("late_lecture_grace_minutes", 5))
    check_interval = max(int(cfg.get("check_interval_minutes", 2)), 2)

    events = db.list_events()
    alerts_sent: list[dict[str, str]] = []

    for ev in events:
        start_dt = datetime.fromisoformat(ev["start_at"])
        minutes_until = (start_dt - now).total_seconds() / 60.0
        local_time_str = _format_local_time(ev["start_at"], cfg)
        type_label = _event_type_ar(ev["event_type"])

        # 1. Upcoming reminders (before start/due time)
        for mins in thresholds:
            window = max(check_interval + 2, 6)
            if 0 < minutes_until <= mins and minutes_until >= max(0, mins - window):
                alert_key = f"{ev['id']}:before:{mins}"
                if not db.has_alert_been_sent(alert_key):
                    time_str = (
                        f"{int(mins // 60)} ساعة" if mins >= 60 else f"{mins} دقيقة"
                    )
                    title = (
                        f"🚀🔥 بروجكت مهم يا محمد بعد {time_str}: {ev['title']}"
                        if ev["event_type"] == "project"
                        else f"عندك {type_label} يا محمد بعد {time_str}: {ev['title']}"
                    )
                    msg = (
                        f"المادة / المكان: {ev.get('course') or 'جامعة الجلالة'}\n"
                        f"الموعد: {local_time_str}\n"
                        f"باقي حوالي: {int(minutes_until)} دقيقة"
                    )
                    channels = dispatch_ring_alert(
                        cfg, title=title, message=msg, click_url=ev.get("url", ""), urgent=(mins <= 120)
                    )
                    if channels:
                        db.record_sent_alert(alert_key, ev["id"], f"before_{mins}", ",".join(channels))
                        alerts_sent.append({"event": ev["title"], "kind": f"before_{mins}m"})

        # 2. Late-for-lecture alert (0 to 30 min after lecture start)
        if ev["event_type"] == "lecture":
            minutes_late = -minutes_until
            if late_grace <= minutes_late <= 30:
                alert_key = f"{ev['id']}:late_lecture"
                if not db.has_alert_been_sent(alert_key):
                    title = f"متأخر على المحاضرة يا محمد ({int(minutes_late)} دقيقة): {ev['title']}"
                    msg = (
                        f"المحاضرة بدأت الساعة {local_time_str}!\n"
                        f"المادة / المكان: {ev.get('course') or 'راجع Outlook أو Canvas'}"
                    )
                    channels = dispatch_ring_alert(
                        cfg, title=title, message=msg, click_url=ev.get("url", ""), urgent=True
                    )
                    if channels:
                        db.record_sent_alert(alert_key, ev["id"], "late_lecture", ",".join(channels))
                        alerts_sent.append({"event": ev["title"], "kind": "late_lecture"})

    # 3. Instant alerts for new Canvas messages/announcements & Outlook emails
    base_url = cfg.get("canvas_base_url", "").strip()
    token = cfg.get("canvas_api_token", "").strip()
    if base_url and token:
        try:
            for item in fetch_canvas_messages(base_url, token):
                alert_key = f"msg:{item['id']}"
                if not db.has_alert_been_sent(alert_key):
                    is_proj = _is_project_text(f"{item['title']} {item['body']}")
                    title = (
                        f"🚀🔥 رسالة بروجكت جديدة على كانفاس يا محمد: {item['title']}"
                        if is_proj
                        else f"رسالة جديدة على كانفاس يا محمد: {item['title']}"
                    )
                    msg = f"{item['body']}\n{item.get('url', '')}".strip()
                    channels = dispatch_ring_alert(cfg, title=title, message=msg, urgent=True)
                    if channels:
                        db.record_sent_alert(alert_key, item["id"], "canvas_msg", ",".join(channels))
                        alerts_sent.append({"event": item["title"], "kind": "canvas_msg"})
        except Exception:
            pass

    ms_client_id = cfg.get("ms_client_id", "").strip()
    ms_tenant_id = cfg.get("ms_tenant_id", "common").strip()
    if ms_client_id and get_access_token(ms_client_id, ms_tenant_id):
        try:
            for mail in fetch_outlook_unread_emails(ms_client_id, ms_tenant_id):
                alert_key = f"mail:{mail['id']}"
                if not db.has_alert_been_sent(alert_key):
                    is_proj = _is_project_text(f"{mail['title']} {mail['body']}")
                    title = (
                        f"🚀🔥 رسالة بروجكت جديدة على أوت لوك يا محمد: {mail['title']}"
                        if is_proj
                        else f"رسالة جديدة على أوت لوك يا محمد: {mail['title']}"
                    )
                    msg = f"من: {mail.get('sender', '')}\n{mail['body']}".strip()
                    channels = dispatch_ring_alert(cfg, title=title, message=msg, urgent=True)
                    if channels:
                        db.record_sent_alert(alert_key, mail["id"], "outlook_mail", ",".join(channels))
                        alerts_sent.append({"event": mail["title"], "kind": "outlook_mail"})
        except Exception:
            pass

    return {"alerts_sent": alerts_sent}


def run_cycle(settings: dict[str, Any] | None = None) -> dict[str, Any]:
    """Run a full sync + reminder evaluation cycle."""
    cfg = settings or load_settings()
    sync_result = sync_all_sources(cfg)
    notify_result = evaluate_and_notify(cfg)
    return {**sync_result, **notify_result}
