import re

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.orm import Session

from ..crypto import encrypt_json
from ..db import get_db
from ..models import MailRoute, NotificationLog, NotifyChannel
from ..security import audit, current_user, get_setting, require, set_setting
from ..services.mail import MailError, _html, send_mail, smtp_config

router = APIRouter(prefix="/api/mail", tags=["mail"])
EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")


# ------------------------------------------------------------------ SMTP
class SmtpIn(BaseModel):
    server: str = ""
    port: int = 587
    security: str = "starttls"  # starttls | ssl | none
    username: str = ""
    password: str | None = None
    from_addr: str = ""
    from_name: str = ""
    insecure: bool = False


@router.get("/smtp")
def get_smtp(_=Depends(require("admin"))):
    cfg, pw = smtp_config()
    return {"server": "", "port": 587, "security": "starttls", "username": "", "from_addr": "", "from_name": "",
            "insecure": False, **cfg, "password_set": bool(pw)}


@router.put("/smtp")
def put_smtp(data: SmtpIn, user=Depends(require("admin"))):
    if data.security not in ("starttls", "ssl", "none"):
        raise HTTPException(400, "Ungültige Verschlüsselung")
    if data.from_addr and not EMAIL_RE.match(data.from_addr):
        raise HTTPException(400, "Ungültige Absenderadresse")
    cfg = data.model_dump(exclude={"password"})
    set_setting("smtp", cfg)
    if data.password is not None:
        set_setting("smtp_secret", encrypt_json({"password": data.password}) if data.password else None)
    audit(user, "smtp_updated", data.server)
    return get_smtp(user)


class TestIn(BaseModel):
    to: str


@router.post("/smtp/test")
async def test_smtp(data: TestIn, user=Depends(require("admin"))):
    if not EMAIL_RE.match(data.to):
        raise HTTPException(400, "Ungültige Empfängeradresse")
    body = _html("Test-E-Mail", "Wenn du diese Nachricht liest, ist der SMTP-Versand korrekt eingerichtet.", "info",
                 [("Ausgelöst von", user.username)], None)
    try:
        await send_mail([data.to], "Test-E-Mail", "SMTP-Versand funktioniert.", body, route="SMTP-Test")
    except MailError as e:
        raise HTTPException(400, str(e))
    return {"ok": True}


# ------------------------------------------------------------------ routes
class ScheduleIn(BaseModel):
    enabled: bool = False
    start: str = "07:00"
    end: str = "22:00"
    bypass_critical: bool = False
    digest: bool = True


class RouteIn(BaseModel):
    name: str
    recipients: list[str] = []
    channel_ids: list[int] = []
    kinds: list[str] = []
    host_ids: list[int] = []
    tags: list[str] = []
    cert_ids: list[int] = []
    device_ids: list[int] = []
    customer_ids: list[int] = []
    min_severity: str = "warning"
    send_resolved: bool = True
    repeat_hours: int = 0
    enabled: bool = True
    schedule: ScheduleIn | None = None


def route_dict(r: MailRoute) -> dict:
    d = {k: getattr(r, k) for k in ("id", "name", "recipients", "kinds", "host_ids", "tags", "cert_ids",
                                    "device_ids", "customer_ids", "channel_ids", "min_severity", "send_resolved", "repeat_hours",
                                    "enabled")}
    d["device_ids"], d["channel_ids"], d["customer_ids"] = d["device_ids"] or [], d["channel_ids"] or [], d["customer_ids"] or []
    d["schedule"] = {k: v for k, v in (r.schedule or {}).items() if k != "last_digest"} or None
    d["last_digest"] = (r.schedule or {}).get("last_digest")
    return d


def _validate(data: RouteIn):
    data.recipients = [x.strip() for x in data.recipients if x.strip()]
    if not data.recipients and not data.channel_ids:
        raise HTTPException(400, "Mindestens eine E-Mail-Adresse oder einen Kanal angeben")
    bad = [x for x in data.recipients if not EMAIL_RE.match(x)]
    if bad:
        raise HTTPException(400, f"Ungültige Adresse: {', '.join(bad)}")
    if data.min_severity not in ("info", "warning", "critical"):
        raise HTTPException(400, "Ungültige Schwere")
    data.repeat_hours = max(0, min(data.repeat_hours, 168))
    if data.schedule:
        import re as _re
        for t in (data.schedule.start, data.schedule.end):
            if not _re.fullmatch(r"([01]\d|2[0-3]):[0-5]\d", t or ""):
                raise HTTPException(400, f"Uhrzeit „{t}“ bitte als HH:MM angeben")
        if data.schedule.enabled and data.schedule.start == data.schedule.end:
            raise HTTPException(400, "Beginn und Ende des Zeitfensters dürfen nicht gleich sein")


def _apply_route(r: MailRoute, data: RouteIn):
    for k, v in data.model_dump(exclude={"schedule"}).items():
        setattr(r, k, v)
    keep = {"last_digest": (r.schedule or {}).get("last_digest")} if (r.schedule or {}).get("last_digest") else {}
    r.schedule = {**data.schedule.model_dump(), **keep} if data.schedule else None


@router.get("/routes")
def list_routes(db: Session = Depends(get_db), _=Depends(current_user)):
    return [route_dict(r) for r in db.scalars(select(MailRoute).order_by(MailRoute.name))]


@router.post("/routes")
def create_route(data: RouteIn, db: Session = Depends(get_db), user=Depends(require("admin"))):
    _validate(data)
    r = MailRoute()
    _apply_route(r, data)
    db.add(r)
    db.commit()
    audit(user, "mail_route_created", r.name, ", ".join(r.recipients))
    return route_dict(r)


@router.put("/routes/{rid}")
def update_route(rid: int, data: RouteIn, db: Session = Depends(get_db), user=Depends(require("admin"))):
    _validate(data)
    r = db.get(MailRoute, rid)
    if not r:
        raise HTTPException(404)
    _apply_route(r, data)
    db.commit()
    audit(user, "mail_route_updated", r.name)
    return route_dict(r)


@router.post("/routes/{rid}/digest")
async def send_digest_now(rid: int, db: Session = Depends(get_db), user=Depends(require("admin"))):
    """Send the summary of this rule right now (to check how it looks)."""
    from ..services.mail import send_digests
    r = db.get(MailRoute, rid)
    if not r or not (r.schedule or {}).get("enabled"):
        raise HTTPException(400, "Für diese Regel ist kein Zeitfenster eingerichtet")
    audit(user, "mail_digest_test", r.name)
    await send_digests(force_route=rid)
    return {"ok": True}


@router.delete("/routes/{rid}")
def delete_route(rid: int, db: Session = Depends(get_db), user=Depends(require("admin"))):
    r = db.get(MailRoute, rid)
    if r:
        db.delete(r)
        db.commit()
        audit(user, "mail_route_deleted", r.name)
    return {"ok": True}


@router.post("/routes/{rid}/test")
async def test_route(rid: int, db: Session = Depends(get_db), _=Depends(require("admin"))):
    r = db.get(MailRoute, rid)
    if not r:
        raise HTTPException(404)
    from ..services.mail import send_channels
    sent = []
    if r.recipients:
        body = _html(f"Test der Regel „{r.name}“", "So sieht eine Benachrichtigung dieser Regel aus.", "warning",
                     [("Empfänger", ", ".join(r.recipients))], None)
        try:
            await send_mail(r.recipients, f"[Test] {r.name}", f"Test der Regel {r.name}", body, route=r.name)
            sent.append(", ".join(r.recipients))
        except MailError as e:
            raise HTTPException(400, f"E-Mail: {e}")
    if r.channel_ids:
        if not await send_channels(r, f"[Test] {r.name}", "So sieht eine Benachrichtigung dieser Regel aus."):
            raise HTTPException(400, "Kanal-Versand fehlgeschlagen – siehe Versandprotokoll")
        names = [c.name for c in (db.get(NotifyChannel, i) for i in r.channel_ids) if c and c.enabled]
        sent.append(", ".join(names))
    return {"ok": True, "sent": sent}


@router.get("/log")
def mail_log(limit: int = 300, db: Session = Depends(get_db), _=Depends(require("operator"))):
    rows = db.scalars(select(NotificationLog).order_by(NotificationLog.id.desc()).limit(min(limit, 2000)))
    return [{"id": x.id, "ts": x.ts, "route": x.route, "channel": x.channel, "recipients": x.recipients, "subject": x.subject,
             "status": x.status, "error": x.error} for x in rows]
