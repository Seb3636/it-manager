"""Polling of network devices: SNMP (switches, routers, …) or plain ICMP ping (printers, cameras, …)."""
import asyncio
import logging
from datetime import datetime, timedelta, timezone

from sqlalchemy import delete, select

from ..config import METRIC_RETENTION_DAYS
from ..crypto import decrypt_json
from ..db import session
from ..models import NetMetric, NetworkDevice, SnmpCredential
from ..ws import hub
from . import ping, snmp

log = logging.getLogger("itm.network")
_polling: set[int] = set()

KINDS = {"switch": "Switch", "router": "Router", "firewall": "Firewall", "ap": "Access Point", "printer": "Drucker",
         "camera": "Kamera", "ups": "USV", "iot": "IoT/Smart-Home", "server": "Server/Appliance", "other": "Sonstiges"}


def snmp_access(d: NetworkDevice) -> tuple[str, dict, str | None, str | None, str | None]:
    """(version, secrets, v3_user, v3_auth, v3_priv) – from the linked SNMP profile or the device itself."""
    if d.credential_id:
        with session() as db:
            c = db.get(SnmpCredential, d.credential_id)
        if c:
            return c.version, decrypt_json(c.secrets), c.v3_user, c.v3_auth, c.v3_priv
    return d.version, decrypt_json(d.secrets), d.v3_user, d.v3_auth, d.v3_priv


def make_session(d: NetworkDevice, timeout: float = 3) -> snmp.Session:
    version, sec, user, auth, priv = snmp_access(d)
    v3 = {"username": user, "auth_protocol": auth, "priv_protocol": priv,
          "auth_password": sec.get("auth_password"), "priv_password": sec.get("priv_password")}
    return snmp.Session(d.address, d.port, version, sec.get("community"), v3, timeout=timeout)


def device_summary(d: NetworkDevice) -> dict:
    s = d.snapshot or {}
    ports = [p for p in s.get("ports", []) if p.get("physical")]
    watched = set(d.watched_ports or [])
    pg = s.get("ping") or {}
    return {
        "id": d.id, "name": d.name, "address": d.address, "status": d.status, "tags": d.tags or [],
        "kind": d.kind or "switch", "kind_label": KINDS.get(d.kind or "switch", d.kind), "method": d.method or "snmp",
        "last_seen": d.last_seen, "last_error": d.last_error, "version": d.version,
        "sys_name": (s.get("system") or {}).get("name"), "model": (s.get("system") or {}).get("descr", "")[:120],
        "uptime": (s.get("system") or {}).get("uptime"),
        "ports_total": len(ports), "ports_up": sum(1 for p in ports if p["oper"] == "up"),
        "ports_admin_down": sum(1 for p in ports if p["admin"] == "down"),
        "ports_errors": sum(1 for p in ports if p.get("err_delta")),
        "watched_down": sum(1 for p in s.get("ports", []) if p["index"] in watched and p["oper"] != "up"),
        "vlans": len(s.get("vlans", [])), "features": s.get("features", {}),
        "lags_up": sum(1 for p in s.get("ports", []) if p.get("lag") and p["oper"] == "up"),
        "in_rate": sum(p.get("in_rate") or 0 for p in ports) if ports else None,
        "out_rate": sum(p.get("out_rate") or 0 for p in ports) if ports else None,
        "rtt": pg.get("rtt_avg"), "loss": pg.get("loss"),
    }


async def _collect(d: NetworkDevice, prev: dict) -> dict:
    if (d.method or "snmp") == "ping":
        result = await ping.ping(d.address, count=4, timeout=1.5)
        if not result["received"]:
            raise OSError(f"Keine Antwort auf Ping ({result['address']})")
        return {"ts": datetime.now(timezone.utc).timestamp(), "ping": result}
    sess = make_session(d)
    try:
        return await snmp.collect(sess, prev)
    finally:
        sess.close()


def _store_metrics(d: NetworkDevice, snap: dict, now: datetime, db):
    if "ping" in snap:
        p = snap["ping"]
        db.add(NetMetric(device_id=d.id, ts=now, rtt=p.get("rtt_avg"), loss=p.get("loss")))
        return
    ports = [p for p in snap.get("ports", []) if p.get("physical")]
    if not any(p.get("in_rate") is not None for p in ports):
        return  # first poll: no rates yet
    db.add(NetMetric(device_id=d.id, ts=now, in_rate=sum(p.get("in_rate") or 0 for p in ports),
                     out_rate=sum(p.get("out_rate") or 0 for p in ports),
                     ports_up=sum(1 for p in ports if p["oper"] == "up"),
                     errors=sum(p.get("err_delta") or 0 for p in ports)))
    watched = set(d.watched_ports or [])
    for p in snap.get("ports", []):
        if p["index"] in watched:
            db.add(NetMetric(device_id=d.id, port_index=p["index"], ts=now, in_rate=p.get("in_rate"),
                             out_rate=p.get("out_rate"), ports_up=1 if p["oper"] == "up" else 0,
                             errors=p.get("err_delta")))


async def poll(device_id: int):
    if device_id in _polling:
        return
    _polling.add(device_id)
    try:
        with session() as db:
            d = db.get(NetworkDevice, device_id)
            if not d:
                return
            prev = d.snapshot or {}
        now = datetime.now(timezone.utc)
        try:
            snap = await asyncio.wait_for(_collect(d, prev), 120)
            error = None
        except Exception as e:  # noqa: BLE001
            snap, error = None, str(e) or e.__class__.__name__
        with session() as db:
            d = db.get(NetworkDevice, device_id)
            if not d:
                return
            d.last_poll = now
            if snap:
                d.snapshot, d.status, d.last_seen, d.last_error = snap, "online", now, None
                _store_metrics(d, snap, now, db)
            else:
                d.status, d.last_error = "offline", error
                if (d.method or "snmp") == "ping":
                    db.add(NetMetric(device_id=d.id, ts=now, loss=100.0))
                    d.snapshot = {**(d.snapshot or {}), "ping": {**((d.snapshot or {}).get("ping") or {}),
                                                                  "loss": 100.0, "received": 0, "rtt_avg": None}}
            db.commit()
            summary = device_summary(d)
        hub.publish("netdev", summary)
        from .alerts import evaluate_device
        await evaluate_device(device_id)
    finally:
        _polling.discard(device_id)


async def poll_due():
    now = datetime.now(timezone.utc)
    with session() as db:
        due = [d.id for d in db.scalars(select(NetworkDevice))
               if not d.last_poll or now - d.last_poll >= timedelta(seconds=max(15, d.interval or 60) - 5)]
    sem = asyncio.Semaphore(16)

    async def one(i):
        async with sem:
            await poll(i)
    await asyncio.gather(*(one(i) for i in due))


def prune_metrics():
    limit = datetime.now(timezone.utc) - timedelta(days=METRIC_RETENTION_DAYS)
    with session() as db:
        db.execute(delete(NetMetric).where(NetMetric.ts < limit))
        db.commit()
