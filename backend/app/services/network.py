"""Polling of SNMP network devices."""
import asyncio
import logging
from datetime import datetime, timedelta, timezone

from sqlalchemy import select

from ..crypto import decrypt_json
from ..db import session
from ..models import NetworkDevice
from ..ws import hub
from . import snmp

log = logging.getLogger("itm.network")
_polling: set[int] = set()


def make_session(d: NetworkDevice, timeout: float = 3) -> snmp.Session:
    sec = decrypt_json(d.secrets)
    v3 = {"username": d.v3_user, "auth_protocol": d.v3_auth, "priv_protocol": d.v3_priv,
          "auth_password": sec.get("auth_password"), "priv_password": sec.get("priv_password")}
    return snmp.Session(d.address, d.port, d.version, sec.get("community"), v3, timeout=timeout)


def device_summary(d: NetworkDevice) -> dict:
    s = d.snapshot or {}
    ports = [p for p in s.get("ports", []) if p.get("physical")]
    watched = set(d.watched_ports or [])
    return {
        "id": d.id, "name": d.name, "address": d.address, "status": d.status, "tags": d.tags or [],
        "last_seen": d.last_seen, "last_error": d.last_error, "version": d.version,
        "sys_name": (s.get("system") or {}).get("name"), "model": (s.get("system") or {}).get("descr", "")[:120],
        "uptime": (s.get("system") or {}).get("uptime"),
        "ports_total": len(ports), "ports_up": sum(1 for p in ports if p["oper"] == "up"),
        "ports_admin_down": sum(1 for p in ports if p["admin"] == "down"),
        "ports_errors": sum(1 for p in ports if p.get("err_delta")),
        "watched_down": sum(1 for p in s.get("ports", []) if p["index"] in watched and p["oper"] != "up"),
        "vlans": len(s.get("vlans", [])), "features": s.get("features", {}),
        "in_rate": sum(p.get("in_rate") or 0 for p in ports), "out_rate": sum(p.get("out_rate") or 0 for p in ports),
    }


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
        sess = make_session(d)
        now = datetime.now(timezone.utc)
        try:
            snap = await asyncio.wait_for(snmp.collect(sess, prev), 120)
            error = None
        except Exception as e:  # noqa: BLE001
            snap, error = None, str(e) or e.__class__.__name__
        finally:
            sess.close()
        with session() as db:
            d = db.get(NetworkDevice, device_id)
            if not d:
                return
            d.last_poll = now
            if snap:
                d.snapshot, d.status, d.last_seen, d.last_error = snap, "online", now, None
            else:
                d.status, d.last_error = "offline", error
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
               if not d.last_poll or now - d.last_poll >= timedelta(seconds=max(30, d.interval or 60) - 5)]
    sem = asyncio.Semaphore(8)

    async def one(i):
        async with sem:
            await poll(i)
    await asyncio.gather(*(one(i) for i in due))
