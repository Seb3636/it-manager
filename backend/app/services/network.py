"""Polling of network devices: SNMP (switches, routers, …) or plain ICMP ping (printers, cameras, …)."""
import asyncio
import logging
import re
from datetime import datetime, timedelta, timezone

from sqlalchemy import delete, select

from ..config import METRIC_RETENTION_DAYS
from ..crypto import decrypt_json
from ..db import session
from ..models import NetMetric, NetworkDevice, SnmpCredential
from ..ws import hub
from . import agentlink, catalog, fritzbox, ping, probe, proxmox, snmp, sophos, sophos_updates, synology, unifi, ups

log = logging.getLogger("itm.network")
_polling: set[int] = set()

KINDS = {"switch": "Switch", "router": "Router", "firewall": "Firewall", "ap": "Access Point", "printer": "Drucker",
         "camera": "Kamera", "ups": "USV", "iot": "IoT/Smart-Home", "server": "Server/Appliance",
         "hypervisor": "Hypervisor", "controller": "Controller", "other": "Sonstiges"}
INTEGRATIONS = {"sophos": "Sophos Firewall", "proxmox": "Proxmox VE", "unifi": "UniFi Network", "fritzbox": "AVM FRITZ!Box",
                "ups": "USV (SNMP)"}


def snmp_access(d: NetworkDevice) -> tuple[str, dict, str | None, str | None, str | None]:
    """(version, secrets, v3_user, v3_auth, v3_priv) – from the linked SNMP profile or the device itself."""
    if d.credential_id:
        with session() as db:
            c = db.get(SnmpCredential, d.credential_id)
        if c:
            return c.version, decrypt_json(c.secrets), c.v3_user, c.v3_auth, c.v3_priv
    return d.version, decrypt_json(d.secrets), d.v3_user, d.v3_auth, d.v3_priv


def make_session(d: NetworkDevice, timeout: float = 3, profile: str | None = None, via_probe: bool = False) -> snmp.Session:
    version, sec, user, auth, priv = snmp_access(d)
    v3 = {"username": user, "auth_protocol": auth, "priv_protocol": priv,
          "auth_password": sec.get("auth_password"), "priv_password": sec.get("priv_password")}
    p = snmp.PROFILES.get(profile or "") or {"timeout": timeout, "retries": 1, "reps": 30}
    return snmp.Session(d.address, d.port, version, sec.get("community"), v3,
                        timeout=p["timeout"] + (2 if via_probe else 0), retries=p["retries"], reps=p["reps"], pace=p.get("pace", 0))


def snmp_profile(d: NetworkDevice, prev: dict) -> tuple[str, bool]:
    """(profile, automatic): fixed in the device settings, else learned from earlier polls, else by vendor."""
    forced = (d.integration_config or {}).get("snmp_profile")
    if forced in snmp.PROFILES:
        return forced, False
    chosen = snmp.VENDORS.get((d.integration_config or {}).get("vendor") or 0)
    if chosen:  # vendor chosen in the device settings: its profile applies from the very first query
        return chosen["profile"], True
    learned = (prev.get("snmp_diag") or {}).get("profile")
    if learned in snmp.PROFILES:
        return learned, True
    v = snmp.vendor((prev.get("system") or {}).get("object_id")) or {}
    return v.get("profile", "fast"), True


def _struggled(snap: dict) -> bool:
    """Interface tables incomplete -> the device could not keep up with the fast profile."""
    t = (snap.get("snmp_diag") or {}).get("tables") or {}
    return any((t.get(k) or {}).get("partial") or (t.get(k) or {}).get("error") for k in ("if", "ifx"))


async def _snmp_collect(d: NetworkDevice, prev: dict, profile: str, via_probe: bool) -> dict:
    sess = make_session(d, profile=profile, via_probe=via_probe)
    try:
        snap = await snmp.collect(sess, prev, parallel=snmp.PROFILES[profile]["parallel"])
        # Synology NAS: read the vendor MIBs in the same session (gentle: a few GETs + two small walks)
        ent = (snmp.vendor((snap.get("system") or {}).get("object_id")) or {}).get("enterprise")
        if ent == 6574 or (d.integration_config or {}).get("vendor") == 6574:
            try:
                snap["synology"] = await synology.collect(sess)
            except Exception as e:  # noqa: BLE001 – NAS extras must never fail the whole poll
                snap["synology"] = {"error": str(e) or e.__class__.__name__}
    finally:
        sess.close()
    snap["snmp_diag"]["profile"] = profile
    return snap


PING_OFFLINE_DELAY = 5  # minutes: short ping outages (Wi-Fi, reboots) should not alert
DEFAULT_OFFLINE_DELAY = 5  # minutes before "nicht erreichbar"; also shields devices polled via a flapping probe host


def offline_delay(d: NetworkDevice) -> int:
    """Minutes a device must be unreachable before „nicht erreichbar“ is raised."""
    if d.offline_delay is not None:
        return d.offline_delay
    return PING_OFFLINE_DELAY if (d.method or "snmp") == "ping" else DEFAULT_OFFLINE_DELAY


# ------------------------------------------------------------------ Proxmox cluster: one entry speaks for all nodes
CLUSTER_STALE = 900  # seconds without fresh API data before the other entries of the cluster report for themselves again


def _is_cluster(d: NetworkDevice) -> bool:
    return d.integration == "proxmox" and bool((d.integration_config or {}).get("cluster"))


def _same_cluster(leader: NetworkDevice, d: NetworkDevice) -> bool:
    """Is `d` just another entry for the cluster of `leader`?"""
    def info(x):
        api = ((x.snapshot or {}).get("proxmox") or {}).get("api") or {}
        return (api.get("cluster") or {}).get("name"), {n["name"] for n in api.get("nodes", [])}
    (name1, nodes1), (name2, nodes2) = info(leader), info(d)
    if name1 and nodes2:  # both known: the cluster itself decides (IPs may repeat between sites)
        return name1 == name2 and bool(nodes1 & nodes2)
    cfg = leader.integration_config or {}
    url = ((d.integration_config or {}).get("url") or "").lower()
    return bool(url) and url in {(u or "").lower() for u in [cfg.get("url"), *(n.get("url") for n in cfg.get("cluster_nodes") or [])]}


def cluster_leader(d: NetworkDevice, db) -> NetworkDevice | None:
    """Cluster entry that already reports everything `d` would report; None = `d` reports itself.
    A paused entry or one without fresh data does not count, so no alert gets lost."""
    if d.integration != "proxmox" or d.id is None:
        return None
    now = datetime.now(timezone.utc).timestamp()
    for x in db.scalars(select(NetworkDevice).where(NetworkDevice.integration == "proxmox", NetworkDevice.id != d.id,
                                                    NetworkDevice.paused.isnot(True)).order_by(NetworkDevice.id)):
        if not _is_cluster(x) or x.customer_id != d.customer_id or _is_cluster(d) and x.id > d.id:
            continue
        ts = (((x.snapshot or {}).get("proxmox") or {}).get("api") or {}).get("ts") or 0
        if now - ts <= max(CLUSTER_STALE, 3 * (x.interval or 60)) and _same_cluster(x, d):
            return x
    return None


def cluster_group(d: NetworkDevice, db) -> list[NetworkDevice]:
    """All entries of the same cluster, the reporting one first; [d] without cluster mode."""
    leader = cluster_leader(d, db) or d
    if not _is_cluster(leader):
        return [d]
    others = db.scalars(select(NetworkDevice).where(NetworkDevice.integration == "proxmox", NetworkDevice.id != leader.id)).all()
    return [leader, *(x for x in others if (cluster_leader(x, db) or x).id == leader.id)]


def device_summary(d: NetworkDevice) -> dict:
    s = d.snapshot or {}
    ports = [p for p in s.get("ports", []) if p.get("physical")]
    watched = set(d.watched_ports or [])
    pg = s.get("ping") or {}
    summary = {
        "id": d.id, "name": d.name, "address": d.address, "status": d.status, "tags": d.tags or [], "customer_id": d.customer_id,
        "kind": d.kind or "switch", "kind_label": catalog.kind_label(d.kind or "switch"), "method": d.method or "snmp",
        "paused": bool(d.paused), "snmp_blocked": d.snmp_blocked,
        "offline_delay": d.offline_delay, "offline_delay_effective": offline_delay(d),
        "unifi_ctrl_id": d.unifi_ctrl_id, "unifi_mac": d.unifi_mac,
        "ups": {k: (s.get("ups") or {}).get(k) for k in ("on_battery", "output_state", "charge", "runtime_min", "load",
                                                         "battery_state", "problems", "model")} if s.get("ups") else None,
        "unifi_dev": {k: (s.get("unifi_dev") or {}).get(k) for k in ("clients", "firmware_updatable", "model", "controller")}
        if s.get("unifi_dev") else None,
        "synology": {k: (s.get("synology") or {}).get(k) for k in ("ok", "status_label", "temperature", "model",
                     "disks_ok", "disks_total", "raids_ok", "raids_total", "upgrade_available", "problems")}
        if s.get("synology") else None,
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
        "integration": d.integration,
        "probe_host_id": d.probe_host_id, "probe": probe.probe_name(d.probe_host_id), "host_id": d.host_id,
    }
    fn = {"sophos": sophos_summary, "proxmox": proxmox_summary, "unifi": unifi_summary,
          "fritzbox": fritz_summary}.get(d.integration or "")
    if fn:
        summary[d.integration] = fn(d)
        if d.integration == "proxmox":
            with session() as db:
                leader = cluster_leader(d, db)
            summary["proxmox"]["reported_by"] = {"id": leader.id, "name": leader.name} if leader else None
            if leader:  # counted once, at the cluster entry
                summary["proxmox"]["watched_down"] = []
        summary["watched_down"] += len(summary[d.integration].get("watched_down", []))
    return summary


def proxmox_summary(d: NetworkDevice) -> dict:
    px = (d.snapshot or {}).get("proxmox") or {}
    api = px.get("api") or {}
    nodes, guests = api.get("nodes", []), api.get("guests", [])
    online = [n for n in nodes if n.get("online")]
    watched = set(d.watched_names or [])
    storages = [st for st in api.get("storages", []) if st.get("percent") is not None]
    avg = lambda key: round(sum(n[key] for n in online if n.get(key) is not None) / len(online), 1) \
        if online and any(n.get(key) is not None for n in online) else None  # noqa: E731
    return {
        "version": api.get("version"), "cluster": (api.get("cluster") or {}).get("name"),
        "quorate": (api.get("cluster") or {}).get("quorate"),
        "nodes_online": len(online), "nodes_total": len(nodes), "cpu": avg("cpu"), "mem": avg("mem"),
        "guests_running": sum(1 for g in guests if g["running"]), "guests_total": len(guests),
        "vms": sum(1 for g in guests if g["type"] == "qemu"), "containers": sum(1 for g in guests if g["type"] == "lxc"),
        "watched_down": sorted(f'{g["vmid"]} {g["name"]}' for g in guests if f'vm:{g["vmid"]}' in watched and not g["running"]),
        "storage_max": max((st["percent"] for st in storages), default=None),
        "updates": sum(n.get("updates") or 0 for n in online),
        "pve_update": next((n.get("pve_update") for n in online if n.get("pve_update")), None),
        "backups_failed": sum(1 for b in api.get("backups", []) if not b["ok"] and b.get("end")),
        "backups_ok": sum(1 for b in api.get("backups", []) if b["ok"]),
        "disks_bad": sum(1 for n in online for dk in n.get("disks", []) if dk.get("health") not in (None, "", "PASSED", "OK", "UNKNOWN")),
        "api_ok": bool(api) and not px.get("api_error"), "api_error": px.get("api_error"),
        "cluster_mode": _is_cluster(d), "via": px.get("via"), "failed_nodes": px.get("failed_nodes") or [],
    }


def unifi_summary(d: NetworkDevice) -> dict:
    ui = (d.snapshot or {}).get("unifi") or {}
    api = ui.get("api") or {}
    devs = api.get("devices", [])
    return {
        "version": api.get("version"), "site": (api.get("site") or {}).get("name"),
        "devices_online": sum(1 for x in devs if x["online"]), "devices_total": len(devs),
        "devices_offline": sorted(x["name"] for x in devs if not x["online"]),
        "firmware_updates": sorted(x["name"] for x in devs if x.get("firmware_updatable")),
        "aps": sum(1 for x in devs if "accessPoint" in (x.get("features") or [])),
        "switches": sum(1 for x in devs if "switching" in (x.get("features") or [])),
        "clients": api.get("clients_total"), "clients_by_type": api.get("clients_by_type") or {},
        "api_ok": bool(api) and not ui.get("api_error"), "api_error": ui.get("api_error"),
    }


def fritz_summary(d: NetworkDevice) -> dict:
    fb = (d.snapshot or {}).get("fritzbox") or {}
    api = fb.get("api") or {}
    w = api.get("wan") or {}
    hosts = api.get("hosts") or []
    return {
        "model": api.get("model"), "firmware": api.get("firmware"),
        "connected": w.get("connected"), "ipv4": w.get("ipv4"), "access_type": w.get("access_type"),
        "rate_down": w.get("rate_down"), "rate_up": w.get("rate_up"), "max_down": w.get("max_down"), "max_up": w.get("max_up"),
        "hosts_active": sum(1 for h in hosts if h.get("active")), "hosts_total": len(hosts),
        "wlan_clients": sum(x.get("clients") or 0 for x in api.get("wlans") or []),
        "update": (api.get("update") or {}).get("version") if (api.get("update") or {}).get("available") else None,
        "api_ok": bool(api) and not fb.get("api_error"), "api_error": fb.get("api_error"),
    }


async def fritz_collect(d: NetworkDevice) -> dict:
    cfg = d.integration_config or {}
    return await fritzbox.collect(d.address, cfg.get("user") or "", decrypt_json(d.secrets).get("fritz_password", ""),
                                  bool(cfg.get("tls")), cfg.get("port"))


async def fritz_action(d: NetworkDevice, name: str, **kw) -> str:
    view = await _probe_view(d) if d.probe_host_id else d
    cfg = view.integration_config or {}
    return await fritzbox.action(view.address, cfg.get("user") or "", decrypt_json(d.secrets).get("fritz_password", ""),
                                 bool(cfg.get("tls")), cfg.get("port"), name, **kw)


async def _probe_view(d: NetworkDevice) -> NetworkDevice:
    """Transient copy of the device whose addresses point at local forwarders through the probe's agent."""
    pid = d.probe_host_id
    cfg = dict(d.integration_config or {})
    port = d.port
    if cfg.get("url"):
        cfg["orig_url"] = cfg["url"]
        cfg["url"] = await probe.rewrite_url(pid, cfg["url"])
        cfg["verify_tls"] = False  # the certificate cannot match 127.0.0.1
    if d.integration == "fritzbox":
        cfg["port"] = await probe.tcp_forward(pid, d.address, 49443 if cfg.get("tls") else 49000)
    if (d.method or "snmp") == "snmp":
        port = await probe.udp_forward(pid, d.address, d.port or 161)
    return NetworkDevice(id=d.id, name=d.name, kind=d.kind, method=d.method, address="127.0.0.1", port=port,
                         version=d.version, credential_id=d.credential_id, secrets=d.secrets, v3_user=d.v3_user,
                         v3_auth=d.v3_auth, v3_priv=d.v3_priv, integration=d.integration, integration_config=cfg,
                         watched_names=d.watched_names, watched_ports=d.watched_ports, tags=d.tags)


def proxmox_api(d: NetworkDevice) -> proxmox.Api | None:
    cfg = d.integration_config or {}
    if d.integration != "proxmox" or not cfg.get("url"):
        return None
    return proxmox.Api(cfg["url"], cfg.get("token_id", ""), decrypt_json(d.secrets).get("pve_token_secret", ""),
                       bool(cfg.get("verify_tls", False)))


def cluster_views(d: NetworkDevice) -> list[NetworkDevice]:
    """The device itself, then one transient copy per fallback node of the cluster."""
    from urllib.parse import urlparse
    from ..models import Host
    views = [d]
    for n in ((d.integration_config or {}).get("cluster_nodes") or []) if _is_cluster(d) else []:
        with session() as db:
            h = db.get(Host, n["host_id"]) if n.get("host_id") else None
        if h and (h.transport or "ssh") == "agent":
            via = h.id  # through the node's own agent: works even if the first node (and its agent) is down
        elif d.probe_host_id and (d.probe_host_id != d.host_id or not h) and agentlink.is_connected(d.probe_host_id):
            via = d.probe_host_id
        else:
            via = None
        views.append(NetworkDevice(
            id=d.id, name=d.name, kind=d.kind, method="ping", address=urlparse(n["url"]).hostname, port=d.port, version=d.version,
            secrets=d.secrets, integration="proxmox", integration_config={**d.integration_config, "url": n["url"]},
            probe_host_id=via, host_id=d.host_id, watched_names=d.watched_names, watched_ports=d.watched_ports, tags=d.tags))
    return views


async def proxmox_live_api(d: NetworkDevice) -> proxmox.Api | None:
    """API access for a write action. Cluster mode: the first node that answers (a read-only request decides)."""
    if not _is_cluster(d):
        return proxmox_api(d)
    last = ((d.snapshot or {}).get("proxmox") or {}).get("via")
    errors = []
    for v in sorted(cluster_views(d), key=lambda x: x.integration_config["url"] != last):
        try:
            api = proxmox_api(await _probe_view(v) if v.probe_host_id else v)
            await asyncio.wait_for(api.version(), 8)
            return api
        except Exception as e:  # noqa: BLE001
            errors.append(f"{v.address}: {str(e) or e.__class__.__name__}")
    raise proxmox.ProxmoxError("Kein Cluster-Node erreichbar – " + " · ".join(errors))


def unifi_api(d: NetworkDevice) -> unifi.Api | None:
    cfg = d.integration_config or {}
    if d.integration != "unifi" or not cfg.get("url"):
        return None
    return unifi.Api(cfg["url"], decrypt_json(d.secrets).get("unifi_api_key", ""), cfg.get("site"),
                     bool(cfg.get("verify_tls", False)), display_url=cfg.get("orig_url"))


def _console_url(url: str) -> str | None:
    """https://10.0.0.5:8443 -> https://10.0.0.5 (UniFi OS consoles serve the Network app on 443 under /proxy/network)."""
    from urllib.parse import urlparse
    u = urlparse(url)
    return f"{u.scheme}://{u.hostname}" if u.port and u.port != 443 and u.hostname else None


async def _collect_vendor(d: NetworkDevice, prev: dict, real: NetworkDevice | None = None) -> dict:
    """Proxmox/UniFi API data; errors are recorded but never make the device 'offline' on their own."""
    old = prev.get(d.integration) or {}
    api = proxmox_api(d) if d.integration == "proxmox" else unifi_api(d)
    if not api:
        return {"api": None, "api_error": "Integration nicht konfiguriert"}
    try:
        mod = proxmox if d.integration == "proxmox" else unifi
        return {"api": await asyncio.wait_for(mod.collect(api), 90), "api_error": None}
    except Exception as e:  # noqa: BLE001
        err = str(e) or e.__class__.__name__
    # UniFi on a console addressed with a port (e.g. :8443): try the console address itself (read-only)
    orig = (real or d).integration_config.get("url") if (real or d).integration_config else None
    alt = _console_url(orig or "") if d.integration == "unifi" and "Integration-API" in err else None
    if alt:
        try:
            url = await probe.rewrite_url(real.probe_host_id, alt) if real is not None and real.probe_host_id else alt
            cfg = d.integration_config or {}
            api2 = unifi.Api(url, decrypt_json(d.secrets).get("unifi_api_key", ""), cfg.get("site"), False, display_url=alt)
            data = await asyncio.wait_for(unifi.collect(api2), 90)
            data["url_note"] = f"Erreichbar unter {alt} statt {orig} – bitte die URL in den Geräte-Einstellungen anpassen."
            return {"api": data, "api_error": None}
        except Exception as e2:  # noqa: BLE001
            err = f"{err} · Auch unter {alt}: {str(e2) or e2.__class__.__name__}"
    return {"api": old.get("api"), "api_error": err}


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
    svc_bad = [s["name"] for s in api.get("services", []) if s["status"] not in ("RUNNING", "UNREGISTERED", "UNTOUCHED")]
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


CERT_CHECK_INTERVAL = 6 * 3600


def _cert_targets(real: NetworkDevice, api: dict) -> list[tuple]:
    """(certificate, usage label, host, port, sni, domains) for every TLS endpoint that uses a firewall certificate."""
    from urllib.parse import urlparse
    import ipaddress
    u = urlparse((real.integration_config or {}).get("url") or "")
    ips = {}
    for i in api.get("interfaces") or []:
        if i.get("ip"):
            ips.setdefault(i.get("hardware") or "", i["ip"])
            ips.setdefault(i.get("name") or "", i["ip"])

    def is_ip(h):
        try:
            ipaddress.ip_address(h)
            return True
        except ValueError:
            return False
    out = []
    for c in api.get("certificates") or []:
        for us in c["usage"]:
            if us["kind"] == "webadmin" and u.hostname:
                out.append((c["name"], us["label"], u.hostname, int(us.get("port") or u.port or 4444),
                            None if is_ip(u.hostname) else u.hostname, ()))
            elif us["kind"] == "waf" and us.get("enabled") and us.get("domains"):
                hosted = (us.get("hosted") or "").lstrip("#").split(":")[0]
                domain = next((x for x in us["domains"] if not x.startswith("*")), us["domains"][0].lstrip("*."))
                host = hosted if is_ip(hosted) else ips.get(hosted) or domain
                out.append((c["name"], us["label"], host, int(us.get("port") or 443), domain, tuple(us["domains"])))
    return out


async def _sophos_cert_checks(real: NetworkDevice, api: dict, old: dict | None, now: float) -> dict | None:
    targets = _cert_targets(real, api)
    sig = [list(t[:5]) for t in targets]
    if old and old.get("sig") == sig and now - old.get("ts", 0) < CERT_CHECK_INTERVAL:
        return old
    sem = asyncio.Semaphore(4)

    async def one(t):
        name, label, host, port, sni, domains = t
        res = {"certificate": name, "usage": label, "host": host, "port": port, "sni": sni, "domains": list(domains)}
        async with sem:
            try:
                h, p = (("127.0.0.1", await probe.tcp_forward(real.probe_host_id, host, port)) if real.probe_host_id
                        else (host, port))
                tls = await sophos.tls_cert(h, p, sni)
                names = tls["sans"] or [tls["subject"]]
                res.update(tls, error=None, domain_ok=all(sophos._san_match(x, names) for x in domains) if domains else None)
            except Exception as e:  # noqa: BLE001
                res.update(error=str(e) or e.__class__.__name__)
        return res
    return {"ts": now, "sig": sig, "results": list(await asyncio.gather(*(one(t) for t in targets)))}


async def _collect_sophos(d: NetworkDevice, prev: dict, base: dict, real: NetworkDevice | None = None) -> dict:
    """Vendor data on top of SNMP/ping. Errors here never make the device 'offline'."""
    real = real or d
    old = prev.get("sophos") or {}
    out = {"api": old.get("api"), "api_error": old.get("api_error"), "snmp": None, "snmp_error": None,
           "updates": old.get("updates"), "certs": old.get("certs")}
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
    if out["api"] and out["api"].get("certificates") is not None:
        try:
            out["certs"] = await asyncio.wait_for(_sophos_cert_checks(real, out["api"], old.get("certs"), base["ts"]), 120)
        except Exception as e:  # noqa: BLE001
            log.info("Sophos-Zertifikatsprüfung fehlgeschlagen: %s", e)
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


UNIFI_KIND = (("accessPoint", "ap"), ("gateway", "router"), ("switching", "switch"))
UNIFI_POE = {"UP": "liefert", "DOWN": "aus", "DISABLED": "aus", "FAULT": "Fehler"}
UNIFI_STALE = 600  # controller data older than this is not trusted for status


def unifi_kind(features: list | None) -> str:
    f = set(features or [])
    return next((k for feat, k in UNIFI_KIND if feat in f), "other")


def unifi_devices(ctrl: NetworkDevice) -> list[dict]:
    return ((((ctrl.snapshot or {}).get("unifi") or {}).get("api") or {}).get("devices")) or []


def _unifi_ports(dev: dict) -> list[dict]:
    out = []
    for p in dev.get("ports") or []:
        idx = p.get("idx")
        if idx is None:
            continue
        up = (p.get("state") or "").upper() == "UP"
        out.append({"index": int(idx), "name": f"Port {idx}", "descr": p.get("connector") or "", "alias": "", "type": 6,
                    "mtu": None, "mac": "", "speed": p.get("speed") if up else None, "admin": "up", "oper": "up" if up else "down",
                    "duplex": None, "last_change": None, "in_errors": 0, "out_errors": 0, "in_discards": 0,
                    "in_rate": None, "out_rate": None, "err_delta": None, "physical": True, "lag": False, "unit": None,
                    "pvid": None, "untagged": [], "tagged": [], "lldp": None, "macs": 0, "mac_list": [],
                    "poe": UNIFI_POE.get((p.get("poe") or "").upper()) if p.get("poe") else None,
                    "max_speed": p.get("max_speed")})
    return out


async def _collect_unifi(d: NetworkDevice) -> dict:
    """Device managed by a UniFi controller: status and ports come from the controller's last API data (no own traffic)."""
    with session() as db:
        ctrl = db.get(NetworkDevice, d.unifi_ctrl_id) if d.unifi_ctrl_id else None
    if not ctrl or ctrl.integration != "unifi":
        raise OSError("UniFi-Controller nicht gefunden")
    api = (((ctrl.snapshot or {}).get("unifi") or {}).get("api")) or {}
    if not api:
        raise OSError(f"Noch keine Daten vom UniFi-Controller {ctrl.name}")
    age = datetime.now(timezone.utc).timestamp() - (api.get("ts") or 0)
    if age > UNIFI_STALE:
        raise OSError(f"Daten des UniFi-Controllers {ctrl.name} sind veraltet ({int(age // 60)} min) – Controller prüfen")
    mac = (d.unifi_mac or "").lower()
    dev = next((x for x in api.get("devices") or [] if (x.get("mac") or "").lower() == mac), None)
    if not dev:
        raise OSError(f"Gerät {d.unifi_mac} ist im UniFi-Controller {ctrl.name} nicht (mehr) vorhanden")
    if not dev.get("online"):
        raise OSError(f"Laut UniFi-Controller {ctrl.name}: {dev.get('state') or 'offline'}")
    names = {x.get("id"): x.get("name") for x in api.get("devices") or []}
    return {"ts": datetime.now(timezone.utc).timestamp(),
            "unifi_dev": {**dev, "uplink_name": names.get(dev.get("uplink_device")), "controller": {"id": ctrl.id, "name": ctrl.name},
                          "site": (api.get("site") or {}).get("name"), "data_age": int(age)},
            "ports": _unifi_ports(dev),
            "system": {"name": dev.get("name"), "descr": f"UniFi {dev.get('model') or ''} · Firmware {dev.get('firmware') or '?'}",
                       "uptime": dev.get("uptime"), "location": "", "contact": "", "object_id": ""}}


async def _collect(d: NetworkDevice, prev: dict) -> dict:
    return await (_collect_cluster if _is_cluster(d) else _collect_one)(d, prev)


async def _collect_cluster(d: NetworkDevice, prev: dict) -> dict:
    """Every node knows the whole cluster: ask the first one and move on to the next only when it fails."""
    views = cluster_views(d)
    known = (((prev.get("proxmox") or {}).get("api") or {}).get("cluster") or {}).get("name")
    limit = min(120, 165 / len(views))  # the whole poll has 180 s
    failed, partial = [], None
    for v in views:
        url = v.integration_config["url"]
        try:
            snap = await asyncio.wait_for(_collect_one(v, prev), limit)
            px = snap["proxmox"]
            if px.get("api_error"):
                partial = partial or snap
                raise proxmox.ProxmoxError(px["api_error"])
            name = (px["api"].get("cluster") or {}).get("name")
            if v is not d and known and name != known:
                raise proxmox.ProxmoxError(f"gehört nicht zum Cluster {known}")
        except Exception as e:  # noqa: BLE001
            failed.append({"url": url, "error": str(e) or e.__class__.__name__})
            continue
        px["via"], px["failed_nodes"] = url, failed
        return snap
    error = "Kein Cluster-Node liefert Daten – " + " · ".join(f"{f['url']}: {f['error']}" for f in failed)
    if not partial:
        raise OSError(error)
    partial["proxmox"] = {"api": (prev.get("proxmox") or {}).get("api"), "api_error": error, "failed_nodes": failed}
    return partial


async def _collect_one(d: NetworkDevice, prev: dict) -> dict:
    if (d.method or "snmp") == "unifi":
        return await _collect_unifi(d)
    real = d
    if d.probe_host_id:
        d = await _probe_view(d)
    if (d.method or "snmp") == "ping" or real.snmp_blocked:
        result = await (probe.ping(real.probe_host_id, real.address, count=4, timeout=1.5) if real.probe_host_id
                        else ping.ping(d.address, count=4, timeout=1.5))
        if not result["received"]:
            raise OSError(f"Keine Antwort auf Ping ({result['address']})")
        snap = {"ts": datetime.now(timezone.utc).timestamp(), "ping": result}
    else:
        profile, auto = snmp_profile(real, prev)
        via_probe = bool(real.probe_host_id)
        if real.integration == "ups":  # read-only GETs on the UPS MIBs – no interface/bridge walks
            sess = make_session(d, profile="gentle", via_probe=via_probe)
            try:
                u = await ups.collect(sess)
            except Exception as e:  # noqa: BLE001
                err = e if isinstance(e, snmp.SnmpError) else snmp.SnmpError(str(e) or e.__class__.__name__)
                err.diag = {"failed": True, "stage": "system", "error": str(err), "tables": {}, "profile": "gentle",
                            "timeout": sess.timeout, "retries": sess.retries, "parallel": 1, "reps": 0, "duration_ms": 0,
                            "source": probe.probe_name(real.probe_host_id) if via_probe else "IT-Manager-Server"}
                raise err from (None if err is e else e)
            finally:
                sess.close()
            return {"ts": u["ts"], "ups": u, "system": {"name": u["sys_name"], "descr": u["sys_descr"], "uptime": u["uptime"],
                                                        "location": u["location"], "contact": u["contact"], "object_id": u["object_id"]},
                    "vendor": snmp.vendor(u["object_id"])}
        if auto and not (real.integration_config or {}).get("vendor") and not (prev.get("system") or {}).get("object_id") \
                and not (prev.get("snmp_diag") or {}).get("profile"):
            # first contact: one tiny request for the vendor before any table is read
            s0 = make_session(d, profile="minimal", via_probe=via_probe)
            try:
                oid = (await s0.get({"o": snmp.SYS["object_id"]}))["o"]
                profile = (snmp.vendor(str(oid or "")) or {}).get("profile", profile)
            finally:
                s0.close()
        try:
            snap = await _snmp_collect(d, prev, profile, via_probe)
            if auto and profile == "fast" and _struggled(snap):
                raise snmp.SnmpError("Interface-Tabellen unvollständig")
        except Exception as e:  # noqa: BLE001
            if getattr(e, "diag", None):
                e.diag["profile"] = profile
                e.diag["source"] = probe.probe_name(real.probe_host_id) if via_probe else "IT-Manager-Server"
            if not auto or profile in ("gentle", "minimal"):
                raise
            log.info("%s: schnelle SNMP-Abfrage gescheitert (%s) – wechsle auf schonende Abfrage", real.name, e)
            snap = await _snmp_collect(d, prev, "gentle", via_probe)
            snap["snmp_diag"]["switched"] = f"automatisch gewechselt: {e}"
        snap["snmp_diag"]["auto"] = auto
        chosen = (real.integration_config or {}).get("vendor")
        if chosen in snmp.VENDORS:
            snap["vendor"] = {**snmp.VENDORS[chosen], "enterprise": chosen, "manual": True}
    if d.integration == "sophos":
        snap["sophos"] = await _collect_sophos(d, prev, snap, real)
    elif d.integration in ("proxmox", "unifi"):
        snap[d.integration] = await _collect_vendor(d, prev, real)
    elif d.integration == "fritzbox":
        old = prev.get("fritzbox") or {}
        try:
            snap["fritzbox"] = {"api": await asyncio.wait_for(fritz_collect(d), 90), "api_error": None}
        except Exception as e:  # noqa: BLE001
            snap["fritzbox"] = {"api": old.get("api"), "api_error": str(e) or e.__class__.__name__}
    return snap


def _store_metrics(d: NetworkDevice, snap: dict, now: datetime, db):
    if "ups" in snap:
        u = snap["ups"]
        db.add(NetMetric(device_id=d.id, ts=now, ups_charge=u.get("charge"), ups_load=u.get("load"),
                         ups_runtime=u.get("runtime_min"), ups_input_v=u.get("input_v")))
        return
    if "unifi_dev" in snap:
        u = snap["unifi_dev"]
        db.add(NetMetric(device_id=d.id, ts=now, cpu=u.get("cpu"), mem=u.get("mem"),
                         in_rate=(u["rx_bps"] / 8) if u.get("rx_bps") is not None else None,
                         out_rate=(u["tx_bps"] / 8) if u.get("tx_bps") is not None else None,
                         ports_up=sum(1 for p in snap.get("ports") or [] if p["oper"] == "up") or None))
        return
    fw = ((snap.get("sophos") or {}).get("snmp")) or {}
    if d.integration == "proxmox" and (snap.get("proxmox") or {}).get("api"):
        d_tmp = NetworkDevice(snapshot=snap, watched_names=[])
        ps = proxmox_summary(d_tmp)
        fw = {"cpu_percent": ps["cpu"], "mem_percent": ps["mem"]}
    if "ping" in snap:
        p = snap["ping"]
        w = (((snap.get("fritzbox") or {}).get("api") or {}).get("wan") or {}) if not (snap.get("fritzbox") or {}).get("api_error") else {}
        db.add(NetMetric(device_id=d.id, ts=now, rtt=p.get("rtt_avg"), loss=p.get("loss"),
                         cpu=fw.get("cpu_percent"), mem=fw.get("mem_percent"),
                         in_rate=w.get("rate_down"), out_rate=w.get("rate_up")))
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
            snap = await asyncio.wait_for(_collect(d, prev), 180)
            error, fail_diag = None, None
        except Exception as e:  # noqa: BLE001
            snap, error = None, str(e) or e.__class__.__name__
            fail_diag = getattr(e, "diag", None)
        with session() as db:
            d = db.get(NetworkDevice, device_id)
            if not d:
                return
            d.last_poll = now
            if not snap and fail_diag:  # keep the last good data, but show why this poll failed
                d.snapshot = {**(d.snapshot or {}), "snmp_diag": fail_diag}
            stopped = _breaker(d, now, bool(snap and ("ports" in snap or "ups" in snap)), fail_diag, error, db)
            if stopped:
                d.snmp_blocked = stopped
                log.warning("%s: SNMP-Notbremse – %s", d.name, stopped)
            if snap:
                if d.snmp_blocked and (d.method or "snmp") == "snmp":
                    snap = {**(d.snapshot or {}), **snap}  # ping only while stopped: keep the last SNMP data visible
                d.snapshot, d.status, d.last_seen, d.last_error = snap, "online", now, None
                _store_metrics(d, snap, now, db)
                if _is_cluster(d):  # stars set at the other entries of the cluster count here too
                    db.flush()
                    group = cluster_group(d, db)
                    if group[0].id == d.id:
                        d.watched_names = sorted({n for x in group for n in x.watched_names or []})
            else:
                d.status, d.last_error = "offline", error
                if (d.method or "snmp") == "ping":
                    db.add(NetMetric(device_id=d.id, ts=now, loss=100.0))
                    d.snapshot = {**(d.snapshot or {}), "ping": {**((d.snapshot or {}).get("ping") or {}),
                                                                  "loss": 100.0, "received": 0, "rtt_avg": None}}
            db.commit()
            summary, name = device_summary(d), d.name
        if stopped:
            from ..security import audit
            audit("system", "snmp_blocked", name, stopped)
        hub.publish("netdev", summary)
        from .alerts import evaluate_device
        await evaluate_device(device_id)
    finally:
        _polling.discard(device_id)


def _interval(d: NetworkDevice) -> int:
    base = max(15, d.interval or 60)
    if (d.method or "snmp") == "snmp" and not d.snmp_blocked:
        prof = (d.integration_config or {}).get("snmp_profile") or ((d.snapshot or {}).get("snmp_diag") or {}).get("profile")
        base = max(base, snmp.PROFILES.get(prof or "", {}).get("min_interval", 0))
    return base


SILENT_LIMIT = 2  # consecutive polls without any SNMP answer after recent success -> emergency stop
RECENT = timedelta(minutes=30)
# full systems with their own OS (firewall, controller, hypervisor, router) reboot for updates but do not crash from
# SNMP reads – the breaker is meant for fragile embedded switches
NO_BREAKER = {"sophos", "unifi", "proxmox", "fritzbox"}


def _site_outage(d: NetworkDevice, now: datetime, db) -> bool:
    """Other devices behind the same probe (or polled directly) failed at the same time → network/site problem."""
    since = now - timedelta(minutes=3)
    q = select(NetworkDevice).where(NetworkDevice.id != d.id, NetworkDevice.paused.isnot(True),
                                    NetworkDevice.probe_host_id == d.probe_host_id if d.probe_host_id
                                    else NetworkDevice.probe_host_id.is_(None))
    down = 0
    for o in db.scalars(q):
        lp = o.last_poll.replace(tzinfo=timezone.utc) if o.last_poll and o.last_poll.tzinfo is None else o.last_poll
        if lp and lp >= since and o.status == "offline":
            down += 1
    return down >= 2


def _breaker(d: NetworkDevice, now: datetime, ok: bool, fail_diag: dict | None, error: str | None = None,
             db=None) -> str | None:
    """Stop SNMP for a device that went completely silent right after answering – it may have crashed under the
    queries (seen with D-Link smart switches). Returns the reason when the stop is triggered.
    Not counted: probe/agent unavailable, several devices of the same site down at once, full systems (NO_BREAKER)."""
    if (d.method or "snmp") != "snmp" or d.snmp_blocked:
        return None
    if not ok and (d.integration in NO_BREAKER or d.probe_host_id and not agentlink.is_connected(d.probe_host_id)
                   or error and re.search(r"Sonde|Agent", error)
                   or db is not None and _site_outage(d, now, db)):
        return None
    snap = dict(d.snapshot or {})
    if ok:
        d.snmp_ok_at = now
        if snap.get("snmp_silent"):
            snap["snmp_silent"] = 0
            d.snapshot = snap
        return None
    if not fail_diag or fail_diag.get("stage") != "system":
        return None
    silent = int(snap.get("snmp_silent") or 0) + 1
    snap["snmp_silent"] = silent
    d.snapshot = snap
    last_ok = d.snmp_ok_at
    if last_ok and last_ok.tzinfo is None:
        last_ok = last_ok.replace(tzinfo=timezone.utc)
    if silent >= SILENT_LIMIT and last_ok and now - last_ok <= RECENT:
        return (f"{now.astimezone():%d.%m.%Y %H:%M}: Gerät antwortete bis {last_ok.astimezone():%H:%M} per SNMP und ist seitdem "
                f"komplett stumm ({silent} Abfragen) – möglicherweise durch die Abfrage abgestürzt. SNMP gestoppt, nur noch Ping.")
    return None


async def poll_due():
    now = datetime.now(timezone.utc)
    with session() as db:
        due = [d.id for d in db.scalars(select(NetworkDevice))
               if not d.paused and (not d.last_poll or now - d.last_poll >= timedelta(seconds=_interval(d) - 5))]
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
