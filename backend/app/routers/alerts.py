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


@router.delete("/events/{eid}")
def delete_event(eid: int, db: Session = Depends(get_db), user=Depends(require("operator"))):
    """Einen (meist längst erledigten, einmaligen) Alarm aus der Liste entfernen."""
    from ..services import tenancy
    from ..ws import hub
    e = _get(db, AlertEvent, eid)
    msg, key = e.message, e.key
    db.delete(e)
    db.commit()
    audit(user, "alert_event_deleted", key, msg)
    hub.publish("alert", {"id": eid, "message": msg, "state": "deleted", "customer_id": tenancy.of_key(key)})
    return {"ok": True}


def _fmt_local(ts) -> str:
    if not ts:
        return "–"
    try:
        from datetime import timezone as _tz
        from zoneinfo import ZoneInfo
        if ts.tzinfo is None:
            ts = ts.replace(tzinfo=_tz.utc)
        return ts.astimezone(ZoneInfo("Europe/Berlin")).strftime("%d.%m.%Y %H:%M")
    except Exception:  # noqa: BLE001
        return str(ts)


def _event_context(db, e: AlertEvent):
    """Facts about the affected object and a ready-to-use AI troubleshooting prompt for this alert."""
    from ..models import Certificate, CheckResult, Host, HostCheck, NetworkDevice, TriggerEvent
    rule = db.get(AlertRule, e.rule_id)
    kind = rule.kind if rule else ""
    kind_label = LABELS.get(kind, kind)
    prefix, _, suffix = e.key.partition(":")
    facts: list[tuple[str, str]] = []
    platform = None
    system_line = None

    def oid(p):
        return int(prefix[len(p):]) if prefix.startswith(p) and prefix[len(p):].isdigit() else None

    host = db.get(Host, oid("host")) if oid("host") else None
    device = db.get(NetworkDevice, oid("sw")) if oid("sw") else None
    cert = db.get(Certificate, oid("cert")) if oid("cert") else None

    if host:
        s = host.snapshot or {}
        platform = host.platform or "linux"
        system_line = f"{host.name} ({s.get('os') or platform})"
        facts.append(("System", host.name))
        if s.get("os"):
            facts.append(("Betriebssystem", s["os"]))
        if s.get("manufacturer") or s.get("model"):
            facts.append(("Gerät", " ".join(x for x in (s.get("manufacturer"), s.get("model")) if x)))
        facts.append(("IP-Adresse", host.address))
        facts.append(("Zugriff", "Agent" if (host.transport or "ssh") == "agent" else "SSH"))
        if kind in ("cpu", "load"):
            facts.append(("CPU", f"{s.get('cpu')}% · {s.get('cpu_count')} Kerne · {s.get('cpu_model') or ''}".strip()))
            if s.get("load"):
                facts.append(("Load", " / ".join(str(x) for x in s["load"])))
        if kind == "mem":
            m = s.get("mem") or {}
            facts.append(("RAM", f"{m.get('percent')}% belegt von {round((m.get('total') or 0) / 1e9, 1)} GB"))
        if kind == "disk":
            for d in s.get("disks") or []:
                facts.append((f"Laufwerk {d.get('mount')}", f"{d.get('percent')}% belegt · {round((d.get('free') or 0) / 1e9, 1)} GB frei · {d.get('fs')}"))
        if kind == "service":
            facts.append(("Fehlgeschlagene Dienste", ", ".join(s.get("failed_units") or []) or "–"))
        if kind == "container":
            bad = [f"{c.get('name')} ({c.get('status')})" for c in ((s.get("docker") or {}).get("containers") or [])
                   if c.get("state") in ("exited", "dead", "restarting") or c.get("health") == "unhealthy"]
            facts.append(("Container", ", ".join(bad) or "–"))
        if kind in ("updates", "reboot"):
            u = s.get("updates") or {}
            facts.append(("Updates", f"{u.get('count') or 0} ausstehend" + (f", {u.get('security')} Security" if u.get("security") else "")))
            if u.get("reboot_required"):
                facts.append(("Neustart", "erforderlich"))
        if kind == "offline":
            facts.append(("Zuletzt gesehen", _fmt_local(host.last_seen)))
            if host.last_error:
                facts.append(("Letzter Fehler", host.last_error))
        if kind == "check" and suffix.startswith("check"):
            chk = db.get(HostCheck, int(suffix[5:])) if suffix[5:].isdigit() else None
            cr = db.scalar(select(CheckResult).where(CheckResult.check_id == (chk.id if chk else 0),
                                                     CheckResult.host_id == host.id)) if chk else None
            if chk:
                facts.append(("Check", chk.name + (f" ({chk.description})" if chk.description else "")))
            if cr and cr.output:
                facts.append(("Ausgabe", cr.output[:800]))
        if kind == "trigger" and suffix.startswith("trig"):
            te = db.get(TriggerEvent, int(suffix[4:])) if suffix[4:].isdigit() else None
            if te:
                facts.append(("Ereignis", te.title))
                if te.detail:
                    facts.append(("Details", te.detail[:1200]))
    elif device:
        s = device.snapshot or {}
        system_line = f"{device.name} ({device.kind}, {device.address})"
        facts.append(("Gerät", device.name))
        facts.append(("Typ", device.kind))
        facts.append(("Adresse", device.address))
        if s.get("vendor"):
            facts.append(("Hersteller", s["vendor"]))
        if (s.get("system") or {}).get("descr"):
            facts.append(("Beschreibung", s["system"]["descr"][:300]))
        facts.append(("Status", "online" if device.status == "online" else "nicht erreichbar"))
        if device.last_error:
            facts.append(("Letzter Fehler", device.last_error))
    elif cert:
        system_line = f"Zertifikat {cert.name}"
        facts.append(("Zertifikat", cert.name))
        facts.append(("Domains", ", ".join(cert.domains or [])))
        if cert.not_after:
            facts.append(("Läuft ab", _fmt_local(cert.not_after)))
        if cert.last_error:
            facts.append(("Fehler", cert.last_error))

    # assemble the prompt
    p = [f"Du bist ein erfahrener IT-Administrator. Analysiere die folgende Überwachungs-Warnung aus unserem "
         f"IT-Monitoring und hilf mir, sie zu beheben.", "", "## Warnung",
         f"- Art: {kind_label}", f"- Schweregrad: {e.severity}", f"- Meldung: {e.message}",
         f"- Besteht seit: {_fmt_local(e.started)}"]
    if facts:
        p += ["", "## Betroffenes System"]
        p += [f"- {k}: {v}" for k, v in facts]
    p += ["", "## Aufgabe",
          "1. Nenne die wahrscheinlichsten Ursachen für dieses Problem.",
          "2. Gib eine konkrete Schritt-für-Schritt-Anleitung zur Diagnose und Behebung"
          + (f" (mit Beispielbefehlen für {platform})." if platform else "."),
          "3. Nenne mögliche Risiken/Nebenwirkungen und wie ich den Erfolg der Maßnahme überprüfe.",
          "Antworte auf Deutsch, strukturiert und praxisnah."]
    return {"kind": kind, "kind_label": kind_label, "rule_name": rule.name if rule else None,
            "system": system_line, "facts": [{"k": k, "v": v} for k, v in facts], "prompt": "\n".join(p)}


@router.get("/events/{eid}")
def event_detail(eid: int, db: Session = Depends(get_db), _=Depends(current_user)):
    e = _get(db, AlertEvent, eid)
    return {**event_dict(e), **_event_context(db, e)}
