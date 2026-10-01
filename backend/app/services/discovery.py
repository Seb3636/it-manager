"""Network discovery: scan IP ranges, fingerprint what answers and suggest how to import it."""
import asyncio
import ipaddress
import logging
import re
import socket
import time
import uuid

import httpx
from sqlalchemy import select

from ..crypto import decrypt_json
from ..db import session
from ..models import Host, NetworkDevice, SnmpCredential
from . import snmp
from .ping import ping

log = logging.getLogger("itm.discovery")

MAX_ADDRESSES = 4096
PORTS = {22: "SSH", 23: "Telnet", 25: "SMTP", 53: "DNS", 80: "HTTP", 443: "HTTPS", 445: "SMB", 554: "RTSP", 631: "IPP",
         902: "VMware", 1883: "MQTT", 2375: "Docker-API", 3306: "MySQL", 3389: "RDP", 4444: "Sophos-Admin",
         5000: "Synology/HTTP", 5001: "Synology/HTTPS", 5432: "PostgreSQL", 5985: "WinRM", 8006: "Proxmox",
         8080: "HTTP-alt", 8123: "Home Assistant", 8443: "HTTPS-alt/UniFi", 9100: "Drucker (RAW)", 9443: "HTTPS-alt"}
WEB_PORTS = (443, 80, 8006, 4444, 8443, 5001, 5000, 8080, 9443, 8123)

_scans: dict[str, dict] = {}


def parse_targets(text: str) -> list[str]:
    """CIDR (192.168.1.0/24), ranges (192.168.1.10-50 or 192.168.1.10-192.168.1.50) and single IPs."""
    out: list[str] = []
    for part in re.split(r"[\s,;]+", text.strip()):
        if not part:
            continue
        try:
            if "/" in part:
                net = ipaddress.ip_network(part, strict=False)
                if net.version != 4:
                    raise ValueError("nur IPv4")
                hosts = list(net.hosts()) if net.num_addresses > 2 else list(net)
                out += [str(h) for h in hosts[:MAX_ADDRESSES + 1]]
            elif "-" in part:
                a, b = part.split("-", 1)
                start = ipaddress.IPv4Address(a)
                end = ipaddress.IPv4Address(b) if "." in b else ipaddress.IPv4Address(a.rsplit(".", 1)[0] + "." + b)
                if int(end) < int(start):
                    raise ValueError("Ende vor Anfang")
                out += [str(ipaddress.IPv4Address(i)) for i in range(int(start), min(int(end), int(start) + MAX_ADDRESSES) + 1)]
            else:
                out.append(str(ipaddress.IPv4Address(part)))
        except ValueError as e:
            raise ValueError(f"„{part}“: {e}") from e
        if len(out) > MAX_ADDRESSES:
            raise ValueError(f"Zu viele Adressen (max. {MAX_ADDRESSES}, z.B. ein /20)")
    seen = set()
    return [a for a in out if not (a in seen or seen.add(a))]


async def _port(ip: str, port: int, timeout: float) -> bool:
    try:
        _, w = await asyncio.wait_for(asyncio.open_connection(ip, port), timeout)
        w.close()
        return True
    except (OSError, asyncio.TimeoutError):
        return False


async def _ssh_banner(ip: str) -> str | None:
    try:
        r, w = await asyncio.wait_for(asyncio.open_connection(ip, 22), 2)
        try:
            line = await asyncio.wait_for(r.readline(), 3)
        finally:
            w.close()
        return line.decode(errors="replace").strip()[:120] or None
    except (OSError, asyncio.TimeoutError):
        return None


async def _web(ip: str, ports: list[int]) -> dict | None:
    async with httpx.AsyncClient(verify=False, timeout=4, follow_redirects=True) as c:
        for p in [x for x in WEB_PORTS if x in ports]:
            scheme = "http" if p in (80, 8080, 5000, 8123) else "https"
            try:
                r = await c.get(f"{scheme}://{ip}:{p}/", headers={"User-Agent": "IT-Manager-Discovery"})
            except (httpx.HTTPError, OSError):
                continue
            m = re.search(r"<title[^>]*>(.*?)</title>", r.text[:20000], re.S | re.I)
            title = re.sub(r"\s+", " ", m.group(1)).strip()[:120] if m else ""
            return {"port": p, "status": r.status_code, "title": title, "server": r.headers.get("server", "")[:80]}
    return None


async def _snmp(ip: str, profiles: list[dict]) -> dict | None:
    for prof in profiles:
        sess = snmp.Session(ip, 161, prof["version"], prof.get("community"), prof.get("v3"), timeout=1.5, retries=0)
        try:
            r = await asyncio.wait_for(sess.get({"descr": snmp.SYS["descr"], "name": snmp.SYS["name"],
                                                 "object_id": snmp.SYS["object_id"]}), 6)
            if r.get("descr") or r.get("name"):
                return {"descr": snmp._str(r.get("descr"))[:300], "name": snmp._str(r.get("name"))[:120],
                        "credential_id": prof.get("id"), "credential": prof["label"]}
        except Exception:  # noqa: BLE001 – no answer / wrong credentials
            pass
        finally:
            sess.close()
    return None


def _rdns(ip: str) -> str | None:
    try:
        return socket.gethostbyaddr(ip)[0]
    except OSError:
        return None


RULES = [  # (regex on snmp descr / web title / ssh banner, kind)
    (r"sophos|sfos|xgs", "firewall"), (r"fortigate|pfsense|opnsense|palo alto|watchguard", "firewall"),
    (r"routeros|mikrotik|edgeos|edgerouter|vyos|draytek|fritz!?box|lancom", "router"),
    (r"unifi|uap|u6-|u7-|nanohd|access point|wireless", "ap"),
    (r"switch|procurve|aruba|catalyst|ex[0-9]{4}|netgear|tp-link|jetstream|zyxel|hpe? officeconnect|edgeswitch|usw", "switch"),
    (r"laserjet|officejet|brother|canon|kyocera|epson|lexmark|ricoh|xerox|printer|drucker", "printer"),
    (r"apc|smart-ups|eaton|ups|usv|cyberpower", "ups"),
    (r"proxmox|esxi|vmware|hyper-v", "hypervisor"),
    (r"synology|diskstation|qnap|truenas|nas", "server"),
    (r"hikvision|dahua|axis|reolink|camera|kamera|ipcam", "camera"),
    (r"home assistant|shelly|tasmota|esphome|homematic|iobroker", "iot"),
]


def _classify(r: dict) -> dict:
    ports = set(r["ports"])
    text = " ".join(filter(None, [(r.get("snmp") or {}).get("descr"), (r.get("web") or {}).get("title"),
                                  (r.get("web") or {}).get("server"), r.get("ssh")])).lower()
    kind = next((k for pat, k in RULES if re.search(pat, text)), None)
    hints = []
    if 8006 in ports or "proxmox" in text:
        kind, hints = "hypervisor", hints + ["Proxmox VE – API-Integration im Gerät einrichtbar"]
    if 4444 in ports and "sophos" in text:
        kind, hints = "firewall", hints + ["Sophos Firewall – API-Integration im Gerät einrichtbar"]
    if 8443 in ports and "unifi" in text:
        kind, hints = "controller", hints + ["UniFi Controller – API-Integration im Gerät einrichtbar"]
    if not kind:
        kind = "printer" if ports & {9100, 631} else "camera" if 554 in ports else "iot" if 8123 in ports \
            else "server" if ports & {3389, 445, 5985} else "other"
    ssh = (r.get("ssh") or "").lower()
    linux = ssh.startswith("ssh-") and "dropbear" not in ssh and kind not in ("switch", "router", "ap", "printer", "ups", "camera")
    windows = "windows" in ssh or (not ssh and ports & {3389, 445, 5985} and kind in ("server", "other"))
    if linux:
        as_ = "host"
        if "windows" in ssh:
            kind = "server"
            hints.append("Windows mit OpenSSH – wird als Windows-Host angelegt")
    elif windows:
        as_ = "ping"
        hints.append("Windows ohne OpenSSH: für Monitoring & Verwaltung den OpenSSH-Server aktivieren, dann als Host anlegen")
    elif r.get("snmp") and kind in ("switch", "router", "firewall", "ap", "ups", "printer", "controller", "hypervisor", "server"):
        as_ = "snmp"
    else:
        as_ = "ping"
    os_hint = None
    m = re.search(r"(ubuntu|debian|raspbian|centos|rocky|alma|fedora|alpine|freebsd|windows)", ssh + " " + text)
    if m:
        os_hint = m.group(1).capitalize()
    if windows and not os_hint:
        os_hint = "Windows"
    return {"as": as_, "kind": kind, "hints": hints, "os": os_hint, "platform": "windows" if "windows" in ssh else "linux" if linux else None}


def _profiles(ids: list[int], try_public: bool) -> list[dict]:
    out = []
    with session() as db:
        for c in db.scalars(select(SnmpCredential).where(SnmpCredential.id.in_(ids or []))).all():
            sec = decrypt_json(c.secrets)
            out.append({"id": c.id, "label": c.name, "version": c.version, "community": sec.get("community"),
                        "v3": {"username": c.v3_user, "auth_protocol": c.v3_auth, "priv_protocol": c.v3_priv,
                               "auth_password": sec.get("auth_password"), "priv_password": sec.get("priv_password")}})
    if try_public:
        out.append({"id": None, "label": "public (v2c)", "version": "2c", "community": "public"})
    return out


def _existing() -> dict[str, dict]:
    """address -> what already uses it (hosts and network devices; names are resolved)."""
    out: dict[str, dict] = {}
    with session() as db:
        items = [("host", h.id, h.name, h.address) for h in db.scalars(select(Host)).all()]
        items += [("device", d.id, d.name, d.address) for d in db.scalars(select(NetworkDevice)).all()]
    for typ, i, name, addr in items:
        ips = {addr}
        try:
            ips |= {x[4][0] for x in socket.getaddrinfo(addr, None, socket.AF_INET)}
        except OSError:
            pass
        for ip in ips:
            out.setdefault(ip, {"type": typ, "id": i, "name": name})
    return out


async def _ping(ip: str) -> dict:
    try:
        return await ping(ip, count=2, timeout=1.0, interval=0.2)
    except OSError:
        return {"loss": 100}


async def _scan_ip(ip: str, profiles: list[dict], port_timeout: float) -> dict | None:
    pr, *opened = await asyncio.gather(_ping(ip), *(_port(ip, p, port_timeout) for p in PORTS))
    ports = [p for p, ok in zip(PORTS, opened) if ok]
    alive = (pr.get("loss", 100) < 100) or bool(ports)
    snmp_info = await _snmp(ip, profiles) if profiles else None
    if not alive and not snmp_info:
        return None
    ssh, web, name = await asyncio.gather(
        _ssh_banner(ip) if 22 in ports else asyncio.sleep(0, None),
        _web(ip, ports),
        asyncio.to_thread(_rdns, ip))
    r = {"ip": ip, "rtt": pr.get("rtt_avg"), "ping": pr.get("loss", 100) < 100, "ports": ports,
         "port_names": [PORTS[p] for p in ports], "rdns": name, "ssh": ssh, "web": web, "snmp": snmp_info}
    r["suggest"] = _classify(r)
    r["name"] = (snmp_info or {}).get("name") or (name.split(".")[0] if name else None) or ip
    return r


async def _run(scan: dict, ips: list[str], profiles: list[dict]):
    sem = asyncio.Semaphore(48)
    existing = await asyncio.to_thread(_existing)

    async def one(ip):
        if scan["cancel"]:
            return
        async with sem:
            if scan["cancel"]:
                return
            try:
                r = await _scan_ip(ip, profiles, 1.2)
            except Exception as e:  # noqa: BLE001
                log.debug("scan %s: %s", ip, e)
                r = None
            scan["done"] += 1
            if r:
                r["existing"] = existing.get(ip)
                scan["results"].append(r)

    try:
        await asyncio.gather(*(one(ip) for ip in ips))
        scan["status"] = "cancelled" if scan["cancel"] else "done"
    except Exception as e:  # noqa: BLE001
        log.exception("Scan fehlgeschlagen")
        scan["status"], scan["error"] = "error", str(e)
    scan["finished"] = time.time()
    scan["results"].sort(key=lambda x: tuple(int(p) for p in x["ip"].split(".")))


def start(targets: str, snmp_ids: list[int], try_public: bool, user: str) -> dict:
    ips = parse_targets(targets)
    if not ips:
        raise ValueError("Keine Adressen angegeben")
    # forget old scans
    for k in [k for k, v in _scans.items() if v.get("finished") and time.time() - v["finished"] > 6 * 3600]:
        del _scans[k]
    sid = uuid.uuid4().hex[:12]
    scan = {"id": sid, "targets": targets, "total": len(ips), "done": 0, "status": "running", "results": [],
            "cancel": False, "started": time.time(), "finished": None, "user": user}
    _scans[sid] = scan
    asyncio.create_task(_run(scan, ips, _profiles(snmp_ids, try_public)))
    return scan


def get(sid: str) -> dict | None:
    return _scans.get(sid)


def latest() -> dict | None:
    return max(_scans.values(), key=lambda s: s["started"], default=None)
