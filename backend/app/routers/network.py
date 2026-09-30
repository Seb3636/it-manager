import asyncio

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.orm import Session

from ..crypto import decrypt_json, encrypt_json
from ..db import get_db, session
from ..models import NetworkDevice
from ..security import audit, current_user, require
from ..services import network, snmp

router = APIRouter(prefix="/api/network", tags=["network"])


class DeviceIn(BaseModel):
    name: str
    address: str
    port: int = 161
    version: str = "2c"
    community: str | None = None
    v3_user: str | None = None
    v3_auth: str | None = "SHA"
    v3_priv: str | None = "AES"
    auth_password: str | None = None
    priv_password: str | None = None
    tags: list[str] = []
    description: str | None = None
    interval: int = 60


def _get(db, did) -> NetworkDevice:
    d = db.get(NetworkDevice, did)
    if not d:
        raise HTTPException(404, "Gerät nicht gefunden")
    return d


def _apply(d: NetworkDevice, data: DeviceIn):
    if data.version not in ("2c", "3"):
        raise HTTPException(400, "SNMP-Version muss 2c oder 3 sein")
    if data.v3_auth and data.v3_auth not in snmp.AUTH or data.v3_priv and data.v3_priv not in snmp.PRIV:
        raise HTTPException(400, "Ungültiges v3-Protokoll")
    sec = decrypt_json(d.secrets)
    for k in ("community", "auth_password", "priv_password"):
        v = getattr(data, k)
        if v:  # empty = keep
            sec[k] = v
    d.name, d.address, d.port, d.version = data.name, data.address, data.port, data.version
    d.v3_user, d.v3_auth, d.v3_priv = data.v3_user, data.v3_auth, data.v3_priv
    d.tags, d.description, d.interval = data.tags, data.description, max(30, min(data.interval, 3600))
    d.secrets = encrypt_json(sec)


@router.get("/devices")
def list_devices(db: Session = Depends(get_db), _=Depends(current_user)):
    return [network.device_summary(d) for d in db.scalars(select(NetworkDevice).order_by(NetworkDevice.name))]


@router.post("/devices")
async def create_device(data: DeviceIn, db: Session = Depends(get_db), user=Depends(require("admin"))):
    d = NetworkDevice()
    _apply(d, data)
    db.add(d)
    db.commit()
    audit(user, "netdev_created", d.name, d.address)
    asyncio.create_task(network.poll(d.id))
    return network.device_summary(d)


@router.post("/test")
async def test_device(data: DeviceIn, device_id: int | None = None, _=Depends(require("admin"))):
    """Test SNMP credentials before saving (stored secrets are used when fields are left empty)."""
    d = NetworkDevice(secrets=None)
    if device_id:
        with session() as db:
            d.secrets = _get(db, device_id).secrets
    _apply(d, data)
    sess = network.make_session(d, timeout=4)
    try:
        return await asyncio.wait_for(snmp.test(sess), 20)
    except Exception as e:  # noqa: BLE001
        msg = str(e) or e.__class__.__name__
        raise HTTPException(400, f"SNMP-Test fehlgeschlagen: {msg} – Adresse, Port 161/UDP, Community bzw. v3-Zugang "
                                 "und ACL auf dem Switch prüfen")
    finally:
        sess.close()


@router.get("/devices/{did}")
def get_device(did: int, db: Session = Depends(get_db), _=Depends(current_user)):
    d = _get(db, did)
    snap = {k: v for k, v in (d.snapshot or {}).items() if k != "counters"}
    return {**network.device_summary(d), "port": d.port, "description": d.description, "interval": d.interval,
            "v3_user": d.v3_user, "v3_auth": d.v3_auth, "v3_priv": d.v3_priv,
            "secret_keys": sorted(decrypt_json(d.secrets).keys()), "watched_ports": d.watched_ports or [],
            "last_poll": d.last_poll, "snapshot": snap}


@router.put("/devices/{did}")
def update_device(did: int, data: DeviceIn, db: Session = Depends(get_db), user=Depends(require("admin"))):
    d = _get(db, did)
    _apply(d, data)
    db.commit()
    audit(user, "netdev_updated", d.name)
    return network.device_summary(d)


@router.delete("/devices/{did}")
def delete_device(did: int, db: Session = Depends(get_db), user=Depends(require("admin"))):
    d = _get(db, did)
    db.delete(d)
    db.commit()
    audit(user, "netdev_deleted", d.name)
    return {"ok": True}


@router.post("/devices/{did}/poll")
async def poll_device(did: int, _=Depends(require("operator"))):
    await network.poll(did)
    with session() as db:
        return get_device(did, db, None)


class WatchIn(BaseModel):
    ports: list[int]


@router.put("/devices/{did}/watch")
async def set_watch(did: int, data: WatchIn, db: Session = Depends(get_db), user=Depends(require("operator"))):
    d = _get(db, did)
    d.watched_ports = sorted(set(data.ports))
    db.commit()
    audit(user, "netdev_watch", d.name, ", ".join(map(str, d.watched_ports)))
    from ..services.alerts import evaluate_device
    await evaluate_device(did)
    return {"watched_ports": d.watched_ports}


@router.get("/mac/{mac}")
def find_mac(mac: str, db: Session = Depends(get_db), _=Depends(current_user)):
    """Search a MAC (or part of it) across all devices."""
    needle = mac.lower().replace("-", ":").replace(".", "")
    out = []
    for d in db.scalars(select(NetworkDevice)):
        ports = {p["index"]: p for p in (d.snapshot or {}).get("ports", [])}
        for row in (d.snapshot or {}).get("macs", []):
            if needle in row["mac"] or needle.replace(":", "") in row["mac"].replace(":", ""):
                p = ports.get(row["port"], {})
                out.append({"device_id": d.id, "device": d.name, "mac": row["mac"], "vlan": row["vlan"],
                            "port": p.get("name") or row["port"], "port_index": row["port"], "alias": p.get("alias"),
                            "macs_on_port": p.get("macs")})
    return out[:200]
