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
from . import ping, snmp, sophos, sophos_updates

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
    summary = {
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
        "integration": d.integration, **({"sophos": sophos_summary(d)} if d.integration == "sophos" else {}),
    }
    if d.integration == "sophos":
        summary["watched_down"] += len(summary["sophos"]["watched_down"])
    return summary


def license_days(lic: dict) -> int | None:
    if not lic.get("expires"):
        return None
    from datetime import date
    return (date.fromisoformat(lic["expires"]) - date.today()).days


def sophos_summary(d: NetworkDevice) -> dict:
    so = (d.snapshot or {}).get("sophos") or {}
    api, fw = so.get("api") or {}, so.get("snmp") or {}
    watched = set(d.watched_names or [])
    subscribed = [lic for lic in fw.get("licenses", []) if lic["status"] in ("abonniert", "Evaluierung", "abgelaufen")]
    days = [x for x in (license_days(lic) for lic in subscribed) if x is not None]
    svc_bad = [s["name"] for s in api.get("services", []) if s["status"] not in ("RUNNING", "UNREGISTERED")]
    svc_bad += [s["name"] for s in fw.get("services", []) if s["state"] in ("dead", "frozen")]
    return {
        "firmware": fw.get("firmware"), "model": fw.get("device_type"), "hostname": api.get("hostname"),
        "cpu": fw.get("cpu_percent"), "mem": fw.get("mem_percent"), "disk": fw.get("disk_percent"),
        "swap": fw.get("swap_percent"), "live_users": fw.get("live_users"), "ha": fw.get("ha_state_txt"),
        "services_down": sorted(set(svc_bad)),
        "links_up": sum(1 for i in api.get("interfaces", []) if i["connected"]),
        "links_total": len(api.get("interfaces", [])),
        "watched_down": sorted(i["name"] for i in api.get("interfaces", []) if i["name"] in watched and not i["connected"]),
        "vpn_total": len(api.get("vpn", [])) or len(fw.get("ipsec", [])),
        "vpn_down": [t["name"] for t in fw.get("ipsec", []) if t["status"] == "inaktiv"],
        "license_min_days": min(days) if days else None,
        "update_available": bool((so.get("updates") or {}).get("update_available")),
        "update_version": ((so.get("updates") or {}).get("newest") or {}).get("version"),
        "api_ok": bool(api) and not so.get("api_error"), "api_error": so.get("api_error"),
        "snmp_ok": bool(fw), "snmp_error": so.get("snmp_error"),
    }


SOPHOS_API_INTERVAL = 110  # seconds; configuration-type data does not need to be fetched every poll


def sophos_api(d: NetworkDevice) -> sophos.Api | None:
    cfg = d.integration_config or {}
    if d.integration != "sophos" or not cfg.get("url"):
        return None
    return sophos.Api(cfg["url"], cfg.get("username", ""), decrypt_json(d.secrets).get("api_password", ""),
                      bool(cfg.get("verify_tls", False)))


async def _collect_sophos(d: NetworkDevice, prev: dict, base: dict) -> dict:
    """Vendor data on top of SNMP/ping. Errors here never make the device 'offline'."""
    old = prev.get("sophos") or {}
    out = {"api": old.get("api"), "api_error": old.get("api_error"), "snmp": None, "snmp_error": None,
           "updates": old.get("updates")}
    api = sophos_api(d)
    if api and (not old.get("api") or base["ts"] - (old["api"] or {}).get("ts", 0) >= SOPHOS_API_INTERVAL
                or old.get("api_error")):
        try:
            out["api"], out["api_error"] = await asyncio.wait_for(sophos.collect_api(api), 90), None
        except Exception as e:  # noqa: BLE001
            out["api_error"] = str(e) or e.__class__.__name__
    if (d.method or "snmp") == "snmp":
        sess = make_session(d)
        try:
            out["snmp"] = await asyncio.wait_for(sophos.collect_snmp(sess), 60)
        except Exception as e:  # noqa: BLE001
            out["snmp_error"] = str(e) or e.__class__.__name__
        finally:
            sess.close()
    firmware = (out["snmp"] or {}).get("firmware") or ((old.get("snmp") or {}).get("firmware"))
    upd = out["updates"] or {}
    # release notes are cached for 6 h inside sophos_updates; re-evaluate when firmware changed (after an upgrade)
    if firmware and (not upd or base["ts"] - upd.get("checked", 0) > 3600 or upd.get("firmware") != firmware):
        try:
            res = await asyncio.wait_for(sophos_updates.check(firmware), 60)
            if res:
                out["updates"] = {**res, "firmware": firmware}
        except Exception as e:  # noqa: BLE001
            log.info("Sophos-Update-Check fehlgeschlagen: %s", e)
    return out


async def _collect(d: NetworkDevice, prev: dict) -> dict:
    if (d.method or "snmp") == "ping":
        result = await ping.ping(d.address, count=4, timeout=1.5)
        if not result["received"]:
            raise OSError(f"Keine Antwort auf Ping ({result['address']})")
        snap = {"ts": datetime.now(timezone.utc).timestamp(), "ping": result}
    else:
        sess = make_session(d)
        try:
            snap = await snmp.collect(sess, prev)
        finally:
            sess.close()
    if d.integration == "sophos":
        snap["sophos"] = await _collect_sophos(d, prev, snap)
    return snap


def _store_metrics(d: NetworkDevice, snap: dict, now: datetime, db):
    fw = ((snap.get("sophos") or {}).get("snmp")) or {}
    if "ping" in snap:
        p = snap["ping"]
        db.add(NetMetric(device_id=d.id, ts=now, rtt=p.get("rtt_avg"), loss=p.get("loss"),
                         cpu=fw.get("cpu_percent"), mem=fw.get("mem_percent")))
        return
    ports = [p for p in snap.get("ports", []) if p.get("physical")]
    if not any(p.get("in_rate") is not None for p in ports) and not fw:
        return  # first poll: no rates yet
    db.add(NetMetric(device_id=d.id, ts=now, in_rate=sum(p.get("in_rate") or 0 for p in ports),
                     out_rate=sum(p.get("out_rate") or 0 for p in ports),
                     ports_up=sum(1 for p in ports if p["oper"] == "up"),
                     errors=sum(p.get("err_delta") or 0 for p in ports),
                     cpu=fw.get("cpu_percent"), mem=fw.get("mem_percent")))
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
