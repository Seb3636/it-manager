from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.orm import Session

from ..crypto import decrypt_json, encrypt_json
from ..db import get_db
from ..models import AlertEvent, AlertRule, MailRoute, NotifyChannel
from ..security import audit, current_user, require
from ..services import notify
from ..services.alerts import LABELS
from .branding import branding

router = APIRouter(prefix="/api", tags=["alerts"])


def _get(db, model, id_):
    obj = db.get(model, id_)
    if not obj:
        raise HTTPException(404)
    return obj


class ChannelIn(BaseModel):
    name: str
    type: str
    config: dict = {}
    secrets: dict[str, str] = {}
    enabled: bool = True


def channel_dict(c: NotifyChannel) -> dict:
    spec = notify.TYPES.get(c.type) or {}
    return {"id": c.id, "name": c.name, "type": c.type, "type_label": spec.get("label", c.type), "config": c.config,
            "enabled": c.enabled, "secret_keys": sorted(decrypt_json(c.secrets).keys())}


def _apply_channel(c: NotifyChannel, data: ChannelIn):
    spec = notify.TYPES.get(data.type)
    if not spec:
        raise HTTPException(400, "Unbekannter Typ – E-Mail-Adressen trägst du direkt in der Benachrichtigungsregel ein")
    if c.id and c.type != data.type:
        raise HTTPException(400, "Der Typ eines Kanals kann nicht geändert werden")
    old = decrypt_json(c.secrets)
    secret_keys = {f["key"] for f in spec["fields"] if f.get("secret")}
    err = notify.validate(data.type, data.config, data.secrets, set(old))
    if err:
        raise HTTPException(400, err)
    sec = {k: v for k, v in old.items() if k in secret_keys}
    sec.update({k: v for k, v in data.secrets.items() if v and k in secret_keys})
    cfg = {k: v for k, v in (data.config or {}).items() if k not in secret_keys}
    c.name, c.type, c.config, c.enabled, c.secrets = data.name, data.type, cfg, data.enabled, encrypt_json(sec)


@router.get("/channels/meta")
def channel_meta(db: Session = Depends(get_db), _=Depends(require("admin"))):
    from ..models import PushSubscription, User
    users = db.scalars(select(User).where(User.active).order_by(User.username)).all()
    subs = {}
    for s in db.scalars(select(PushSubscription)).all():
        subs[s.user_id] = subs.get(s.user_id, 0) + 1
    return {"types": notify.TYPES, "users": [{"id": u.id, "name": u.username, "push": subs.get(u.id, 0)} for u in users]}


@router.get("/channels")
def list_channels(db: Session = Depends(get_db), _=Depends(current_user)):
    return [channel_dict(c) for c in db.scalars(select(NotifyChannel).order_by(NotifyChannel.name))]


@router.post("/channels")
def create_channel(data: ChannelIn, db: Session = Depends(get_db), user=Depends(require("admin"))):
    c = NotifyChannel()
    _apply_channel(c, data)
    db.add(c)
    db.commit()
    audit(user, "channel_created", c.name)
    return channel_dict(c)


@router.put("/channels/{cid}")
def update_channel(cid: int, data: ChannelIn, db: Session = Depends(get_db), user=Depends(require("admin"))):
    c = _get(db, NotifyChannel, cid)
    _apply_channel(c, data)
    db.commit()
    return channel_dict(c)


@router.delete("/channels/{cid}")
def delete_channel(cid: int, db: Session = Depends(get_db), user=Depends(require("admin"))):
    db.delete(_get(db, NotifyChannel, cid))
    from ..models import Setting
    for s in db.scalars(select(Setting).where(Setting.key.like(f"chanref:{cid}:%"))).all():
        db.delete(s)
    for r in db.query(MailRoute).all():
        if cid in (r.channel_ids or []):
            r.channel_ids = [i for i in r.channel_ids if i != cid]
    db.commit()
    return {"ok": True}


@router.post("/channels/{cid}/test")
async def test_channel(cid: int, db: Session = Depends(get_db), _=Depends(require("admin"))):
    c = _get(db, NotifyChannel, cid)
    try:
        from ..services.mail import _link
        await notify.send(c, notify.Notice(f"{branding()['name']}: Test", "Dies ist eine Testbenachrichtigung.", "info",
                                           link=_link("/integrations/channels"), facts=[("Kanal", c.name)]))
    except Exception as e:  # noqa: BLE001
        raise HTTPException(400, f"Fehlgeschlagen: {e}")
    return {"ok": True}


class RuleIn(BaseModel):
    name: str
    kind: str
    threshold: float = 90
    host_ids: list[int] = []
    device_ids: list[int] = []
    tags: list[str] = []
    channel_ids: list[int] = []
    enabled: bool = True


def rule_dict(r: AlertRule) -> dict:
    return {"id": r.id, "name": r.name, "kind": r.kind, "kind_label": LABELS.get(r.kind, r.kind),
            "threshold": r.threshold, "host_ids": r.host_ids, "device_ids": r.device_ids or [], "tags": r.tags,
            "channel_ids": r.channel_ids,
            "enabled": r.enabled}


@router.get("/alert-kinds")
def kinds(_=Depends(current_user)):
    return LABELS


@router.get("/rules")
def list_rules(db: Session = Depends(get_db), _=Depends(current_user)):
    return [rule_dict(r) for r in db.scalars(select(AlertRule).order_by(AlertRule.name))]


@router.post("/rules")
def create_rule(data: RuleIn, db: Session = Depends(get_db), user=Depends(require("admin"))):
    if data.kind not in LABELS:
        raise HTTPException(400, "Unbekannter Typ")
    r = AlertRule(**data.model_dump())
    db.add(r)
    db.commit()
    audit(user, "rule_created", r.name)
    return rule_dict(r)


@router.put("/rules/{rid}")
def update_rule(rid: int, data: RuleIn, db: Session = Depends(get_db), user=Depends(require("admin"))):
    r = _get(db, AlertRule, rid)
    for k, v in data.model_dump().items():
        setattr(r, k, v)
    db.commit()
    return rule_dict(r)


@router.delete("/rules/{rid}")
def delete_rule(rid: int, db: Session = Depends(get_db), user=Depends(require("admin"))):
    db.delete(_get(db, AlertRule, rid))
    db.commit()
    return {"ok": True}


def event_target(key: str) -> dict:
    """Link to the affected object, derived from the event key (host3:…, sw2:…, cert1:…)."""
    from ..db import session
    from ..models import BackupJob, Certificate, Host, NetworkDevice
    prefix, _, _ = key.partition(":")
    for p, model, path, label in (("host", Host, "/hosts", "Host"), ("sw", NetworkDevice, "/network", "Gerät"),
                                  ("cert", Certificate, "/certificates", "Zertifikat"),
                                  ("bkjob", BackupJob, "/backups", "Backup-Job")):
        if prefix.startswith(p) and prefix[len(p):].isdigit():
            oid = int(prefix[len(p):])
            with session() as db:
                obj = db.get(model, oid)
            link = (f"{path}?job={oid}" if p == "bkjob" else f"{path}/{oid}") if obj else None
            cust = (obj.customer_id if hasattr(obj, "customer_id") else None) if obj else None
            return {"type": label, "name": obj.name if obj else "(gelöscht)", "link": link, "customer_id": cust}
    return {}


def event_dict(e: AlertEvent) -> dict:
    return {"id": e.id, "rule_id": e.rule_id, "key": e.key, "severity": e.severity, "message": e.message,
            "started": e.started, "resolved": e.resolved, "acknowledged": e.acknowledged, "target": event_target(e.key)}


@router.get("/events")
def list_events(request: Request, open_only: bool = False, limit: int = 200, db: Session = Depends(get_db),
                user=Depends(current_user)):
    from ..services import tenancy
    scope = tenancy.selection(request, user)
    q = select(AlertEvent).order_by(AlertEvent.id.desc())
    if open_only:
        q = q.where(AlertEvent.resolved.is_(None))
    limit = min(limit, 1000)
    if scope is None:
        return [event_dict(e) for e in db.scalars(q.limit(limit))]
    out = []
    for e in db.scalars(q.limit(limit * 10)):  # filter by the customer of the affected object
        if tenancy.visible(tenancy.of_key(e.key), scope):
            out.append(event_dict(e))
            if len(out) >= limit:
                break
    return out


@router.post("/events/{eid}/ack")
def ack_event(eid: int, db: Session = Depends(get_db), user=Depends(require("operator"))):
    e = _get(db, AlertEvent, eid)
    e.acknowledged = True
    db.commit()
    return event_dict(e)
