"""Notification channels: webhook, ntfy, gotify, telegram, smtp."""
import asyncio
import re
import smtplib
from email.message import EmailMessage

import httpx

from ..crypto import decrypt_json
from ..models import NotifyChannel

SEVERITY_PRIO = {"info": 3, "warning": 4, "critical": 5, "resolved": 2}


def _smtp_send(cfg: dict, sec: dict, title: str, message: str):
    msg = EmailMessage()
    msg["Subject"] = title
    msg["From"] = cfg.get("from") or cfg.get("username")
    msg["To"] = cfg["to"]
    msg.set_content(message)
    port = int(cfg.get("port") or 587)
    mode = cfg.get("security", "starttls")
    cls = smtplib.SMTP_SSL if mode == "ssl" else smtplib.SMTP
    with cls(cfg["server"], port, timeout=20) as s:
        if mode == "starttls":
            s.starttls()
        if cfg.get("username"):
            s.login(cfg["username"], sec.get("password", ""))
        s.send_message(msg)


async def send(channel: NotifyChannel, title: str, message: str, severity: str = "warning"):
    cfg, sec = channel.config or {}, decrypt_json(channel.secrets)
    async with httpx.AsyncClient(timeout=15, verify=not cfg.get("insecure")) as c:
        if channel.type == "webhook":
            headers = {}
            if sec.get("auth_header"):
                headers["Authorization"] = sec["auth_header"]
            r = await c.post(cfg["url"], json={"title": title, "message": message, "severity": severity,
                                               "text": f"{title}\n{message}"}, headers=headers)
        elif channel.type == "ntfy":
            headers = {"Title": title.encode("utf-8").decode("latin-1", "ignore"),
                       "Priority": str(SEVERITY_PRIO.get(severity, 3)),
                       "Tags": {"critical": "rotating_light", "resolved": "white_check_mark"}.get(severity, "warning")}
            if sec.get("token"):
                headers["Authorization"] = f"Bearer {sec['token']}"
            url = cfg.get("server", "https://ntfy.sh").rstrip("/") + "/" + cfg["topic"]
            r = await c.post(url, content=message.encode(), headers=headers)
        elif channel.type == "gotify":
            r = await c.post(cfg["server"].rstrip("/") + "/message", params={"token": sec.get("token")},
                             json={"title": title, "message": message, "priority": SEVERITY_PRIO.get(severity, 4)})
        elif channel.type == "telegram":
            r = await c.post(f"https://api.telegram.org/bot{sec.get('token')}/sendMessage",
                             json={"chat_id": cfg["chat_id"], "text": f"*{title}*\n{message}", "parse_mode": "Markdown"})
        elif channel.type == "smtp":
            if not cfg.get("server"):  # no own server -> use the central SMTP configuration
                from .mail import _html, send_mail
                sev = severity if severity in ("info", "warning", "critical", "resolved") else "warning"
                await send_mail([a.strip() for a in re.split(r"[,;\s]+", cfg.get("to", "")) if a.strip()], title, message,
                                _html(title, message, sev, [], None), route=f"Kanal: {channel.name}")
            else:
                await asyncio.to_thread(_smtp_send, cfg, sec, title, message)
            return
        else:
            raise ValueError(f"Unbekannter Kanaltyp {channel.type}")
        r.raise_for_status()


async def send_many(channels: list[NotifyChannel], title: str, message: str, severity: str = "warning"):
    import logging
    from ..routers.branding import branding
    title = f"[{branding()['name']}] {title}"
    for ch in channels:
        if not ch.enabled:
            continue
        try:
            await send(ch, title, message, severity)
        except Exception as e:  # noqa: BLE001
            logging.getLogger("itm.notify").warning("Benachrichtigung über %s fehlgeschlagen: %s", ch.name, e)
