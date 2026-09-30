"""Sophos Firewall (SFOS/XGS) monitoring: XML API (links, services, VPN, configuration) + SFOS-FIREWALL-MIB via SNMP."""
import asyncio
import logging
import re
import time
import xml.etree.ElementTree as ET
from xml.sax.saxutils import escape

import httpx

from . import snmp

log = logging.getLogger("itm.sophos")


class SophosError(Exception):
    pass


# ------------------------------------------------------------------ XML API
def _clean(xml: str) -> str:
    xml = xml[xml.find("<"):]
    xml = re.sub(r"[\x00-\x08\x0b\x0c\x0e-\x1f]", "", xml)  # SFOS sometimes returns control characters
    return re.sub(r"&(?!(amp|lt|gt|quot|apos|#\d+|#x[0-9a-fA-F]+);)", "&amp;", xml)


class Api:
    def __init__(self, url: str, username: str, password: str, verify_tls: bool = False):
        self.url = url.rstrip("/") + "/webconsole/APIController"
        self.login = f"<Login><Username>{escape(username)}</Username><Password>{escape(password)}</Password></Login>"
        self.verify = verify_tls

    async def get(self, client: httpx.AsyncClient, entity: str) -> list[ET.Element]:
        req = f'<Request APIVersion="1905.1">{self.login}<Get><{entity}></{entity}></Get></Request>'
        r = await client.post(self.url, files={"reqxml": (None, req)})
        r.raise_for_status()
        text = r.text
        if re.search(r"<status>\s*Authentication Failure", text, re.I):
            raise SophosError("Anmeldung an der Sophos-API fehlgeschlagen (Benutzer/Passwort)")
        if "not allowed from the requester IP" in text or "API operations are not allowed" in text:
            raise SophosError("API-Zugriff von dieser IP nicht erlaubt (Backup & firmware → API)")
        root = ET.fromstring(_clean(text))
        items = root.findall(entity)
        # "No. of records Zero." comes back as an element that only contains <Status>
        return [e for e in items if not (len(e) == 1 and e[0].tag == "Status")]

    async def version(self, client) -> str | None:
        req = f'<Request APIVersion="1905.1">{self.login}<Get><Zone></Zone></Get></Request>'
        r = await client.post(self.url, files={"reqxml": (None, req)})
        m = re.search(r'<Response APIVersion="([^"]+)"', r.text)
        return m.group(1) if m else None


def _t(e: ET.Element, path: str) -> str:
    v = (e.findtext(path) or "").strip()
    return "" if v == "None" else v  # SFOS returns the literal text "None" for unset values


def _link(status: str) -> dict:
    """'Connected, 1000 Mbps - Full Duplex, FEC off' → structured link info."""
    s = status or ""
    m = re.search(r"(\d+)\s*([MG])bps", s)
    speed = int(m.group(1)) * (1000 if m.group(2) == "G" else 1) if m else None
    return {"connected": s.lower().startswith("connected"), "speed": speed,
            "duplex": "full" if "full" in s.lower() else "half" if "half" in s.lower() else None, "raw": s}


async def collect_api(api: Api) -> dict:
    async with httpx.AsyncClient(verify=api.verify, timeout=30) as c:
        entities = ["Interface", "VLAN", "LAG", "Alias", "Zone", "SystemServices", "VPNIPSecConnection",
                    "SSLTunnelAccessSettings", "FirewallRule", "NATRule", "IPHost", "DHCPServer", "GatewayConfiguration",
                    "SDWANProfile", "ATP", "AdminSettings", "WirelessAccessPoint", "REDDevice", "User",
                    "SNMPAgentConfiguration", "HAConfigure", "WebFilterPolicy", "IPSPolicy", "PatternDownload", "Hotfix"]
        # SFOS does not cope well with many parallel API logins -> small concurrency, one retry
        sem = asyncio.Semaphore(2)

        async def fetch(e):
            async with sem:
                for attempt in range(2):
                    try:
                        return await api.get(c, e)
                    except SophosError:
                        raise
                    except Exception as ex:  # noqa: BLE001
                        if attempt:
                            return ex
                        await asyncio.sleep(1)
        results = await asyncio.gather(*(fetch(e) for e in entities), return_exceptions=True)
        data = dict(zip(entities, results))
        api_version = await api.version(c)
    errors: list[str] = []
    for k, v in data.items():
        if isinstance(v, SophosError):
            raise v
        if isinstance(v, Exception):
            log.warning("Sophos-API %s nicht lesbar: %s", k, v)
            errors.append(f"{k}: {v}")
            data[k] = []

    interfaces = []
    for kind, ents in (("Port", data["Interface"]), ("VLAN", data["VLAN"]), ("LAG", data["LAG"])):
        for e in ents:
            interfaces.append({
                "name": _t(e, "Name"), "hardware": _t(e, "Hardware"), "type": kind,
                "zone": _t(e, "NetworkZone") or _t(e, "Zone"), "ip": _t(e, "IPAddress"), "netmask": _t(e, "Netmask"),
                "vlan": _t(e, "VLANID") or None, "parent": _t(e, "Interface") or None,
                "mtu": _t(e, "MTU") or None, **_link(_t(e, "Status")),
            })
    services = []
    for svc in (data["SystemServices"][0] if data["SystemServices"] else []):
        services.append({"name": svc.tag, "status": _t(svc, "Status")})
    vpn = []
    for e in data["VPNIPSecConnection"]:
        conf = e.find("Configuration") if e.find("Configuration") is not None else e
        if not _t(conf, "Name"):
            continue
        vpn.append({"name": _t(conf, "Name"), "type": _t(conf, "ConnectionType"), "gateway": _t(conf, "RemoteHost") or _t(conf, "RemoteNetwork"),
                    "status": _t(conf, "Status"), "active": _t(conf, "Status").lower() in ("active", "enable", "connected")})
    gateways = []
    for gc in data["GatewayConfiguration"]:
        for g in gc.findall("Gateway"):
            gateways.append({"name": _t(g, "Name"), "ip": _t(g, "IPAddress"), "type": _t(g, "Type"), "weight": _t(g, "Weight")})
    rules = data["FirewallRule"]
    admin = data["AdminSettings"][0] if data["AdminSettings"] else None
    atp = data["ATP"][0] if data["ATP"] else None
    snmp_cfg = data["SNMPAgentConfiguration"][0] if data["SNMPAgentConfiguration"] else None
    pattern = data["PatternDownload"][0] if data["PatternDownload"] else None
    hotfix = data["Hotfix"][0] if data["Hotfix"] else None
    return {
        "ts": time.time(), "api_version": api_version, "errors": errors,
        "hostname": _t(admin, "HostnameSettings/HostName") if admin is not None else None,
        "webadmin_cert": _t(admin, "WebAdminSettings/Certificate") if admin is not None else None,
        "webadmin_port": _t(admin, "WebAdminSettings/HTTPSport") if admin is not None else None,
        "interfaces": interfaces, "services": services, "vpn": vpn, "gateways": gateways,
        "sdwan": [{"name": _t(e, "Name"), "strategy": _t(e, "RoutingStrategy"),
                   "gateways": [_t(g, "gatewayname") for g in e.findall("GatewayPreferences/Gateway")]} for e in data["SDWANProfile"]],
        "dhcp": [{"name": _t(e, "Name"), "interface": _t(e, "Interface"), "range": _t(e, "IPLease/IP"),
                  "enabled": _t(e, "Status") in ("1", "Enable")} for e in data["DHCPServer"]],
        "atp": {"enabled": _t(atp, "ThreatProtectionStatus") == "Enable", "policy": _t(atp, "Policy")} if atp is not None else None,
        "snmp_agent": _t(snmp_cfg, "Configuration") == "true" if snmp_cfg is not None else None,
        "auto_updates": {"pattern_auto": _t(pattern, "AutoUpdate") == "On" if pattern is not None else None,
                         "pattern_interval": _t(pattern, "Interval") if pattern is not None else None,
                         "hotfix_auto": _t(hotfix, "AllowAutoInstallOfHotFixes") == "Enable" if hotfix is not None else None},
        "counts": {
            "firewall_rules": len(rules), "firewall_rules_enabled": sum(1 for r in rules if _t(r, "Status") == "Enable"),
            "nat_rules": len(data["NATRule"]), "zones": len(data["Zone"]), "ip_hosts": len(data["IPHost"]),
            "users": len(data["User"]), "web_policies": len(data["WebFilterPolicy"]), "ips_policies": len(data["IPSPolicy"]),
            "access_points": len(data["WirelessAccessPoint"]), "red_devices": len(data["REDDevice"]),
            "aliases": len(data["Alias"]),
        },
    }


# ------------------------------------------------------------------ SNMP (SFOS-FIREWALL-MIB, 1.3.6.1.4.1.2604.5)
SFOS = "1.3.6.1.4.1.2604.5.1"
SFOS_SCALARS = {
    "device_name": f"{SFOS}.1.1.0", "device_type": f"{SFOS}.1.2.0", "firmware": f"{SFOS}.1.3.0",
    "appkey": f"{SFOS}.1.4.0", "webcat_version": f"{SFOS}.1.5.0", "ips_version": f"{SFOS}.1.6.0",
    "disk_capacity": f"{SFOS}.2.4.1.0", "disk_percent": f"{SFOS}.2.4.2.0",
    "mem_capacity": f"{SFOS}.2.5.1.0", "mem_percent": f"{SFOS}.2.5.2.0",
    "swap_capacity": f"{SFOS}.2.5.3.0", "swap_percent": f"{SFOS}.2.5.4.0",
    "live_users": f"{SFOS}.2.6.0",
    "ha_enabled": f"{SFOS}.4.1.0", "ha_state": f"{SFOS}.4.4.0", "ha_peer_state": f"{SFOS}.4.5.0", "ha_mode": f"{SFOS}.4.6.0",
}
SFOS_SERVICES = {1: "POP3", 2: "IMAP4", 3: "SMTP", 4: "FTP", 5: "HTTP", 6: "AntiVirus", 7: "AntiSpam", 8: "DNS",
                 9: "HA", 10: "IPS", 11: "Apache", 12: "NTP", 13: "Tomcat", 14: "SSL-VPN", 15: "IPsec-VPN",
                 16: "Datenbank", 17: "Netzwerk", 18: "Garner (Logging)", 19: "Dynamic Routing", 20: "SSHd",
                 21: "DGD (Gateway-Überwachung)"}
# SFOS-FIREWALL-MIB ServiceStatus is 0-based (verified against SFOS 22.0)
SERVICE_STATE = {0: "untouched", 1: "stopped", 2: "initializing", 3: "running", 4: "exiting", 5: "dead",
                 6: "frozen", 7: "unregistered"}
LICENSES = {1: "Base Firewall", 2: "Network Protection", 3: "Web Protection", 4: "Email Protection",
            5: "Webserver Protection", 6: "Zero-Day Protection (Sandstorm)", 7: "Enhanced Support",
            8: "Enhanced Plus Support", 9: "Central Orchestration"}
LICENSE_STATE = {0: "keine", 1: "Evaluierung", 2: "nicht abonniert", 3: "abonniert", 4: "abgelaufen", 5: "deaktiviert"}
HA_STATE = {0: "nicht verwendet", 1: "Auxiliary", 2: "Standalone", 3: "Primary", 4: "fehlerhaft", 5: "bereit"}
HR_CPU = "1.3.6.1.2.1.25.3.3.1.2"
IPSEC_TABLE = f"{SFOS}.6.1.1.1.1"  # sfosIPSecVpnTunnelEntry


def _date(v: str) -> str | None:
    """SFOS license dates come as e.g. 'Dec 31 2026' or 'Mar 15 2027' – normalise to ISO if possible."""
    from datetime import datetime
    v = (v or "").strip()
    for fmt in ("%b %d %Y", "%d %b %Y", "%Y-%m-%d", "%b %d, %Y"):
        try:
            return datetime.strptime(v, fmt).date().isoformat()
        except ValueError:
            continue
    return None


async def collect_snmp(sess: snmp.Session) -> dict:
    vals = await sess.get(SFOS_SCALARS)
    if all(v is None for v in vals.values()):
        raise snmp.SnmpError("Keine Sophos-MIB-Daten (SNMP-Zugriff/Ansicht prüfen)")
    out = {k: (snmp._str(v) if k in ("device_name", "device_type", "firmware", "appkey", "webcat_version", "ips_version")
               else snmp._int(v)) for k, v in vals.items()}
    out["ha_state_txt"] = HA_STATE.get(out.get("ha_state"))
    out["ha_peer_state_txt"] = HA_STATE.get(out.get("ha_peer_state"))
    svc = await sess.get({str(i): f"{SFOS}.3.{i}.0" for i in SFOS_SERVICES})
    out["services"] = [{"name": SFOS_SERVICES[int(k)], "state": SERVICE_STATE.get(snmp._int(v), str(v))}
                       for k, v in svc.items() if v is not None]
    lic = await sess.get({f"{i}.{f}": f"{SFOS}.5.{i}.{f}.0" for i in LICENSES for f in (1, 2)})
    out["licenses"] = []
    for i, name in LICENSES.items():
        st, exp = lic.get(f"{i}.1"), lic.get(f"{i}.2")
        if st is None and exp is None:
            continue
        exp_raw = snmp._str(exp) if exp is not None else ""
        expires = _date(exp_raw)
        unlimited = bool(expires and expires >= "2999-01-01")  # Home Edition / perpetual licences
        out["licenses"].append({"name": name, "status": LICENSE_STATE.get(snmp._int(st), snmp._str(st)),
                                "expires_raw": "" if exp_raw.lower() == "fail" else exp_raw,
                                "expires": None if unlimited else expires, "unlimited": unlimited})
    cpu = await sess.walk(HR_CPU)
    loads = [snmp._int(v) for v in cpu.values() if snmp._int(v) is not None]
    out["cpu_percent"] = round(sum(loads) / len(loads), 1) if loads else None
    out["cpu_cores"] = len(loads) or None
    tunnels = await sess.walk(IPSEC_TABLE)
    names = {k[1:]: snmp._str(v) for k, v in tunnels.items() if k[0] == 2}
    out["ipsec"] = [{"name": n, "status": {0: "inaktiv", 1: "aktiv", 2: "teilweise aktiv"}.get(snmp._int(tunnels.get((9, *idx))), "?"),
                     "active_tunnels": snmp._int(tunnels.get((8, *idx)))} for idx, n in names.items()]
    return out
