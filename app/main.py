"""FastAPI server, background scheduler, and web dashboard API."""

from __future__ import annotations

from contextlib import asynccontextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from apscheduler.schedulers.background import BackgroundScheduler
from fastapi import FastAPI, HTTPException
from fastapi.responses import HTMLResponse
from pydantic import BaseModel

from app import db
from app.config import (
    get_timezone,
    load_settings,
    load_weekly_schedule,
    save_settings,
    save_weekly_schedule,
)
from app.engine import run_cycle
from app.notifier import dispatch_ring_alert
from app.outlook_client import (
    complete_device_flow,
    get_access_token,
    start_device_flow,
)

STATIC_DIR = Path(__file__).resolve().parent / "static"
scheduler = BackgroundScheduler()


def _scheduled_job() -> None:
    try:
        run_cycle()
    except Exception as exc:
        print(f"[Scheduler] Cycle error: {exc}")


@asynccontextmanager
async def lifespan(_: FastAPI):
    db.init_db()
    settings = load_settings()
    interval = max(int(settings.get("check_interval_minutes", 5)), 1)
    scheduler.add_job(_scheduled_job, "interval", minutes=interval, id="reminder_cycle", replace_existing=True)
    scheduler.start()
    yield
    scheduler.shutdown(wait=False)


app = FastAPI(title="Galala Canvas + Outlook Reminder", lifespan=lifespan)


class SettingsUpdate(BaseModel):
    canvas_base_url: str | None = None
    canvas_api_token: str | None = None
    canvas_ics_url: str | None = None
    ms_client_id: str | None = None
    ms_tenant_id: str | None = None
    ntfy_topic: str | None = None
    ntfy_server: str | None = None
    telegram_bot_token: str | None = None
    telegram_chat_id: str | None = None
    callmebot_user: str | None = None
    remind_before_minutes: list[int] | None = None
    late_lecture_grace_minutes: int | None = None
    pc_sound_enabled: bool | None = None


@app.get("/", response_class=HTMLResponse)
def dashboard() -> str:
    index_file = STATIC_DIR / "index.html"
    return index_file.read_text(encoding="utf-8")


@app.get("/api/status")
def get_status() -> dict[str, Any]:
    cfg = load_settings()
    ms_connected = bool(
        cfg.get("ms_client_id") and get_access_token(cfg["ms_client_id"], cfg.get("ms_tenant_id", "common"))
    )
    canvas_mode = (
        "api_token"
        if cfg.get("canvas_base_url") and cfg.get("canvas_api_token")
        else ("ics_feed" if cfg.get("canvas_ics_url") else "not_configured")
    )
    return {
        "canvas_mode": canvas_mode,
        "outlook_connected": ms_connected,
        "ntfy_configured": bool(cfg.get("ntfy_topic")),
        "telegram_configured": bool(cfg.get("telegram_bot_token") and cfg.get("telegram_chat_id")),
        "callmebot_configured": bool(cfg.get("callmebot_user")),
        "settings": {
            "canvas_base_url": cfg.get("canvas_base_url", ""),
            "has_canvas_token": bool(cfg.get("canvas_api_token")),
            "has_canvas_ics": bool(cfg.get("canvas_ics_url")),
            "ms_client_id": cfg.get("ms_client_id", ""),
            "ms_tenant_id": cfg.get("ms_tenant_id", "common"),
            "ntfy_topic": cfg.get("ntfy_topic", ""),
            "ntfy_server": cfg.get("ntfy_server", "https://ntfy.sh"),
            "has_telegram": bool(cfg.get("telegram_bot_token") and cfg.get("telegram_chat_id")),
            "callmebot_user": cfg.get("callmebot_user", ""),
            "remind_before_minutes": cfg.get("remind_before_minutes", [1440, 120, 15]),
            "late_lecture_grace_minutes": cfg.get("late_lecture_grace_minutes", 5),
            "pc_sound_enabled": cfg.get("pc_sound_enabled", True),
        },
    }


@app.post("/api/settings")
def update_settings(payload: SettingsUpdate) -> dict[str, Any]:
    updates = {k: v for k, v in payload.model_dump().items() if v is not None}
    save_settings(updates)
    return {"status": "saved"}


class WeeklyLecture(BaseModel):
    weekday: int  # 0=Mon, 1=Tue, 2=Wed, 3=Thu, 4=Fri, 5=Sat, 6=Sun
    start_time: str  # HH:MM (24h), e.g. "09:00"
    title: str
    location: str = ""
    duration_minutes: int = 90


@app.get("/api/schedule")
def get_schedule() -> dict[str, Any]:
    return {"lectures": load_weekly_schedule()}


@app.post("/api/schedule")
def update_schedule(lectures: list[WeeklyLecture]) -> dict[str, Any]:
    saved = save_weekly_schedule([lec.model_dump() for lec in lectures])
    run_cycle()
    return {"status": "saved", "count": len(saved)}


@app.get("/api/events")
def get_events() -> dict[str, Any]:
    cfg = load_settings()
    tz = get_timezone(cfg)
    now = datetime.now(timezone.utc)
    raw_events = db.list_events()
    items = []
    for ev in raw_events:
        start_dt = datetime.fromisoformat(ev["start_at"])
        minutes_left = round((start_dt - now).total_seconds() / 60.0)
        if minutes_left < -120:
            continue
        items.append(
            {
                **ev,
                "local_time": start_dt.astimezone(tz).strftime("%a %d %b %Y, %I:%M %p"),
                "minutes_left": minutes_left,
            }
        )
    return {"events": items}


@app.post("/api/sync")
def trigger_sync() -> dict[str, Any]:
    return run_cycle()


@app.post("/api/test-ring")
def test_ring() -> dict[str, Any]:
    cfg = load_settings()
    channels = dispatch_ring_alert(
        cfg,
        title="تجربة تنبيه — منبّه جامعة الجلالة",
        message="التنبيه شغال بنجاح! أي كويز أو أسايمنت أو محاضرة متأخر عليها هتبعتلك رسالة هنا على طول.",
        urgent=True,
    )
    if not channels:
        raise HTTPException(
            status_code=400,
            detail="No notification channels configured yet. Add an ntfy topic or Telegram bot first.",
        )
    return {"status": "sent", "channels": channels}


@app.post("/api/outlook/login/start")
def outlook_login_start() -> dict[str, Any]:
    cfg = load_settings()
    client_id = cfg.get("ms_client_id", "").strip()
    if not client_id:
        raise HTTPException(status_code=400, detail="Set ms_client_id in settings first.")
    try:
        return start_device_flow(client_id, cfg.get("ms_tenant_id", "common"))
    except Exception as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.post("/api/outlook/login/complete")
def outlook_login_complete() -> dict[str, Any]:
    try:
        return complete_device_flow()
    except Exception as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
