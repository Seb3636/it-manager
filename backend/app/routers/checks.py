import asyncio
from datetime import datetime, timedelta, timezone

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel
from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from ..db import get_db
from ..models import CheckMetric, CheckResult, Host, HostCheck
from ..security import audit, current_user, require
from ..services import checks as svc

router = APIRouter(prefix="/api", tags=["checks"])


class CheckIn(BaseModel):
    name: str
    description: str | None = None
    type: str
    config: dict = {}
    host_ids: list[int] = []
    tags: list[str] = []
    interval: int = 300
    timeout: int = 30
    sudo: bool = False
    unit: str | None = None
    warn: float | None = None
    crit: float | None = None
    compare: str = "gt"
    pinned: bool = True
    enabled: bool = True


class TestIn(CheckIn):
    host_id: int


def check_dict(c: HostCheck, counts: dict | None = None) -> dict:
    return {"id": c.id, "name": c.name, "description": c.description, "type": c.type, "type_label": svc.TYPES.get(c.type),
            "config": c.config or {}, "host_ids": c.host_ids or [], "tags": c.tags or [], "interval": c.interval,
            "timeout": c.timeout, "sudo": c.sudo, "unit": c.unit, "warn": c.warn, "crit": c.crit, "compare": c.compare,
            "pinned": c.pinned, "enabled": c.enabled, "counts": counts or {}}


def _validate(data: CheckIn):
    if data.type not in svc.TYPES:
        raise HTTPException(400, "Unbekannter Check-Typ")
    cfg = data.config or {}
    if data.type == "trigger":
        _validate_trigger(cfg)
        return
    need = {"command": "command", "service": "unit", "process": "pattern", "file": "path", "tcp": "port"}.get(data.type)
    if need and not str(cfg.get(need) or "").strip():
        raise HTTPException(400, f"Feld „{need}“ fehlt")
    if data.compare not in ("gt", "lt"):
        raise HTTPException(400, "Vergleich muss gt oder lt sein")
    data.interval = max(30, min(int(data.interval), 86400))
    data.timeout = max(2, min(int(data.timeout), 300))
    if cfg.get("value_regex"):
        import re
        try:
            re.compile(cfg["value_regex"])
        except re.error as e:
            raise HTTPException(400, f"Regulärer Ausdruck ungültig: {e}") from e


def _validate_trigger(cfg: dict):
    import re
    src = cfg.get("source")
    if src not in svc.TRIGGER_SOURCES:
        raise HTTPException(400, "Bitte eine Trigger-Quelle wählen")
    if src == "winevent" and not str(cfg.get("channel") or "").strip():
        raise HTTPException(400, "Feld „Protokoll/Kanal“ fehlt (z.B. System, Application, Security)")
    if src == "logfile" and not str(cfg.get("path") or "").strip():
        raise HTTPException(400, "Feld „Pfad der Logdatei“ fehlt")
    if cfg.get("match") and cfg.get("match_mode") == "re":
        try:
            re.compile(cfg["match"])
        except re.error as e:
            raise HTTPException(400, f"Regulärer Ausdruck ungültig: {e}") from e
    if cfg.get("severity") not in (None, "", "warn", "crit"):
        raise HTTPException(400, "Wichtigkeit muss warn oder crit sein")


@router.get("/checks/meta")
def meta(_=Depends(current_user)):
    return {"types": svc.TYPES, "ssh_types": sorted(svc.SSH_TYPES),
            "trigger_sources": svc.TRIGGER_SOURCES,
            "trigger_win": sorted(svc.TRIGGER_WIN), "trigger_linux": sorted(svc.TRIGGER_LINUX)}


@router.get("/checks")
def list_checks(db: Session = Depends(get_db), _=Depends(current_user)):
    counts: dict[int, dict] = {}
    for cid, st in db.execute(select(CheckResult.check_id, CheckResult.status)).all():
        d = counts.setdefault(cid, {})
        d[st] = d.get(st, 0) + 1
    hosts = db.scalars(select(Host)).all()
    out = []
    for c in db.scalars(select(HostCheck).order_by(HostCheck.name)).all():
        d = check_dict(c, counts.get(c.id))
        d["host_count"] = sum(1 for h in hosts if svc.applies(c, h))
        out.append(d)
    return out


@router.post("/checks")
async def create_check(data: CheckIn, db: Session = Depends(get_db), user=Depends(require("admin"))):
    _validate(data)
    c = HostCheck(**data.model_dump())
    db.add(c)
    db.commit()
    audit(user, "check_created", c.name, detail=c.type)
    if c.type == "trigger":
        await svc.push_triggers()
    return check_dict(c)


@router.put("/checks/{cid}")
async def update_check(cid: int, data: CheckIn, db: Session = Depends(get_db), user=Depends(require("admin"))):
    c = db.get(HostCheck, cid)
    if not c:
        raise HTTPException(404)
    was_trigger = c.type == "trigger"
    _validate(data)
    for k, v in data.model_dump().items():
        setattr(c, k, v)
    # re-run soon with the new definition
    db.execute(delete(CheckResult).where(CheckResult.check_id == cid))
    db.commit()
    audit(user, "check_updated", c.name)
    if was_trigger or c.type == "trigger":
        await svc.push_triggers()
    return check_dict(c)


@router.delete("/checks/{cid}")
async def delete_check(cid: int, db: Session = Depends(get_db), user=Depends(require("admin"))):
    c = db.get(HostCheck, cid)
    if not c:
        raise HTTPException(404)
    was_trigger = c.type == "trigger"
    host_ids = [h for (h,) in db.execute(select(CheckResult.host_id).where(CheckResult.check_id == cid)).all()]
    db.delete(c)
    db.commit()
    audit(user, "check_deleted", c.name)
    from ..services.alerts import evaluate_checks
    for hid in host_ids:  # resolves open alarms of this check
        await evaluate_checks(hid)
    if was_trigger:
        await svc.push_triggers()
    return {"ok": True}


@router.post("/checks/test")
async def test_check(data: TestIn, db: Session = Depends(get_db), _=Depends(require("admin"))):
    """Run an (unsaved) check definition once on one host – nothing is stored."""
    _validate(data)
    host = db.get(Host, data.host_id)
    if not host:
        raise HTTPException(404, "Host nicht gefunden")
    if data.type == "trigger":
        return {"status": "unknown", "value": None, "duration_ms": 0,
                "output": "Trigger lassen sich nicht testen – sie laufen auf dem Client und melden sich, sobald das "
                          "Ereignis eintritt. Nach dem Speichern übernimmt der Agent den Trigger innerhalb weniger Sekunden."}
    _ = host.credential
    probe = HostCheck(**data.model_dump(exclude={"host_id"}))
    return await svc.execute(probe, host)


@router.post("/checks/{cid}/run")
async def run_check(cid: int, host_id: int | None = None, db: Session = Depends(get_db), _=Depends(require("operator"))):
    c = db.get(HostCheck, cid)
    if not c:
        raise HTTPException(404)
    if c.type == "trigger":
        raise HTTPException(400, "Trigger laufen auf dem Client und lassen sich nicht manuell ausführen")
    hosts = [h for h in db.scalars(select(Host)).all() if svc.applies(c, h) and (host_id is None or h.id == host_id)]
    for h in hosts:
        _ = h.credential
    db.expunge_all()
    res = await asyncio.gather(*(svc.run_on_host(h, [c]) for h in hosts))
    return [r for rs in res for r in rs]


@router.get("/hosts/{hid}/checks")
def host_checks(hid: int, db: Session = Depends(get_db), _=Depends(current_user)):
    host = db.get(Host, hid)
    if not host:
        raise HTTPException(404)
    results = {r.check_id: r for r in db.scalars(select(CheckResult).where(CheckResult.host_id == hid)).all()}
    out = [svc.result_dict(results.get(c.id), c) for c in db.scalars(select(HostCheck).order_by(HostCheck.name)).all()
           if c.enabled and svc.applies(c, host)]
    order = {"crit": 0, "warn": 1, "unknown": 2, "pending": 3, "ok": 4}
    return sorted(out, key=lambda r: (order.get(r["status"], 9), r["name"].lower()))


@router.post("/hosts/{hid}/checks/run")
async def run_host_checks(hid: int, db: Session = Depends(get_db), _=Depends(require("operator"))):
    host = db.get(Host, hid)
    if not host:
        raise HTTPException(404)
    _ = host.credential
    cs = [c for c in db.scalars(select(HostCheck).where(HostCheck.enabled)).all()
          if c.type != "trigger" and svc.applies(c, host)]
    db.expunge_all()
    await svc.run_on_host(host, cs)
    return host_checks(hid, db)


@router.get("/hosts/{hid}/checks/{cid}/history")
def check_history(hid: int, cid: int, hours: int = 24, db: Session = Depends(get_db), _=Depends(current_user)):
    since = datetime.now(timezone.utc) - timedelta(hours=min(hours, 24 * 31))
    rows = db.scalars(select(CheckMetric).where(CheckMetric.host_id == hid, CheckMetric.check_id == cid,
                                                CheckMetric.ts >= since).order_by(CheckMetric.ts)).all()
    return [{"ts": r.ts, "value": r.value, "status": r.status} for r in rows]


@router.get("/hosts/{hid}/checks/{cid}/events")
def check_events(hid: int, cid: int, limit: int = 50, db: Session = Depends(get_db), _=Depends(current_user)):
    """Recent firings of a trigger check on this host."""
    from ..models import TriggerEvent
    rows = db.scalars(select(TriggerEvent).where(TriggerEvent.host_id == hid, TriggerEvent.check_id == cid)
                      .order_by(TriggerEvent.ts.desc()).limit(min(limit, 500))).all()
    return [{"id": r.id, "ts": r.ts, "severity": r.severity, "title": r.title, "detail": r.detail,
             "source": r.source} for r in rows]


@router.get("/checks/problems")
def problems(request: Request, db: Session = Depends(get_db), user=Depends(current_user)):
    """All non-ok results – for dashboard/widget (of the selected customer)."""
    from ..services import tenancy
    scope = tenancy.selection(request, user)
    rows = db.execute(select(CheckResult, HostCheck, Host).join(HostCheck, HostCheck.id == CheckResult.check_id)
                      .join(Host, Host.id == CheckResult.host_id)
                      .where(HostCheck.enabled, CheckResult.status != "ok")).all()
    return [{"host_id": h.id, "host": h.name, "check_id": c.id, "check": c.name, "status": r.status,
             "output": r.output, "since": r.since} for r, c, h in rows if tenancy.visible(h.customer_id, scope)]

