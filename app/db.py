"""SQLite storage for synced events and sent-alert deduplication."""

from __future__ import annotations

import sqlite3
from contextlib import contextmanager
from datetime import datetime, timezone
from typing import Any, Iterator

from app.config import DB_PATH, ensure_data_dir


def init_db() -> None:
    """Initialize SQLite tables if they do not exist."""
    ensure_data_dir()
    with get_conn() as conn:
        conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS events (
                id TEXT PRIMARY KEY,
                source TEXT NOT NULL,
                event_type TEXT NOT NULL,
                title TEXT NOT NULL,
                course TEXT DEFAULT '',
                description TEXT DEFAULT '',
                start_at TEXT NOT NULL,
                end_at TEXT DEFAULT '',
                url TEXT DEFAULT '',
                synced_to_outlook INTEGER DEFAULT 0,
                outlook_event_id TEXT DEFAULT '',
                updated_at TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS sent_alerts (
                alert_key TEXT PRIMARY KEY,
                event_id TEXT NOT NULL,
                alert_kind TEXT NOT NULL,
                channel TEXT NOT NULL,
                sent_at TEXT NOT NULL
            );
            """
        )


@contextmanager
def get_conn() -> Iterator[sqlite3.Connection]:
    """Yield a SQLite connection with row_factory set to sqlite3.Row."""
    ensure_data_dir()
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    try:
        yield conn
        conn.commit()
    finally:
        conn.close()


def upsert_events(events: list[dict[str, Any]]) -> None:
    """Insert or update normalized events while preserving Outlook sync state."""
    now_iso = datetime.now(timezone.utc).isoformat()
    with get_conn() as conn:
        for ev in events:
            conn.execute(
                """
                INSERT INTO events (
                    id, source, event_type, title, course, description,
                    start_at, end_at, url, updated_at
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(id) DO UPDATE SET
                    source = excluded.source,
                    event_type = excluded.event_type,
                    title = excluded.title,
                    course = excluded.course,
                    description = excluded.description,
                    start_at = excluded.start_at,
                    end_at = excluded.end_at,
                    url = excluded.url,
                    updated_at = excluded.updated_at
                """,
                (
                    ev["id"],
                    ev["source"],
                    ev["event_type"],
                    ev["title"],
                    ev.get("course", ""),
                    ev.get("description", ""),
                    ev["start_at"],
                    ev.get("end_at", ""),
                    ev.get("url", ""),
                    now_iso,
                ),
            )


def list_events() -> list[dict[str, Any]]:
    """Return all stored events ordered by start_at ascending."""
    with get_conn() as conn:
        rows = conn.execute(
            "SELECT * FROM events ORDER BY start_at ASC"
        ).fetchall()
    return [dict(r) for r in rows]


def mark_outlook_synced(event_id: str, outlook_event_id: str) -> None:
    """Mark an event as synced to Outlook Calendar."""
    with get_conn() as conn:
        conn.execute(
            """
            UPDATE events
            SET synced_to_outlook = 1, outlook_event_id = ?
            WHERE id = ?
            """,
            (outlook_event_id, event_id),
        )


def has_alert_been_sent(alert_key: str) -> bool:
    """Check whether a given alert key has already been dispatched."""
    with get_conn() as conn:
        row = conn.execute(
            "SELECT 1 FROM sent_alerts WHERE alert_key = ?",
            (alert_key,),
        ).fetchone()
    return row is not None


def record_sent_alert(
    alert_key: str, event_id: str, alert_kind: str, channel: str
) -> None:
    """Record a dispatched alert so it is not repeated."""
    now_iso = datetime.now(timezone.utc).isoformat()
    with get_conn() as conn:
        conn.execute(
            """
            INSERT OR IGNORE INTO sent_alerts (
                alert_key, event_id, alert_kind, channel, sent_at
            )
            VALUES (?, ?, ?, ?, ?)
            """,
            (alert_key, event_id, alert_kind, channel, now_iso),
        )
