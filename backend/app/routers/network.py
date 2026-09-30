import asyncio
from datetime import datetime, timedelta, timezone

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.orm import Session

from ..crypto import decrypt_json, encrypt_json
from ..db import get_db, session
from ..models import NetMetric, NetworkDevice, SnmpCredential
from ..security import audit, current_user, require
from ..services import network, ping, snmp

router = APIRouter(prefix="/api/network", tags=["network"])


def _get(db, model, oid):
    o = db.get(model, oid)
    if not o:
        raise HTTPException(404, "Nicht gefunden")
    return o


def _check_v3(auth, priv):
    if auth and auth not in snmp.AUTH or priv and priv not in snmp.PRIV:
        raise HTTPException(400, "Ungültiges v3-Protokoll")


def _merge_secrets(current: str | None, data) -> str | None:
    sec = decrypt_json(current)
    for k in ("community", "auth_password", "priv_password"):
        v = getattr(data, k, None)
        if v:  # empty = keep
            sec[k] = v
    return encrypt_json(sec)


# ------------------------------------------------------------------ SNMP profiles
class SnmpCredIn(BaseModel):
    name: str
    version: str = "2c"
    community: str | None = None
    v3_user: str | None = None
    v3_auth: str | None = "SHA"
    v3_priv: str | None = "AES"
    auth_password: str | None = None
    priv_password: str | None = None


def cred_dict(c: SnmpCredential, db=None) -> dict:
    used = 0
    if db is not None:
        used = len(db.scalars(select(NetworkDevice.id).where(NetworkDevice.credential_id == c.id)).all())
    return {"id": c.id, "name": c.name, "version": c.version, "v3_user": c.v3_user, "v3_auth": c.v3_auth,
            "v3_priv": c.v3_priv, "secret_keys": sorted(decrypt_json(c.secrets).keys()), "used_by": used}


@router.get("/credentials")
def list_creds(db: Session = Depends(get_db), _=Depends(require("operator"))):
    return [cred_dict(c, db) for c in db.scalars(select(SnmpCredential).order_by(SnmpCredential.name))]


def _apply_cred(c: SnmpCredential, data: SnmpCredIn):
    if data.version not in ("2c", "3"):
        raise HTTPException(400, "SNMP-Version muss 2c oder 3 sein")
    _check_v3(data.v3_auth, data.v3_priv)
    c.name, c.version, c.v3_user, c.v3_auth, c.v3_priv = data.name, data.version, data.v3_user, data.v3_auth, data.v3_priv
    c.secrets = _merge_secrets(c.secrets, data)


@router.post("/credentials")
def create_cred(data: SnmpCredIn, db: Session = Depends(get_db), user=Depends(require("admin"))):
    c = SnmpCredential()
    _apply_cred(c, data)
    db.add(c)
    db.commit()
    audit(user, "snmp_credential_created", c.name)
    return cred_dict(c, db)


@router.put("/credentials/{cid}")
def update_cred(cid: int, data: SnmpCredIn, db: Session = Depends(get_db), user=Depends(require("admin"))):
    c = _get(db, SnmpCredential, cid)
    _apply_cred(c, data)
    db.commit()
    audit(user, "snmp_credential_updated", c.name)
    return cred_dict(c, db)


@router.delete("/credentials/{cid}")
def delete_cred(cid: int, db: Session = Depends(get_db), user=Depends(require("admin"))):
    c = _get(db, SnmpCredential, cid)
    db.delete(c)
    db.commit()
    audit(user, "snmp_credential_deleted", c.name)
    return {"ok": True}


# ------------------------------------------------------------------ devices
class DeviceIn(BaseModel):
    name: str
    address: str
    kind: str = "switch"
    method: str = "snmp"
    port: int = 161
    credential_id: int | None = None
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


def _apply(d: NetworkDevice, data: DeviceIn):
    if data.method not in ("snmp", "ping"):
        raise HTTPException(400, "Methode muss snmp oder ping sein")
    if data.kind not in network.KINDS:
        raise HTTPException(400, "Unbekannter Gerätetyp")
    if data.version not in ("2c", "3"):
        raise HTTPException(400, "SNMP-Version muss 2c oder 3 sein")
    _check_v3(data.v3_auth, data.v3_priv)
    d.name, d.address, d.kind, d.method, d.port = data.name.strip(), data.address.strip(), data.kind, data.method, data.port
    d.credential_id = data.credential_id if data.method == "snmp" else None
    d.version, d.v3_user, d.v3_auth, d.v3_priv = data.version, data.v3_user, data.v3_auth, data.v3_priv
    d.tags, d.description = data.tags, data.description
    d.interval = max(15 if data.method == "ping" else 30, min(data.interval, 3600))
    d.secrets = _merge_secrets(d.secrets, data)


@router.get("/meta")
def meta(_=Depends(current_user)):
    return {"kinds": network.KINDS}


@router.get("/devices")
def list_devices(db: Session = Depends(get_db), _=Depends(current_user)):
    return [network.device_summary(d) for d in db.scalars(select(NetworkDevice).order_by(NetworkDevice.name))]


@router.post("/devices")
async def create_device(data: DeviceIn, db: Session = Depends(get_db), user=Depends(require("admin"))):
    d = NetworkDevice()
    _apply(d, data)
    db.add(d)
    db.commit()
    audit(user, "netdev_created", d.name, f"{d.method} {d.address}")
    asyncio.create_task(network.poll(d.id))
    return network.device_summary(d)


@router.post("/test")
async def test_device(data: DeviceIn, device_id: int | None = None, _=Depends(require("admin"))):
    """Test before saving (stored secrets are used when fields are left empty)."""
    if data.method == "ping":
        try:
            r = await ping.ping(data.address, count=3, timeout=1.5)
        except OSError as e:
            raise HTTPException(400, str(e))
        if not r["received"]:
            raise HTTPException(400, f"Keine Antwort von {r['address']} (Gerät aus, ICMP gesperrt oder Firewall?)")
        return {"name": r["address"], "descr": f"{r['received']}/{r['sent']} Antworten, Ø {r['rtt_avg']} ms"}
    d = NetworkDevice(secrets=None)
    if device_id:
        with session() as db:
            d.secrets = _get(db, NetworkDevice, device_id).secrets
    _apply(d, data)
    sess = network.make_session(d, timeout=4)
    try:
        return await asyncio.wait_for(snmp.test(sess), 20)
    except Exception as e:  # noqa: BLE001
        msg = str(e) or e.__class__.__name__
        raise HTTPException(400, f"SNMP-Test fehlgeschlagen: {msg} – Adresse, Port 161/UDP, Community bzw. v3-Zugang "
                                 "und ACL auf dem Gerät prüfen")
    finally:
        sess.close()


@router.get("/devices/{did}")
def get_device(did: int, db: Session = Depends(get_db), _=Depends(current_user)):
    d = _get(db, NetworkDevice, did)
    snap = {k: v for k, v in (d.snapshot or {}).items() if k != "counters"}
    return {**network.device_summary(d), "port": d.port, "description": d.description, "interval": d.interval,
            "credential_id": d.credential_id, "v3_user": d.v3_user, "v3_auth": d.v3_auth, "v3_priv": d.v3_priv,
            "secret_keys": sorted(decrypt_json(d.secrets).keys()), "watched_ports": d.watched_ports or [],
            "last_poll": d.last_poll, "snapshot": snap}


@router.put("/devices/{did}")
def update_device(did: int, data: DeviceIn, db: Session = Depends(get_db), user=Depends(require("admin"))):
    d = _get(db, NetworkDevice, did)
    _apply(d, data)
    db.commit()
    audit(user, "netdev_updated", d.name)
    return network.device_summary(d)


@router.delete("/devices/{did}")
def delete_device(did: int, db: Session = Depends(get_db), user=Depends(require("admin"))):
    d = _get(db, NetworkDevice, did)
    db.delete(d)
    db.commit()
    audit(user, "netdev_deleted", d.name)
    return {"ok": True}


@router.post("/devices/{did}/poll")
async def poll_device(did: int, _=Depends(require("operator"))):
    await network.poll(did)
    with session() as db:
        return get_device(did, db, None)


@router.get("/devices/{did}/metrics")
def device_metrics(did: int, hours: float = 6, port: int | None = None, db: Session = Depends(get_db),
                   _=Depends(current_user)):
    since = datetime.now(timezone.utc) - timedelta(hours=hours)
    q = select(NetMetric).where(NetMetric.device_id == did, NetMetric.ts >= since)
    q = q.where(NetMetric.port_index == port) if port is not None else q.where(NetMetric.port_index.is_(None))
    rows = db.scalars(q.order_by(NetMetric.ts)).all()
    bucket = max(1, len(rows) // 400)
    out = []
    for i in range(0, len(rows), bucket):
        chunk = rows[i:i + bucket]

        def avg(attr, agg=None):
            vals = [getattr(r, attr) for r in chunk if getattr(r, attr) is not None]
            if not vals:
                return None
            return round(agg(vals) if agg else sum(vals) / len(vals), 2)
        out.append({"ts": chunk[-1].ts, "in_rate": avg("in_rate"), "out_rate": avg("out_rate"),
                    "ports_up": avg("ports_up", min), "errors": avg("errors", sum), "rtt": avg("rtt"),
                    "loss": avg("loss", max)})
    return out


class WatchIn(BaseModel):
    ports: list[int]


@router.put("/devices/{did}/watch")
async def set_watch(did: int, data: WatchIn, db: Session = Depends(get_db), user=Depends(require("operator"))):
    d = _get(db, NetworkDevice, did)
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
