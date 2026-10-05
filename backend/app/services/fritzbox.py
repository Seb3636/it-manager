"""AVM FRITZ!Box via TR-064 (fritzconnection): internet connection, traffic, DSL line, WLAN, network devices,
port forwardings, smart home, event log, FRITZ!OS updates.

On the FRITZ!Box: Heimnetz → Netzwerk → Netzwerkeinstellungen → „Zugriff für Anwendungen zulassen“ and a user
with „FRITZ!Box Einstellungen“ permission (System → FRITZ!Box-Benutzer).
"""
import logging
import threading
import time

log = logging.getLogger("itm.fritzbox")
_conns: dict[tuple, object] = {}
_lock = threading.Lock()


class FritzError(Exception):
    pass


def _connection(address: str, user: str, password: str, tls: bool, port: int | None):
    from fritzconnection import FritzConnection
    key = (address, user, password, tls, port)
    with _lock:
        fc = _conns.get(key)
    if fc is None:
        fc = FritzConnection(address=address, user=user or None, password=password, use_tls=tls, port=port or None,
                             timeout=15)
        with _lock:
            _conns[key] = fc
    return fc


def _drop(address: str):
    with _lock:
        for k in [k for k in _conns if k[0] == address]:
            del _conns[k]


def _call(fc, service: str, action: str, **kw) -> dict:
    try:
        return fc.call_action(service, action, **kw)
    except Exception as e:  # noqa: BLE001
        log.debug("%s.%s: %s", service, action, e)
        return {}


def _safe(fn, default=None):
    try:
        return fn()
    except Exception:  # noqa: BLE001
        return default


def _wlans(fc) -> list[dict]:
    out = []
    for svc in sorted(s for s in fc.services if s.startswith("WLANConfiguration")):
        i = _call(fc, svc, "GetInfo")
        if not i:
            continue
        ch = i.get("NewChannel") or 0
        band = "6 GHz" if (i.get("NewX_AVM-DE_FrequencyBand") or "") == "6000" else "5 GHz" if ch > 14 else "2,4 GHz"
        out.append({"id": svc.replace("WLANConfiguration", ""), "ssid": i.get("NewSSID"), "enabled": bool(i.get("NewEnable")),
                    "status": i.get("NewStatus"), "channel": ch, "band": band, "standard": i.get("NewStandard"),
                    "bssid": i.get("NewBSSID"),
                    "clients": _call(fc, svc, "GetTotalAssociations").get("NewTotalAssociations")})
    # the last configured WLAN with its own SSID is usually the guest network on AVM boxes
    if len(out) >= 3:
        out[-1]["guest"] = True
    return out


def _hosts(fc) -> list[dict]:
    from fritzconnection.lib.fritzhosts import FritzHosts
    fh = FritzHosts(fc)
    hosts = []
    attrs = _safe(fh.get_hosts_attributes)
    if attrs:
        for h in attrs:
            hosts.append({"name": h.get("HostName"), "ip": h.get("IPAddress"), "mac": h.get("MACAddress"),
                          "active": bool(h.get("Active")), "iface": h.get("InterfaceType") or "",
                          "speed": h.get("X_AVM-DE_Speed") or None, "guest": bool(h.get("X_AVM-DE_Guest")),
                          "vpn": bool(h.get("X_AVM-DE_VPN")), "port": h.get("X_AVM-DE_Port") or None,
                          "wan_access": h.get("X_AVM-DE_WANAccess") or None, "disallow": bool(h.get("X_AVM-DE_Disallow"))})
    else:
        for h in _safe(fh.get_hosts_info, []) or []:
            hosts.append({"name": h.get("name"), "ip": h.get("ip"), "mac": h.get("mac"), "active": bool(h.get("status")),
                          "iface": h.get("interface_type") or ""})
    return sorted(hosts, key=lambda h: (not h["active"], (h["name"] or "").lower()))


def _port_forwards(fc, conn_service: str | None) -> list[dict]:
    svc = conn_service or ("WANPPPConnection1" if "WANPPPConnection1" in fc.services else "WANIPConn1")
    n = _call(fc, svc, "GetPortMappingNumberOfEntries").get("NewPortMappingNumberOfEntries") or 0
    out = []
    for i in range(min(int(n), 100)):
        e = _call(fc, svc, "GetGenericPortMappingEntry", NewPortMappingIndex=i)
        if e:
            out.append({"name": e.get("NewPortMappingDescription"), "protocol": e.get("NewProtocol"),
                        "external": e.get("NewExternalPort"), "internal_port": e.get("NewInternalPort"),
                        "target": e.get("NewInternalClient"), "enabled": bool(e.get("NewEnabled"))})
    return out


def _dsl(fc) -> dict | None:
    if "WANDSLInterfaceConfig1" not in fc.services:
        return None
    i = _call(fc, "WANDSLInterfaceConfig1", "GetInfo")
    if not i:
        return None
    return {"status": i.get("NewStatus"), "down": i.get("NewDownstreamCurrRate"), "up": i.get("NewUpstreamCurrRate"),
            "down_max": i.get("NewDownstreamMaxRate"), "up_max": i.get("NewUpstreamMaxRate"),
            "snr_down": (i.get("NewDownstreamNoiseMargin") or 0) / 10, "snr_up": (i.get("NewUpstreamNoiseMargin") or 0) / 10,
            "att_down": (i.get("NewDownstreamAttenuation") or 0) / 10, "att_up": (i.get("NewUpstreamAttenuation") or 0) / 10}


def _smarthome(fc) -> list[dict]:
    if "X_AVM-DE_Homeauto1" not in fc.services:
        return []
    out = []
    for i in range(50):
        d = _call(fc, "X_AVM-DE_Homeauto1", "GetGenericDeviceInfos", NewIndex=i)
        if not d:
            break
        temp = d.get("NewTemperatureCelsius") if d.get("NewTemperatureIsEnabled") == "ENABLED" else None
        out.append({"name": d.get("NewDeviceName"), "product": d.get("NewProductName"), "present": d.get("NewPresent") == "CONNECTED",
                    "switch": d.get("NewSwitchState") if d.get("NewSwitchIsEnabled") == "ENABLED" else None,
                    "power": (d.get("NewMultimeterPower") or 0) / 100 if d.get("NewMultimeterIsEnabled") == "ENABLED" else None,
                    "energy": d.get("NewMultimeterEnergy") if d.get("NewMultimeterIsEnabled") == "ENABLED" else None,
                    "temp": temp / 10 if temp is not None else None,
                    "target": (d.get("NewHkrSetTemperature") or 0) / 10 if d.get("NewHkrIsEnabled") == "ENABLED" else None})
    return out


def collect_sync(address: str, user: str, password: str, tls: bool = False, port: int | None = None) -> dict:
    from fritzconnection.core.exceptions import FritzAuthorizationError, FritzConnectionException
    from fritzconnection.lib.fritzstatus import FritzStatus
    try:
        fc = _connection(address, user, password, tls, port)
        info = fc.call_action("DeviceInfo1", "GetInfo")
    except FritzAuthorizationError as e:
        _drop(address)
        raise FritzError("Anmeldung abgelehnt – Benutzer/Passwort prüfen (Benutzer braucht das Recht "
                         "„FRITZ!Box Einstellungen“)") from e
    except FritzConnectionException as e:
        _drop(address)
        raise FritzError(f"TR-064 nicht erreichbar ({e}) – auf der FRITZ!Box „Zugriff für Anwendungen zulassen“ "
                         "aktivieren (Heimnetz → Netzwerk → Netzwerkeinstellungen)") from e
    except Exception as e:  # noqa: BLE001
        _drop(address)
        raise FritzError(f"{e.__class__.__name__}: {e}") from e
    fs = FritzStatus(fc)
    up_bits, down_bits = _safe(lambda: fs.max_bit_rate, (None, None)) or (None, None)
    up_rate, down_rate = _safe(lambda: fs.transmission_rate, (None, None)) or (None, None)
    link = _call(fc, "WANCommonIFC1", "GetCommonLinkProperties")
    ui = _call(fc, "UserInterface1", "GetInfo")
    log_text = _call(fc, "DeviceInfo1", "GetDeviceLog").get("NewDeviceLog") or ""
    conn_svc = _safe(lambda: fs.connection_service)
    data = {
        "model": info.get("NewModelName"), "firmware": info.get("NewSoftwareVersion"), "serial": info.get("NewSerialNumber"),
        "hardware": info.get("NewHardwareVersion"), "uptime": info.get("NewUpTime"),
        "wan": {
            "connected": bool(_safe(lambda: fs.is_connected, False)), "linked": bool(_safe(lambda: fs.is_linked, False)),
            "access_type": link.get("NewWANAccessType"), "physical": link.get("NewPhysicalLinkStatus"),
            "ipv4": _safe(lambda: fs.external_ip), "ipv6": _safe(lambda: fs.external_ipv6),
            "ipv6_prefix": _safe(lambda: fs.ipv6_prefix),
            "uptime": _safe(lambda: fs.connection_uptime), "max_up": up_bits, "max_down": down_bits,
            "rate_up": up_rate, "rate_down": down_rate,
            "bytes_sent": _safe(lambda: fs.bytes_sent), "bytes_received": _safe(lambda: fs.bytes_received),
            "service": conn_svc,
        },
        "update": {"available": bool(ui.get("NewUpgradeAvailable")), "version": ui.get("NewX_AVM-DE_Version") or None,
                   "info_url": ui.get("NewX_AVM-DE_InfoURL") or None},
        "dsl": _dsl(fc),
        "wlans": _wlans(fc),
        "hosts": _safe(lambda: _hosts(fc), []),
        "port_forwards": _safe(lambda: _port_forwards(fc, conn_svc), []),
        "smarthome": _safe(lambda: _smarthome(fc), []),
        "log": [line for line in log_text.splitlines() if line.strip()][:80],
        "ts": time.time(),
    }
    return data


async def collect(address: str, user: str, password: str, tls: bool = False, port: int | None = None) -> dict:
    import asyncio
    return await asyncio.to_thread(collect_sync, address, user, password, tls, port)
