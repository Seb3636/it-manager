"""Central SMTP delivery + routing of alert events to e-mail recipients."""
import asyncio
import html
import logging
import smtplib
import ssl
from datetime import datetime, timedelta, timezone
from email.message import EmailMessage
from email.utils import formataddr, make_msgid

from sqlalchemy import select

from ..crypto import decrypt_json
from ..db import session
from ..models import AlertEvent, AlertRule, Certificate, Host, MailRoute, NotificationLog, NotifyState
from ..security import get_setting

log = logging.getLogger("itm.mail")
SEVERITY_ORDER = {"info": 0, "warning": 1, "critical": 2, "resolved": 1}
SEVERITY_LABEL = {"info": "Info", "warning": "Warnung", "critical": "Kritisch", "resolved": "Behoben"}
SEVERITY_COLOR = {"info": "#0ea5e9", "warning": "#f59e0b", "critical": "#ef4444", "resolved": "#22c55e"}


class MailError(Exception):
    pass


def smtp_config() -> tuple[dict, str]:
    cfg = get_setting("smtp") or {}
    return cfg, decrypt_json(get_setting("smtp_secret")).get("password", "")


def _send_sync(cfg: dict, password: str, msg: EmailMessage):
    port = int(cfg.get("port") or 587)
    mode = cfg.get("security", "starttls")
    ctx = ssl.create_default_context()
    if cfg.get("insecure"):
        ctx.check_hostname = False
        ctx.verify_mode = ssl.CERT_NONE
    if mode == "ssl":
        server = smtplib.SMTP_SSL(cfg["server"], port, timeout=30, context=ctx)
    else:
        server = smtplib.SMTP(cfg["server"], port, timeout=30)
    with server as s:
        s.ehlo()
        if mode == "starttls":
            s.starttls(context=ctx)
            s.ehlo()
        if cfg.get("username"):
            s.login(cfg["username"], password)
        s.send_message(msg)


LOGO_CID = "itm-logo"


def _logo() -> tuple[bytes, str, int, int] | None:
    """Brand logo for e-mails: (data, subtype, width, height). Light variant first (mail body is white).
    SVG is skipped – most mail clients do not render it."""
    from ..routers.branding import BRANDING_DIR, branding
    files = branding()["files"]
    for kind in ("logo", "logo_dark"):
        name = files.get(kind)
        if not name:
            continue
        ext = name.rsplit(".", 1)[-1].lower()
        if ext not in ("png", "jpg", "gif"):
            continue
        path = BRANDING_DIR / name
        if not path.is_file():
            continue
        data = path.read_bytes()
        w = h = 0
        if ext == "png" and data[12:16] == b"IHDR":
            w, h = int.from_bytes(data[16:20], "big"), int.from_bytes(data[20:24], "big")
        elif ext == "gif":
            w, h = int.from_bytes(data[6:8], "little"), int.from_bytes(data[8:10], "little")
        return data, {"jpg": "jpeg"}.get(ext, ext), w, h
    return None


def _html(title: str, message: str, severity: str, facts: list[tuple[str, str]], link: str | None, *,
          button: str | None = None, badge: str | None = None, note: str | None = None) -> str:
    from ..routers.branding import branding
    b = branding()
    accent = b["accent"] or "#3b82f6"
    esc = html.escape
    color = SEVERITY_COLOR.get(severity, "#64748b")
    rows = "".join(f'<tr><td style="padding:5px 14px 5px 0;color:#64748b;white-space:nowrap;vertical-align:top">{esc(k)}</td>'
                   f'<td style="padding:5px 0;color:#0f172a">{esc(v)}</td></tr>' for k, v in facts if v)
    btn = (f'<table cellpadding="0" cellspacing="0" style="margin-top:22px"><tr><td style="background:{accent};border-radius:6px">'
           f'<a href="{esc(link)}" style="display:inline-block;padding:10px 18px;color:#ffffff;text-decoration:none;font-weight:600">'
           f'{esc(button or "In " + b["name"] + " öffnen")} →</a></td></tr></table>' if link else "")
    logo = _logo()
    if logo:
        _, _, w, h = logo
        disp_h = 40
        disp_w = round(w * disp_h / h) if w and h else None
        if disp_w and disp_w > 260:  # very wide logos: limit width instead
            disp_w, disp_h = 260, round(h * 260 / w)
        size = f' width="{disp_w}" height="{disp_h}"' if disp_w else f' height="{disp_h}"'
        brand = (f'<img src="cid:{LOGO_CID}" alt="{esc(b["name"])}"{size} style="display:block;border:0;outline:none">')
        if b.get("show_name", True):
            brand = (f'<table cellpadding="0" cellspacing="0"><tr><td style="padding-right:12px">{brand}</td>'
                     f'<td style="font-size:17px;font-weight:600;color:#0f172a">{esc(b["name"])}'
                     + (f'<div style="font-size:12px;font-weight:400;color:#64748b">{esc(b["tagline"])}</div>' if b.get("tagline") else "")
                     + '</td></tr></table>')
    else:
        brand = (f'<div style="font-size:18px;font-weight:600;color:#0f172a">{esc(b["name"])}</div>'
                 + (f'<div style="font-size:12px;color:#64748b">{esc(b["tagline"])}</div>' if b.get("tagline") else ""))
    support = ""
    if b.get("support_url"):
        support = (f' · <a href="{esc(b["support_url"])}" style="color:{accent};text-decoration:none">'
                   f'{esc(b.get("support_label") or "Support")}</a>')
    return f"""<!doctype html><html lang="de"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width">
<meta name="color-scheme" content="light"><title>{esc(title)}</title></head>
<body style="margin:0;padding:0;background:#f1f5f9;font-family:'Segoe UI',Helvetica,Arial,sans-serif;color:#0f172a">
<div style="display:none;max-height:0;overflow:hidden">{esc(message[:120])}</div>
<table role="presentation" width="100%" cellpadding="0" cellspacing="0" style="background:#f1f5f9"><tr><td align="center" style="padding:28px 12px">
<table role="presentation" width="600" cellpadding="0" cellspacing="0" style="width:100%;max-width:600px;background:#ffffff;border-radius:12px;overflow:hidden;border:1px solid #e2e8f0">
<tr><td style="padding:18px 24px;border-bottom:4px solid {accent}">{brand}</td></tr>
<tr><td style="padding:24px">
<span style="display:inline-block;background:{color};color:#ffffff;border-radius:99px;padding:3px 12px;font-size:12px;font-weight:600">{esc(badge or SEVERITY_LABEL.get(severity, severity))}</span>
<h1 style="margin:12px 0 10px;font-size:20px;line-height:1.3;color:#0f172a">{esc(title)}</h1>
<p style="margin:0 0 16px;white-space:pre-wrap;line-height:1.55;font-size:15px">{esc(message)}</p>
<table role="presentation" cellpadding="0" cellspacing="0" style="font-size:13px;border-top:1px solid #e2e8f0;padding-top:10px;width:100%">{rows}</table>
{btn}
</td></tr>
<tr><td style="padding:14px 24px;background:#f8fafc;color:#64748b;font-size:12px;line-height:1.5;border-top:1px solid #e2e8f0">
{esc(b.get("footer") or b["name"])}{support}<br>
{esc(note or "Automatische Benachrichtigung von " + b["name"] + " – Empfänger verwaltest du unter „Benachrichtigungen“.")}
</td></tr>
</table></td></tr></table></body></html>"""


def _text_footer() -> str:
    from ..routers.branding import branding
    b = branding()
    parts = [b.get("footer") or b["name"]]
    if b.get("support_url"):
        parts.append(f'{b.get("support_label") or "Support"}: {b["support_url"].removeprefix("mailto:")}')
    return "\n\n-- \n" + " · ".join(parts)


async def send_mail(recipients: list[str], subject: str, text: str, html_body: str | None = None,
                    route: str | None = None, attachments: list[tuple[str, bytes]] | None = None) -> None:
    cfg, password = smtp_config()
    status, error = "sent", None
    try:
        if not cfg.get("server"):
            raise MailError("Kein SMTP-Server konfiguriert")
        if not recipients:
            raise MailError("Keine Empfänger")
        from ..routers.branding import branding
        msg = EmailMessage()
        msg["Subject"] = subject
        msg["From"] = formataddr((cfg.get("from_name") or branding()["name"], cfg.get("from_addr") or cfg.get("username")))
        msg["To"] = ", ".join(recipients)
        msg["Message-ID"] = make_msgid(domain=(cfg.get("from_addr") or "itm.local").split("@")[-1])
        msg.set_content(text + _text_footer())
        if html_body:
            msg.add_alternative(html_body, subtype="html")
            logo = _logo() if f"cid:{LOGO_CID}" in html_body else None
            if logo:
                # embed the logo (multipart/related) – remote images are blocked by most mail clients
                data, subtype, _, _ = logo
                msg.get_payload()[1].add_related(data, "image", subtype, cid=f"<{LOGO_CID}>", disposition="inline",
                                                 filename=f"logo.{subtype.replace('jpeg', 'jpg')}")
        for fname, data in attachments or []:
            msg.add_attachment(data, maintype="application", subtype="octet-stream", filename=fname)
        await asyncio.to_thread(_send_sync, cfg, password, msg)
    except Exception as e:  # noqa: BLE001
        status, error = "error", f"{e.__class__.__name__}: {e}"
        log.warning("Mail an %s fehlgeschlagen: %s", recipients, error)
    with session() as db:
        db.add(NotificationLog(route=route, recipients=", ".join(recipients), subject=subject[:255],
                               status=status, error=error))
        db.commit()
    if error:
        raise MailError(error)


# ------------------------------------------------------------------ routing
def _scope(key: str | None, host_ids: list[int] | None, cert_id: int | None):
    """Derive host/cert context from an AlertEvent key like 'host3:/var' or 'cert2:'."""
    hosts = list(host_ids or [])
    if key and key.startswith("host"):
        hosts.append(int(key[4:].split(":", 1)[0]))
    if key and key.startswith("cert"):
        cert_id = int(key[4:].split(":", 1)[0])
    return hosts, cert_id


def _matches(route: MailRoute, kind: str, severity: str, hosts: list[Host], cert_id: int | None,
             device=None) -> bool:
    if not route.enabled or not (route.recipients or route.channel_ids):
        return False
    if route.kinds and kind not in route.kinds:
        return False
    if severity != "resolved" and SEVERITY_ORDER.get(severity, 1) < SEVERITY_ORDER.get(route.min_severity, 1):
        return False
    if route.host_ids or route.tags or route.device_ids:
        hit = any(h.id in route.host_ids or set(route.tags) & set(h.tags or []) for h in hosts)
        if device is not None and (device.id in (route.device_ids or []) or set(route.tags) & set(device.tags or [])):
            hit = True
        if not hit:
            return False
    if route.cert_ids and cert_id not in route.cert_ids:
        return False
    return True


def _link(path: str | None) -> str | None:
    base = get_setting("public_url") or get_setting("login_origin")
    return base.rstrip("/") + path if base and path else None


async def route_event(kind: str, severity: str, title: str, message: str, *, key: str | None = None,
                      host_ids: list[int] | None = None, cert_id: int | None = None, event_id: int | None = None,
                      resolved: bool = False, only_route: int | None = None, reminder: bool = False):
    from .alerts import LABELS
    hids, cert_id = _scope(key, host_ids, cert_id)
    from ..models import NetworkDevice
    with session() as db:
        device = db.get(NetworkDevice, int(key[2:].split(":", 1)[0])) if key and key.startswith("sw") else None
        hosts = [h for h in (db.get(Host, i) for i in set(hids)) if h]
        cert = db.get(Certificate, cert_id) if cert_id else None
        routes = db.scalars(select(MailRoute)).all()
    sev = "resolved" if resolved else severity
    targets = [r for r in routes if (only_route is None or r.id == only_route) and _matches(r, kind, sev, hosts, cert_id, device)
               and (not resolved or r.send_resolved)]
    if not targets:
        return
    path = (f"/hosts/{hosts[0].id}" if len(hosts) == 1 else f"/certificates/{cert.id}" if cert
            else f"/network/{device.id}" if device else "/alerts")
    facts = [("Typ", LABELS.get(kind, kind)), ("Host", ", ".join(h.name for h in hosts)),
             ("Adresse", ", ".join(h.address for h in hosts)), ("Zertifikat", cert.name if cert else ""),
             ("Gerät", f"{device.name} ({device.address})" if device else ""),
             ("Zeitpunkt", datetime.now().strftime("%d.%m.%Y %H:%M:%S"))]
    prefix = "Erinnerung: " if reminder else "Behoben: " if resolved else ""
    where = ", ".join(h.name for h in hosts[:3]) + (" …" if len(hosts) > 3 else "")
    if not where and device:
        where = device.name
    if not where and cert and cert.name not in title:
        where = cert.name
    subject = f"[{SEVERITY_LABEL.get(sev, sev)}] {'Erinnerung: ' if reminder else ''}{where + ': ' if where else ''}{title}"
    text = f"{prefix}{title}\n\n{message}\n\n" + "\n".join(f"{k}: {v}" for k, v in facts if v)
    if _link(path):
        text += f"\n\n{_link(path)}"
    body = _html(prefix + title, message, sev, facts, _link(path))
    for r in targets:
        delivered = False
        if r.recipients:
            try:
                await send_mail(r.recipients, subject, text, body, route=r.name)
                delivered = True
            except MailError:
                pass
        if r.channel_ids:
            from .notify import Notice
            notice = Notice(f"{prefix}{where + ': ' if where else ''}{title}", message, sev,
                            key=f"ev{event_id}" if event_id else key, link=_link(path), reminder=reminder,
                            facts=[f for f in facts if f[1]])
            delivered |= await send_channels(r, subject, text, notice=notice)
        if not delivered:
            continue
        if event_id and not resolved:
            with session() as db:
                st = db.get(NotifyState, (event_id, r.id))
                if st:
                    st.last_sent = datetime.now(timezone.utc)
                else:
                    db.add(NotifyState(event_id=event_id, route_id=r.id))
                db.commit()


async def send_channels(route: MailRoute, subject: str, text: str, notice=None) -> bool:
    """Deliver to the push/chat channels of a notification rule; every attempt is logged."""
    from ..models import NotifyChannel
    from .notify import Notice, send
    with session() as db:
        channels = db.query(NotifyChannel).filter(NotifyChannel.id.in_(route.channel_ids or []), NotifyChannel.enabled).all()
    if notice is None:
        severity = "resolved" if subject.startswith("[Behoben]") else "critical" if subject.startswith("[Kritisch]") else "warning"
        notice = Notice(subject, text, severity, link=_link("/notifications"))
    ok = False
    for ch in channels:
        status, error = "sent", None
        try:
            await send(ch, notice)
            ok = True
        except Exception as e:  # noqa: BLE001
            status, error = "error", f"{e.__class__.__name__}: {e}"
            log.warning("Kanal %s fehlgeschlagen: %s", ch.name, error)
        with session() as db:
            db.add(NotificationLog(route=route.name, channel=ch.type, recipients=ch.name, subject=subject[:255],
                                   status=status, error=error))
            db.commit()
    return ok


async def send_reminders():
    """Re-send open alerts to routes with repeat_hours > 0."""
    now = datetime.now(timezone.utc)
    with session() as db:
        routes = [r for r in db.scalars(select(MailRoute).where(MailRoute.enabled, MailRoute.repeat_hours > 0))]
        if not routes:
            return
        events = db.scalars(select(AlertEvent).where(AlertEvent.resolved.is_(None), AlertEvent.acknowledged.is_(False))).all()
        todo = []
        for ev in events:
            rule = db.get(AlertRule, ev.rule_id)
            for r in routes:
                st = db.get(NotifyState, (ev.id, r.id))
                if st and now - st.last_sent >= timedelta(hours=r.repeat_hours):
                    todo.append((ev, rule, r))
    for ev, rule, r in todo:
        await route_event(rule.kind, ev.severity, rule.name, ev.message, key=ev.key, event_id=ev.id,
                          only_route=r.id, reminder=True)


def prune_log(days: int = 90):
    from sqlalchemy import delete
    with session() as db:
        db.execute(delete(NotificationLog).where(NotificationLog.ts < datetime.now(timezone.utc) - timedelta(days=days)))
        db.commit()
