"""Alert dispatcher supporting ntfy.sh (urgent mobile ring), Telegram, and PC alarm."""

from __future__ import annotations

import platform
from typing import Any
from urllib.parse import quote_plus

import requests


def send_ntfy_alert(
    topic: str,
    title: str,
    message: str,
    server: str = "https://ntfy.sh",
    priority: str = "urgent",
    tags: str = "rotating_light,alarm_clock",
    click_url: str = "",
) -> bool:
    """Send a high-priority push notification via ntfy.sh."""
    if not topic:
        return False
    url = f"{server.rstrip('/')}/{topic.strip()}"
    headers = {
        "Title": title.encode("utf-8"),
        "Priority": priority,
        "Tags": tags,
    }
    if click_url:
        headers["Click"] = click_url
    resp = requests.post(url, data=message.encode("utf-8"), headers=headers, timeout=15)
    resp.raise_for_status()
    return True


def send_telegram_alert(bot_token: str, chat_id: str, title: str, message: str) -> bool:
    """Send a message via Telegram Bot API."""
    if not bot_token or not chat_id:
        return False
    url = f"https://api.telegram.org/bot{bot_token.strip()}/sendMessage"
    text = f"🚨 *{title}*\n\n{message}"
    resp = requests.post(
        url,
        json={"chat_id": chat_id.strip(), "text": text, "parse_mode": "Markdown"},
        timeout=15,
    )
    resp.raise_for_status()
    return True


def send_callmebot_call(user: str, title: str, message: str) -> bool:
    """Place a free Telegram voice call via CallMeBot API."""
    if not user:
        return False
    clean_user = user.strip()
    if not clean_user.startswith("@") and not clean_user.startswith("+"):
        clean_user = f"@{clean_user}"
    spoken_text = f"{title}. {message}".replace("\n", ". ")[:250]
    url = (
        f"https://api.callmebot.com/start.php"
        f"?user={quote_plus(clean_user)}"
        f"&text={quote_plus(spoken_text)}"
        f"&lang=en-GB-Standard-B&rpt=2&cc=yes"
    )
    resp = requests.get(url, timeout=20)
    resp.raise_for_status()
    return True


def play_pc_alarm() -> None:
    """Play a short audible beep sequence on Windows when running locally."""
    if platform.system() != "Windows":
        return
    try:
        import winsound

        for _ in range(3):
            winsound.Beep(1200, 250)
            winsound.Beep(900, 200)
    except Exception:
        pass


def dispatch_ring_alert(
    settings: dict[str, Any],
    title: str,
    message: str,
    click_url: str = "",
    urgent: bool = True,
) -> list[str]:
    """Send alert across all configured channels and return list of channels used."""
    sent_channels: list[str] = []

    ntfy_topic = settings.get("ntfy_topic", "").strip()
    if ntfy_topic:
        ntfy_server = settings.get("ntfy_server", "https://ntfy.sh")
        send_ntfy_alert(
            topic=ntfy_topic,
            title=title,
            message=message,
            server=ntfy_server,
            priority="urgent" if urgent else "high",
            click_url=click_url,
        )
        sent_channels.append("ntfy")

    tg_token = settings.get("telegram_bot_token", "").strip()
    tg_chat = settings.get("telegram_chat_id", "").strip()
    if tg_token and tg_chat:
        send_telegram_alert(tg_token, tg_chat, title, message)
        sent_channels.append("telegram")

    callmebot_user = settings.get("callmebot_user", "").strip()
    if callmebot_user and urgent:
        send_callmebot_call(callmebot_user, title, message)
        sent_channels.append("callmebot_call")

    if settings.get("pc_sound_enabled", True):
        play_pc_alarm()
        sent_channels.append("pc_sound")

    return sent_channels
