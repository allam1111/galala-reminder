"""Configuration management backed by .env and local settings.json."""

from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

from dotenv import load_dotenv

BASE_DIR = Path(__file__).resolve().parent.parent
ENV_PATH = BASE_DIR / ".env"
SETTINGS_PATH = BASE_DIR / "data" / "settings.json"
WEEKLY_SCHEDULE_PATH = BASE_DIR / "data" / "weekly_schedule.json"
DB_PATH = BASE_DIR / "data" / "reminder.db"
MS_TOKEN_CACHE_PATH = BASE_DIR / "data" / "ms_token_cache.json"

load_dotenv(ENV_PATH)

DEFAULT_SETTINGS: dict[str, Any] = {
    "canvas_base_url": os.getenv("CANVAS_BASE_URL", "").strip().rstrip("/"),
    "canvas_api_token": os.getenv("CANVAS_API_TOKEN", "").strip(),
    "canvas_ics_url": os.getenv("CANVAS_ICS_URL", "").strip(),
    "ms_client_id": os.getenv("MS_CLIENT_ID", "").strip(),
    "ms_tenant_id": os.getenv("MS_TENANT_ID", "common").strip() or "common",
    "ntfy_topic": os.getenv("NTFY_TOPIC", "").strip(),
    "ntfy_server": os.getenv("NTFY_SERVER", "https://ntfy.sh").strip().rstrip("/"),
    "telegram_bot_token": os.getenv("TELEGRAM_BOT_TOKEN", "").strip(),
    "telegram_chat_id": os.getenv("TELEGRAM_CHAT_ID", "").strip(),
    "callmebot_user": os.getenv("CALLMEBOT_USER", "").strip(),
    "remind_before_minutes": [
        int(x.strip())
        for x in os.getenv("REMIND_BEFORE_MINUTES", "1440,120,15,10").split(",")
        if x.strip().isdigit()
    ],
    "late_lecture_grace_minutes": int(os.getenv("LATE_LECTURE_GRACE_MINUTES", "5")),
    "check_interval_minutes": int(os.getenv("CHECK_INTERVAL_MINUTES", "2")),
    "timezone": os.getenv("TIMEZONE", "Africa/Cairo").strip() or "Africa/Cairo",
    "pc_sound_enabled": os.getenv("PC_SOUND_ENABLED", "true").lower() == "true",
}


def ensure_data_dir() -> None:
    """Ensure the local data directory exists."""
    (BASE_DIR / "data").mkdir(parents=True, exist_ok=True)


def load_settings() -> dict[str, Any]:
    """Load settings from data/settings.json merged with defaults and .env."""
    ensure_data_dir()
    settings = dict(DEFAULT_SETTINGS)
    if SETTINGS_PATH.exists():
        try:
            saved = json.loads(SETTINGS_PATH.read_text(encoding="utf-8"))
            if isinstance(saved, dict):
                for key, value in saved.items():
                    if value not in (None, ""):
                        settings[key] = value
        except (json.JSONDecodeError, OSError):
            pass
    return settings


def save_settings(updates: dict[str, Any]) -> dict[str, Any]:
    """Persist settings updates to data/settings.json."""
    ensure_data_dir()
    current = load_settings()
    for key, value in updates.items():
        if key in DEFAULT_SETTINGS:
            current[key] = value
    SETTINGS_PATH.write_text(
        json.dumps(current, indent=2, ensure_ascii=False),
        encoding="utf-8",
    )
    return current


def get_timezone(settings: dict[str, Any] | None = None) -> ZoneInfo:
    """Return the configured ZoneInfo object, defaulting to Africa/Cairo."""
    tz_name = (settings or load_settings()).get("timezone", "Africa/Cairo")
    try:
        return ZoneInfo(tz_name)
    except Exception:
        return ZoneInfo("Africa/Cairo")


def load_weekly_schedule() -> list[dict[str, Any]]:
    """Load recurring weekly lectures from data/weekly_schedule.json."""
    ensure_data_dir()
    if not WEEKLY_SCHEDULE_PATH.exists():
        return []
    try:
        data = json.loads(WEEKLY_SCHEDULE_PATH.read_text(encoding="utf-8"))
        return data if isinstance(data, list) else []
    except (json.JSONDecodeError, OSError):
        return []


def save_weekly_schedule(items: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Save recurring weekly lectures to data/weekly_schedule.json."""
    ensure_data_dir()
    WEEKLY_SCHEDULE_PATH.write_text(
        json.dumps(items, indent=2, ensure_ascii=False),
        encoding="utf-8",
    )
    return items
