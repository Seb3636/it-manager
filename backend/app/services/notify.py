"""Push/chat/ticket notification channels.

Every type describes its form fields in TYPES (rendered generically by the frontend); secret fields are
stored encrypted. send() receives a Notice with severity, link and a stable event key, so stateful
targets (tickets, on-call) can close their alert when it is resolved.
"""
import asyncio
import logging
import socket
import uuid
from dataclasses import dataclass, field
from datetime import datetime, timezone
from urllib.parse import quote

import httpx

from ..crypto import decrypt_json
from ..models import NotifyChannel

log = logging.getLogger("itm.notify")

SEVERITY_PRIO = {"info": 3, "warning": 4, "critical": 5, "resolved": 2}
COLOR = {"info": "#0ea5e9", "warning": "#f59e0b", "critical": "#ef4444", "resolved": "#22c55e"}
LABEL = {"info": "Info", "warning": "Warnung", "critical": "Kritisch", "resolved": "Behoben"}


def F(key, label, kind="text", **kw):  # noqa: N802 – form field description
    return {"key": key, "label": label, "type": kind, **kw}


TLS = F("insecure", "TLS-Zertifikat nicht prüfen (selbstsigniert)", "bool")
TYPES: dict[str, dict] = {
    # --- push
    "ntfy": {"label": "ntfy", "group": "Push", "fields": [
        F("server", "Server", placeholder="https://ntfy.sh", default="https://ntfy.sh"),
        F("topic", "Topic", required=True),
        F("token", "Access-Token (optional)", "password", secret=True)]},
    "gotify": {"label": "Gotify", "group": "Push", "fields": [
        F("server", "Server", required=True, placeholder="https://gotify.example.de"),
        F("token", "App-Token", "password", secret=True, required=True), TLS]},
    "webpush": {"label": "Browser-Push", "group": "Push",
                "hint": "Benachrichtigung direkt im Browser bzw. als installierte Web-App – ohne Drittdienst. "
                        "Jeder Benutzer aktiviert Push im eigenen Profil (nur über HTTPS möglich).",
                "fields": [F("user_ids", "Benutzer (leer = alle mit aktiviertem Push)", "users")]},
    "homeassistant": {"label": "Home Assistant", "group": "Push",
                      "hint": "Ruft einen notify-Dienst auf, z.B. die Companion-App (notify.mobile_app_handy).",
                      "fields": [
                          F("url", "Home-Assistant-URL", required=True, placeholder="http://homeassistant.local:8123"),
                          F("service", "notify-Dienst", required=True, placeholder="mobile_app_handy"),
                          F("token", "Long-Lived Access Token", "password", secret=True, required=True),
                          F("critical", "Kritische Meldungen als „critical“ (durchbricht Nicht-stören)", "bool"), TLS]},
    # --- chat
    "telegram": {"label": "Telegram", "group": "Chat", "fields": [
        F("token", "Bot-Token", "password", secret=True, required=True),
        F("chat_id", "Chat-ID", required=True)]},
    "teams": {"label": "Microsoft Teams", "group": "Chat",
              "hint": "In Teams: Kanal → Workflows → „Bei Empfang einer Webhookanforderung in einem Kanal posten“ – "
                      "die dort erzeugte URL hier eintragen.",
              "fields": [F("url", "Workflow-Webhook-URL", "password", secret=True, required=True)]},
    "slack": {"label": "Slack", "group": "Chat", "fields": [
        F("url", "Incoming-Webhook-URL", "password", secret=True, required=True,
          placeholder="https://hooks.slack.com/services/…")]},
    "mattermost": {"label": "Mattermost", "group": "Chat", "fields": [
        F("url", "Incoming-Webhook-URL", "password", secret=True, required=True),
        F("channel", "Kanal überschreiben (optional)", placeholder="town-square"), TLS]},
    "rocketchat": {"label": "Rocket.Chat", "group": "Chat", "fields": [
        F("url", "Incoming-Webhook-URL", "password", secret=True, required=True), TLS]},
    "discord": {"label": "Discord", "group": "Chat", "fields": [
        F("url", "Webhook-URL", "password", secret=True, required=True,
          placeholder="https://discord.com/api/webhooks/…")]},
    "googlechat": {"label": "Google Chat", "group": "Chat", "fields": [
        F("url", "Webhook-URL", "password", secret=True, required=True)]},
    "matrix": {"label": "Matrix (Element)", "group": "Chat", "fields": [
        F("server", "Homeserver", required=True, placeholder="https://matrix.example.de"),
        F("room", "Raum-ID", required=True, placeholder="!abcdef:example.de"),
        F("token", "Access-Token des Bot-Benutzers", "password", secret=True, required=True), TLS]},
    "signal": {"label": "Signal", "group": "Chat",
               "hint": "Über einen eigenen signal-cli-rest-api-Container (bbernhard/signal-cli-rest-api) mit registrierter Nummer.",
               "fields": [
                   F("url", "signal-cli-rest-api-URL", required=True, placeholder="http://signal-api:8080"),
                   F("number", "Absender-Nummer", required=True, placeholder="+4915112345678"),
                   F("recipients", "Empfänger (Nummern oder Gruppen-IDs, eine pro Zeile)", "textarea", required=True)]},
    # --- incident / ticket
    "zammad": {"label": "Zammad (Ticket)", "group": "Tickets & Bereitschaft",
               "hint": "Legt pro Alarm ein Ticket an. Bei „Behoben“ kommt ein Kommentar dazu und das Ticket wird optional geschlossen.",
               "fields": [
                   F("url", "Zammad-URL", required=True, placeholder="https://helpdesk.example.de"),
                   F("token", "API-Token (Ticket-Agent)", "password", secret=True, required=True),
                   F("group", "Gruppe", required=True, placeholder="Users"),
                   F("customer", "Kunde (E-Mail)", required=True, placeholder="monitoring@firma.de"),
                   F("close", "Bei „Behoben“ Ticket schließen", "bool", default=True), TLS]},
    "grafana_oncall": {"label": "Grafana OnCall", "group": "Tickets & Bereitschaft",
                       "hint": "Integration „Formatted webhook“ in Grafana OnCall (auch die freie, selbst gehostete Version). "
                               "Behobene Alarme werden dort automatisch aufgelöst.",
                       "fields": [F("url", "Integrations-URL", "password", secret=True, required=True), TLS]},
    # --- generic
    "webhook": {"label": "Webhook (JSON)", "group": "Allgemein",
                "hint": "Sendet JSON {title, message, severity, resolved, key, link, text} per POST.",
                "fields": [F("url", "URL", required=True),
                           F("auth_header", "Authorization-Header (optional)", "password", secret=True), TLS]},
    "syslog": {"label": "Syslog", "group": "Allgemein", "hint": "RFC 5424 an einen Syslog-Server bzw. ein SIEM.",
               "fields": [F("host", "Server", required=True), F("port", "Port", "number", default=514),
                          F("protocol", "Protokoll", "select", options={"udp": "UDP", "tcp": "TCP"}, default="udp"),
                          F("facility", "Facility", "select", options={str(i): f"local{i - 16}" for i in range(16, 24)},
                            default="16")]},
    "apprise": {"label": "Apprise (100+ weitere Dienste)", "group": "Allgemein",
                "hint": "Eine Apprise-URL pro Zeile, z.B. zulip://…, rocket://…, pbul://… (Pushbullet), "
                        "mqtt://…, xmpp://…, kodi://… – Liste: github.com/caronc/apprise/wiki",
                "fields": [F("urls", "Apprise-URLs", "textarea", secret=True, required=True)]},
}


@dataclass
class Notice:
    title: str
    message: str
    severity: str = "warning"  # info | warning | critical | resolved
    key: str | None = None  # stable per alert (dedup / ticket mapping)
    link: str | None = None
    reminder: bool = False
    facts: list = field(default_factory=list)

    @property
    def resolved(self):
        return self.severity == "resolved"

    @property
    def text(self):
        return f"{self.title}\n\n{self.message}" + (f"\n\n{self.link}" if self.link else "")


def _brand() -> str:
    from ..routers.branding import branding
    return branding()["name"]


def _client(cfg: dict) -> httpx.AsyncClient:
    return httpx.AsyncClient(timeout=20, verify=not cfg.get("insecure"))


# ------------------------------------------------------------------ chat formats
def _teams(n: Notice) -> dict:
    color = {"critical": "Attention", "warning": "Warning", "resolved": "Good"}.get(n.severity, "Accent")
    body = [{"type": "TextBlock", "text": LABEL.get(n.severity, n.severity), "color": color, "weight": "Bolder", "size": "Small"},
            {"type": "TextBlock", "text": n.title, "weight": "Bolder", "size": "Medium", "wrap": True},
            {"type": "TextBlock", "text": n.message, "wrap": True}]
    if n.facts:
        body.append({"type": "FactSet", "facts": [{"title": k, "value": str(v)} for k, v in n.facts if v]})
    card = {"$schema": "http://adaptivecards.io/schemas/adaptive-card.json", "type": "AdaptiveCard", "version": "1.4",
            "body": body, "msteams": {"width": "Full"}}
    if n.link:
        card["actions"] = [{"type": "Action.OpenUrl", "title": f"In {_brand()} öffnen", "url": n.link}]
    return {"type": "message", "attachments": [{"contentType": "application/vnd.microsoft.card.adaptive", "content": card}]}


def _slack(n: Notice, extra: dict | None = None) -> dict:
    att = {"color": COLOR.get(n.severity), "title": n.title, "text": n.message, "footer": _brand(),
           "fields": [{"title": k, "value": str(v), "short": True} for k, v in n.facts if v],
           "ts": int(datetime.now().timestamp())}
    if n.link:
        att["title_link"] = n.link
    return {"text": f"{LABEL.get(n.severity, '')}: {n.title}", "attachments": [att], **(extra or {})}


def _discord(n: Notice) -> dict:
    emb = {"title": n.title[:256], "description": n.message[:4000], "color": int(COLOR.get(n.severity, "#64748b")[1:], 16),
           "footer": {"text": f"{_brand()} · {LABEL.get(n.severity, n.severity)}"},
           "timestamp": datetime.now(timezone.utc).isoformat(),
           "fields": [{"name": k, "value": str(v)[:1000], "inline": True} for k, v in n.facts if v][:20]}
    if n.link:
        emb["url"] = n.link
    return {"username": _brand()[:80], "embeds": [emb]}


# ------------------------------------------------------------------ stateful helpers
def _ref(channel_id: int, key: str) -> str | None:
    from ..db import session
    from ..models import Setting
    with session() as db:
        s = db.get(Setting, f"chanref:{channel_id}:{key}")
        return s.value if s else None


def _set_ref(channel_id: int, key: str, value: str | None):
    from ..db import session
    from ..models import Setting
    with session() as db:
        s = db.get(Setting, f"chanref:{channel_id}:{key}")
        if value is None:
            if s:
                db.delete(s)
        elif s:
            s.value = value
        else:
            db.add(Setting(key=f"chanref:{channel_id}:{key}", value=value))
        db.commit()


async def _zammad(ch: NotifyChannel, cfg: dict, sec: dict, n: Notice):
    base = cfg["url"].rstrip("/") + "/api/v1"
    headers = {"Authorization": f"Token token={sec.get('token')}"}
    key = n.key or f"test-{uuid.uuid4().hex}"
    ticket = _ref(ch.id, key)
    body = n.message + (f"\n\n{n.link}" if n.link else "") + "".join(f"\n{k}: {v}" for k, v in n.facts if v)
    async with _client(cfg) as c:
        if ticket and (n.resolved or n.reminder):
            r = await c.post(f"{base}/ticket_articles", headers=headers, json={
                "ticket_id": int(ticket), "subject": n.title, "body": body, "type": "note", "internal": False})
            r.raise_for_status()
            if n.resolved and cfg.get("close", True):
                (await c.put(f"{base}/tickets/{ticket}", headers=headers, json={"state": "closed"})).raise_for_status()
            if n.resolved:
                _set_ref(ch.id, key, None)
            return
        if n.resolved:  # no ticket was opened for this alert
            return
        r = await c.post(f"{base}/tickets", headers=headers, json={
            "title": n.title[:250], "group": cfg["group"], "customer_id": f"guess:{cfg['customer']}",
            "priority_id": 3 if n.severity == "critical" else 2,
            "article": {"subject": n.title[:250], "body": body, "type": "note", "internal": False}})
        r.raise_for_status()
        if n.key:
            _set_ref(ch.id, key, str(r.json()["id"]))


async def _webpush(cfg: dict, n: Notice):
    from . import webpush
    sent = await webpush.send_to_users(cfg.get("user_ids") or [], {
        "title": n.title, "body": n.message[:400], "url": n.link or "/", "severity": n.severity, "tag": n.key or None})
    if not sent:
        raise RuntimeError("Kein Browser hat Push aktiviert (Profil → Push-Benachrichtigungen)")


def _syslog(cfg: dict, n: Notice):
    sev = {"critical": 2, "warning": 4, "resolved": 5}.get(n.severity, 6)
    pri = int(cfg.get("facility") or 16) * 8 + sev
    ts = datetime.now(timezone.utc).isoformat(timespec="milliseconds").replace("+00:00", "Z")
    app = _brand().replace(" ", "-")[:48] or "it-manager"
    msg = f"<{pri}>1 {ts} {socket.gethostname()} {app} - - - {n.title}: {n.message}".replace("\n", " ")
    data = msg.encode("utf-8")
    host, port = cfg["host"], int(cfg.get("port") or 514)
    if cfg.get("protocol") == "tcp":
        with socket.create_connection((host, port), timeout=10) as s:
            s.sendall(data + b"\n")
    else:
        with socket.socket(socket.AF_INET6 if ":" in host else socket.AF_INET, socket.SOCK_DGRAM) as s:
            s.sendto(data[:8000], (host, port))


def _apprise(sec: dict, n: Notice):
    import apprise
    a = apprise.Apprise()
    for u in (sec.get("urls") or "").splitlines():
        if u.strip() and not a.add(u.strip()):
            raise ValueError(f"Ungültige Apprise-URL: {u.strip().split('://')[0]}://…")
    kind = {"critical": apprise.NotifyType.FAILURE, "warning": apprise.NotifyType.WARNING,
            "resolved": apprise.NotifyType.SUCCESS}.get(n.severity, apprise.NotifyType.INFO)
    if not a.notify(body=n.message + (f"\n\n{n.link}" if n.link else ""), title=n.title, notify_type=kind):
        raise RuntimeError("Apprise: Versand fehlgeschlagen (mindestens ein Dienst)")


# ------------------------------------------------------------------ dispatcher
async def send(channel: NotifyChannel, title: str | Notice, message: str = "", severity: str = "warning"):
    n = title if isinstance(title, Notice) else Notice(title, message, severity)
    cfg, sec = channel.config or {}, decrypt_json(channel.secrets)
    t = channel.type
    if t == "zammad":
        return await _zammad(channel, cfg, sec, n)
    if t == "webpush":
        return await _webpush(cfg, n)
    if t == "syslog":
        return await asyncio.to_thread(_syslog, cfg, n)
    if t == "apprise":
        return await asyncio.to_thread(_apprise, sec, n)
    async with _client(cfg) as c:
        if t == "webhook":
            headers = {"Authorization": sec["auth_header"]} if sec.get("auth_header") else {}
            r = await c.post(cfg["url"], headers=headers, json={
                "title": n.title, "message": n.message, "severity": n.severity, "resolved": n.resolved,
                "key": n.key, "link": n.link, "facts": dict(n.facts), "text": n.text})
        elif t == "ntfy":
            headers = {"Title": n.title.encode("utf-8").decode("latin-1", "ignore"),
                       "Priority": str(SEVERITY_PRIO.get(n.severity, 3)),
                       "Tags": {"critical": "rotating_light", "resolved": "white_check_mark"}.get(n.severity, "warning")}
            if n.link:
                headers["Click"] = n.link
            if sec.get("token"):
                headers["Authorization"] = f"Bearer {sec['token']}"
            url = (cfg.get("server") or "https://ntfy.sh").rstrip("/") + "/" + cfg["topic"]
            r = await c.post(url, content=n.message.encode(), headers=headers)
        elif t == "gotify":
            extras = {"client::notification": {"click": {"url": n.link}}} if n.link else {}
            r = await c.post(cfg["server"].rstrip("/") + "/message", params={"token": sec.get("token")},
                             json={"title": n.title, "message": n.message, "priority": SEVERITY_PRIO.get(n.severity, 4),
                                   "extras": extras})
        elif t == "telegram":
            import html as h
            text = f"<b>{h.escape(n.title)}</b>\n{h.escape(n.message)}" + (f'\n<a href="{h.escape(n.link)}">Öffnen</a>' if n.link else "")
            r = await c.post(f"https://api.telegram.org/bot{sec.get('token')}/sendMessage",
                             json={"chat_id": cfg["chat_id"], "text": text[:4000], "parse_mode": "HTML",
                                   "disable_web_page_preview": True})
        elif t == "teams":
            r = await c.post(sec["url"], json=_teams(n))
        elif t in ("slack", "rocketchat"):
            r = await c.post(sec["url"], json=_slack(n))
        elif t == "mattermost":
            r = await c.post(sec["url"], json=_slack(n, {"username": _brand(), **({"channel": cfg["channel"]} if cfg.get("channel") else {})}))
        elif t == "discord":
            r = await c.post(sec["url"], json=_discord(n))
        elif t == "googlechat":
            r = await c.post(sec["url"], json={"text": f"*{n.title}*\n{n.message}" + (f"\n<{n.link}|Öffnen>" if n.link else "")})
        elif t == "matrix":
            import html as h
            html_body = (f"<b>{h.escape(n.title)}</b><br>{h.escape(n.message).replace(chr(10), '<br>')}"
                         + (f'<br><a href="{h.escape(n.link)}">Öffnen</a>' if n.link else ""))
            url = (f"{cfg['server'].rstrip('/')}/_matrix/client/v3/rooms/{quote(cfg['room'], safe='')}"
                   f"/send/m.room.message/{uuid.uuid4().hex}")
            r = await c.put(url, headers={"Authorization": f"Bearer {sec.get('token')}"}, json={
                "msgtype": "m.text", "body": n.text, "format": "org.matrix.custom.html", "formatted_body": html_body})
        elif t == "signal":
            rcpt = [x.strip() for x in (cfg.get("recipients") or "").replace(",", "\n").splitlines() if x.strip()]
            r = await c.post(cfg["url"].rstrip("/") + "/v2/send",
                             json={"message": n.text, "number": cfg["number"], "recipients": rcpt})
        elif t == "homeassistant":
            data = {}
            if n.link:
                data["url"] = n.link  # iOS
                data["clickAction"] = n.link  # Android
            if cfg.get("critical") and n.severity == "critical":
                data.update(push={"sound": {"name": "default", "critical": 1, "volume": 1.0}}, ttl=0, priority="high",
                            channel="alarm_stream")
            r = await c.post(f"{cfg['url'].rstrip('/')}/api/services/notify/{cfg['service'].removeprefix('notify.')}",
                             headers={"Authorization": f"Bearer {sec.get('token')}"},
                             json={"title": n.title, "message": n.message, "data": data})
        elif t == "grafana_oncall":
            r = await c.post(sec["url"], json={
                "alert_uid": n.key or uuid.uuid4().hex, "title": n.title, "message": n.message,
                "state": "ok" if n.resolved else "alerting", "link_to_upstream_details": n.link,
                "image_url": None})
        else:
            raise ValueError(f"Unbekannter Kanaltyp {t}")
        if r.status_code >= 400:
            raise RuntimeError(f"HTTP {r.status_code}: {r.text[:300]}")


def validate(type_: str, config: dict, secrets: dict, existing_secret_keys: set[str]) -> str | None:
    spec = TYPES.get(type_)
    if not spec:
        return "Unbekannter Kanaltyp"
    for f in spec["fields"]:
        if not f.get("required"):
            continue
        val = secrets.get(f["key"]) if f.get("secret") else config.get(f["key"])
        if f.get("secret") and not val and f["key"] in existing_secret_keys:
            continue
        if val in (None, "", []):
            return f"„{f['label']}“ fehlt"
    return None

