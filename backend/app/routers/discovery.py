import asyncio

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.orm import Session

from ..db import get_db
from ..models import Credential, Host, NetworkDevice
from ..security import audit, require
from ..services import discovery, monitor, network, tenancy
from .network import DeviceIn, _apply

router = APIRouter(prefix="/api/discovery", tags=["discovery"])


class ScanIn(BaseModel):
    targets: str
    snmp_credential_ids: list[int] = []
    try_public: bool = False


class ImportIn(BaseModel):
    customer_id: int | None = None
    items: list[dict]
    tags: list[str] = []


def _public(scan: dict, with_results: bool = True) -> dict:
    out = {k: scan[k] for k in ("id", "targets", "total", "done", "status", "started", "finished")}
    out["found"] = len(scan["results"])
    out["error"] = scan.get("error")
    if with_results:
        out["results"] = scan["results"]
    return out


@router.post("/scan")
async def start_scan(data: ScanIn, user=Depends(require("admin"))):
    try:
        scan = discovery.start(data.targets, data.snmp_credential_ids, data.try_public, user.username)
    except ValueError as e:
        raise HTTPException(400, str(e)) from e
    audit(user, "discovery_scan", data.targets[:200], detail=f"{scan['total']} Adressen")
    return _public(scan)


@router.get("/scan/latest")
def latest_scan(_=Depends(require("admin"))):
    s = discovery.latest()
    return _public(s) if s else None


@router.get("/scan/{sid}")
def get_scan(sid: str, _=Depends(require("admin"))):
    s = discovery.get(sid)
    if not s:
        raise HTTPException(404, "Scan nicht gefunden (abgelaufen oder Server neu gestartet)")
    return _public(s)


@router.post("/scan/{sid}/cancel")
def cancel_scan(sid: str, _=Depends(require("admin"))):
    s = discovery.get(sid)
    if not s:
        raise HTTPException(404)
    s["cancel"] = True
    return {"ok": True}


@router.post("/import")
async def import_items(data: ImportIn, request: Request, db: Session = Depends(get_db), user=Depends(require("admin"))):
    cust = tenancy.assign(request, user, data.customer_id)
    # the same private address can exist at several customers – only duplicates within this customer are skipped
    existing = {h.address for h in db.scalars(select(Host).where(Host.customer_id == cust)).all()} | \
        {d.address for d in db.scalars(select(NetworkDevice).where(NetworkDevice.customer_id == cust)).all()}
    created, skipped, errors = [], [], []
    for raw in data.items:
        it = {**raw}
        as_ = it.get("as")
        ip, name = it.get("ip", "").strip(), (it.get("name") or it.get("ip") or "").strip()
        tags = sorted(set((it.get("tags") or []) + data.tags))
        if as_ not in ("host", "ping", "snmp"):
            continue
        if ip in existing:
            skipped.append(f"{name} ({ip}): Adresse schon vorhanden")
            continue
        try:
            if as_ == "host":
                cred = it.get("credential_id")
                if cred and not db.get(Credential, cred):
                    raise ValueError("SSH-Zugang nicht gefunden")
                h = Host(name=name, address=ip, port=22, credential_id=cred, tags=tags, customer_id=cust,
                         description=it.get("description"), monitor_mode="ssh" if cred else "none",
                         platform=it.get("platform") if it.get("platform") in ("linux", "windows") else "auto")
                db.add(h)
                db.commit()
                if cred:
                    asyncio.create_task(monitor.poll_ssh(h))
                created.append({"type": "host", "id": h.id, "name": h.name})
            else:
                d = NetworkDevice()
                _apply(d, DeviceIn(name=name, address=ip, kind=it.get("kind") or "other", method=as_,
                                   credential_id=it.get("credential_id") if as_ == "snmp" else None,
                                   tags=tags, description=it.get("description"), interval=60))
                d.customer_id = cust
                db.add(d)
                db.commit()
                asyncio.create_task(network.poll(d.id))
                created.append({"type": "device", "id": d.id, "name": d.name})
            existing.add(ip)
        except HTTPException as e:
            db.rollback()
            errors.append(f"{name} ({ip}): {e.detail}")
        except Exception as e:  # noqa: BLE001
            db.rollback()
            errors.append(f"{name} ({ip}): {e}")
    if created:
        audit(user, "discovery_import", f"{len(created)} Objekte",
              detail=", ".join(f"{c['type']}:{c['name']}" for c in created)[:1000])
    return {"created": created, "skipped": skipped, "errors": errors}
