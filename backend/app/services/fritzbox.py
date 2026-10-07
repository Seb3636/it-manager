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
        wps = _call(fc, svc, "X_AVM-DE_GetWPSInfo") if "X_AVM-DE_GetWPSInfo" in fc.services[svc].actions else {}
        out[-1]["wps"] = {"mode": wps.get("NewX_AVM-DE_WPSMode"), "status": wps.get("NewX_AVM-DE_WPSStatus")} if wps else None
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
        out.append({"name": d.get("NewDeviceName"), "product": d.get("NewProductName"), "ain": d.get("NewAIN"), "present": d.get("NewPresent") == "CONNECTED",
                    "switch": d.get("NewSwitchState") if d.get("NewSwitchIsEnabled") == "ENABLED" else None,
                    "power": (d.get("NewMultimeterPower") or 0) / 100 if d.get("NewMultimeterIsEnabled") == "ENABLED" else None,
                    "energy": d.get("NewMultimeterEnergy") if d.get("NewMultimeterIsEnabled") == "ENABLED" else None,
                    "temp": temp / 10 if temp is not None else None,
                    "target": (d.get("NewHkrSetTemperature") or 0) / 10 if d.get("NewHkrIsEnabled") == "ENABLED" else None})
    return out


def _lan(fc, hosts: list[dict]) -> dict:
    """LAN totals (LANEthernetInterfaceConfig1) + per-port link state from the mesh topology of the box itself."""
    from fritzconnection.lib.fritzhosts import FritzHosts
    info = _call(fc, "LANEthernetInterfaceConfig1", "GetInfo")
    st = _call(fc, "LANEthernetInterfaceConfig1", "GetStatistics")
    ports = []
    mesh = _safe(lambda: FritzHosts(fc).get_mesh_topology()) or {}
    nodes = mesh.get("nodes") or []
    names = {n.get("uid"): n.get("device_name") for n in nodes}
    master = next((n for n in nodes if n.get("mesh_role") == "master"), None) or (nodes[0] if nodes else None)
    behind: dict[int, list[str]] = {}
    for h in hosts:
        if h.get("active") and h.get("port"):
            behind.setdefault(int(h["port"]), []).append(h.get("name") or h.get("ip") or "?")
    seen = set()
    for i in (master or {}).get("node_interfaces") or []:
        if i.get("type") != "LAN" or not (i.get("name") or "").startswith("LAN:"):
            continue
        n = int(i["name"].split(":")[1])
        seen.add(n)
        link = next((lk for lk in i.get("node_links") or [] if lk.get("state") == "CONNECTED"), None)
        peer = None
        if link:
            other = link.get("node_2_uid") if link.get("node_1_uid") == master.get("uid") else link.get("node_1_uid")
            peer = names.get(other) or names.get(link.get("node_2_uid"))
        ports.append({"port": n, "connected": bool(link), "rate": (link or {}).get("cur_data_rate_rx"),
                      "max_rate": (link or {}).get("max_data_rate_rx"), "peer": peer, "devices": sorted(behind.get(n, []))})
    for n in sorted(set(behind) - seen):  # boxes without mesh data: derive from the host list
        ports.append({"port": n, "connected": True, "rate": None, "max_rate": None, "peer": None, "devices": sorted(behind[n])})
    if ports:
        for n in range(1, max(4, max(p["port"] for p in ports)) + 1):
            if n not in {p["port"] for p in ports}:
                ports.append({"port": n, "connected": False, "rate": None, "max_rate": None, "peer": None, "devices": []})
    return {"status": info.get("NewStatus"), "mac": info.get("NewMACAddress"),
            "bytes_sent": st.get("NewBytesSent"), "bytes_received": st.get("NewBytesReceived"),
            "packets_sent": st.get("NewPacketsSent"), "packets_received": st.get("NewPacketsReceived"),
            "ports": sorted(ports, key=lambda p: p["port"])}


def _storage(fc) -> dict | None:
    """USB storage / FRITZ!NAS – only on boxes with the storage service (models with USB)."""
    if "X_AVM-DE_Storage1" not in fc.services:
        return None
    i = _call(fc, "X_AVM-DE_Storage1", "GetInfo")
    u = _call(fc, "X_AVM-DE_Storage1", "GetUserInfo") if "GetUserInfo" in fc.services["X_AVM-DE_Storage1"].actions else {}
    upnp = _call(fc, "X_AVM-DE_UPnP1", "GetInfo") if "X_AVM-DE_UPnP1" in fc.services else {}
    return {"ftp": bool(i.get("NewFTPEnable")), "ftp_status": i.get("NewFTPStatus"), "smb": bool(i.get("NewSMBEnable")),
            "ftp_wan": bool(i.get("NewFTPWANEnable")), "ftp_wan_ssl_only": bool(i.get("NewFTPWANSSLOnly")),
            "ftp_wan_port": i.get("NewFTPWANPort"), "nas_user": bool(u.get("NewEnable")) if u else None,
            "media_server": bool(upnp.get("NewUPnPMediaServer")) if upnp else None}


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
        "hosts": (hosts := _safe(lambda: _hosts(fc), [])),
        "lan": _safe(lambda: _lan(fc, hosts)),
        "storage": _safe(lambda: _storage(fc)),
        "port_forwards": _safe(lambda: _port_forwards(fc, conn_svc), []),
        "smarthome": _safe(lambda: _smarthome(fc), []),
        "log": [line for line in log_text.splitlines() if line.strip()][:80],
        "ts": time.time(),
    }
    return data


async def collect(address: str, user: str, password: str, tls: bool = False, port: int | None = None) -> dict:
    import asyncio
    return await asyncio.to_thread(collect_sync, address, user, password, tls, port)


# ------------------------------------------------------------------ control (only when "Steuerung" is enabled on the device)
ACTIONS = {"reboot", "reconnect", "wlan", "wps", "wol", "switch", "update"}


def action_sync(address: str, user: str, password: str, tls: bool, port: int | None, name: str, *, wlan: str | None = None,
                enable: bool | None = None, mac: str | None = None, ain: str | None = None, state: str | None = None) -> str:
    if name not in ACTIONS:
        raise FritzError("Unbekannte Aktion")
    fc = _connection(address, user, password, tls, port)
    svc = f"WLANConfiguration{int(wlan)}" if wlan and str(wlan).isdigit() else None
    if name in ("wlan", "wps") and svc not in fc.services:
        raise FritzError("WLAN nicht gefunden")
    if name == "reboot":
        fc.call_action("DeviceConfig1", "Reboot")
        return "FRITZ!Box startet neu (ca. 2–3 Minuten offline)"
    if name == "reconnect":
        fc.reconnect()
        return "Internetverbindung wird neu aufgebaut"
    if name == "wlan":
        fc.call_action(svc, "SetEnable", NewEnable=1 if enable else 0)
        return f"WLAN {'eingeschaltet' if enable else 'ausgeschaltet'}"
    if name == "wps":
        mode = "pbc" if enable is not False else "stop"
        r = fc.call_action(svc, "X_AVM-DE_SetWPSConfig", **{"NewX_AVM-DE_WPSMode": mode})
        return ("WPS aktiv – jetzt am Gerät WPS drücken (2 Minuten)" if mode == "pbc" else "WPS beendet") + \
            (f" · Status: {r.get('NewX_AVM-DE_WPSStatus')}" if r.get("NewX_AVM-DE_WPSStatus") else "")
    if name == "wol":
        if not mac:
            raise FritzError("MAC-Adresse fehlt")
        fc.call_action("Hosts1", "X_AVM-DE_WakeOnLANByMACAddress", NewMACAddress=mac)
        return f"Wake-on-LAN an {mac} gesendet"
    if name == "switch":
        if not ain or state not in ("ON", "OFF", "TOGGLE"):
            raise FritzError("Schalter/Zustand fehlt")
        fc.call_action("X_AVM-DE_Homeauto1", "SetSwitch", NewAIN=ain, NewSwitchState=state)
        return f"Schalter {state}"
    if name == "update":
        r = fc.call_action("UserInterface1", "X_AVM-DE_DoUpdate")
        return f"FRITZ!OS-Update gestartet ({r.get('NewX_AVM-DE_UpdateState') or 'läuft'}) – die Box startet danach neu"
    raise FritzError("Unbekannte Aktion")


async def action(address: str, user: str, password: str, tls: bool, port: int | None, name: str, **kw) -> str:
    import asyncio
    return await asyncio.to_thread(action_sync, address, user, password, tls, port, name, **kw)
