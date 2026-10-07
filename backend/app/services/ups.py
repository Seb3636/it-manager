"""UPS (USV) via SNMP, read-only: standard UPS-MIB (RFC 1628) and APC PowerNet-MIB.

Only a few GET requests per poll (no table walks) – UPS network cards are small devices.
"""
import time

from . import snmp

RFC = "1.3.6.1.2.1.33.1"
RFC_OIDS = {
    "manufacturer": f"{RFC}.1.1.0", "model": f"{RFC}.1.2.0", "firmware": f"{RFC}.1.3.0", "agent": f"{RFC}.1.4.0",
    "name": f"{RFC}.1.5.0",
    "battery_status": f"{RFC}.2.1.0", "on_battery_s": f"{RFC}.2.2.0", "runtime_min": f"{RFC}.2.3.0",
    "charge": f"{RFC}.2.4.0", "battery_v": f"{RFC}.2.5.0", "battery_temp": f"{RFC}.2.7.0",
    "input_line_bads": f"{RFC}.3.1.0", "input_freq": f"{RFC}.3.3.1.2.1", "input_v": f"{RFC}.3.3.1.3.1",
    "output_source": f"{RFC}.4.1.0", "output_freq": f"{RFC}.4.2.0", "output_v": f"{RFC}.4.4.1.2.1",
    "output_a": f"{RFC}.4.4.1.3.1", "output_w": f"{RFC}.4.4.1.4.1", "load": f"{RFC}.4.4.1.5.1",
    "alarms": f"{RFC}.6.1.0", "test_result": f"{RFC}.7.3.0", "rated_va": f"{RFC}.9.5.0", "rated_w": f"{RFC}.9.6.0",
}
APC = "1.3.6.1.4.1.318.1.1.1"
APC_OIDS = {
    "model": f"{APC}.1.1.1.0", "name": f"{APC}.1.1.2.0", "firmware": f"{APC}.1.2.1.0", "manufactured": f"{APC}.1.2.2.0",
    "serial": f"{APC}.1.2.3.0",
    "battery_status": f"{APC}.2.1.1.0", "on_battery_t": f"{APC}.2.1.2.0", "battery_replaced": f"{APC}.2.1.3.0",
    "charge": f"{APC}.2.2.1.0", "battery_temp": f"{APC}.2.2.2.0", "runtime_t": f"{APC}.2.2.3.0",
    "replace": f"{APC}.2.2.4.0", "battery_v": f"{APC}.2.2.8.0",
    "input_v": f"{APC}.3.2.1.0", "input_freq": f"{APC}.3.2.4.0", "fail_cause": f"{APC}.3.2.5.0",
    "output_status": f"{APC}.4.1.1.0", "output_v": f"{APC}.4.2.1.0", "output_freq": f"{APC}.4.2.2.0",
    "load": f"{APC}.4.2.3.0", "output_a": f"{APC}.4.2.4.0",
    "test_result": f"{APC}.7.2.3.0", "test_date": f"{APC}.7.2.4.0",
}
RFC_BATTERY = {1: "unbekannt", 2: "normal", 3: "niedrig", 4: "erschöpft"}
RFC_SOURCE = {1: "sonstige", 2: "keine Ausgangsspannung", 3: "Netzbetrieb", 4: "Bypass", 5: "Batteriebetrieb",
              6: "Netzbetrieb (Spannungsanhebung)", 7: "Netzbetrieb (Spannungsabsenkung)"}
RFC_TEST = {1: "bestanden", 2: "Warnung", 3: "Fehler", 4: "abgebrochen", 5: "läuft", 6: "kein Test durchgeführt"}
APC_BATTERY = {1: "unbekannt", 2: "normal", 3: "niedrig", 4: "Fehler"}
APC_OUTPUT = {1: "unbekannt", 2: "Netzbetrieb", 3: "Batteriebetrieb", 4: "Netzbetrieb (SmartBoost)", 5: "Schlafmodus (zeitgesteuert)",
              6: "Software-Bypass", 7: "aus", 8: "Neustart", 9: "Bypass (Schalter)", 10: "Bypass (Hardwarefehler)",
              11: "Schlafmodus bis Netzrückkehr", 12: "Netzbetrieb (SmartTrim)", 13: "Eco-Modus", 14: "Hot-Standby",
              15: "Batterietest", 16: "Notabschaltung"}
APC_TEST = {1: "bestanden", 2: "Fehler", 3: "ungültiger Test", 4: "läuft"}
APC_FAIL = {1: "kein Ausfall", 2: "hohe Netzspannung", 3: "Brownout", 4: "Blackout", 5: "kleiner Spannungseinbruch",
            6: "tiefer Spannungseinbruch", 7: "kleine Spannungsspitze", 8: "große Spannungsspitze", 9: "Selbsttest",
            10: "Netzspannungsänderung"}


def _n(v, scale: float = 1):
    i = snmp._int(v)
    return None if i is None else round(i * scale, 2)


def _ticks_min(v):
    i = snmp._int(v)
    return None if i is None else round(i / 100 / 60, 1)


async def _get(sess: snmp.Session, oids: dict) -> dict:
    """GETs in small batches (some UPS cards reject larger PDUs); unknown OIDs come back as None."""
    out, items = {}, list(oids.items())
    for i in range(0, len(items), 10):
        out.update(await sess.get(dict(items[i:i + 10])))
    return out


async def collect(sess: snmp.Session) -> dict:
    sysv = await sess.get(snmp.SYS)
    if all(v is None for v in sysv.values()):
        raise snmp.SnmpError("USV antwortet nicht")
    oid = str(sysv["object_id"] or "")
    apc_first = oid.startswith("1.3.6.1.4.1.318.")
    data = None
    for mib in (("apc", "rfc") if apc_first else ("rfc", "apc")):
        raw = await _get(sess, APC_OIDS if mib == "apc" else RFC_OIDS)
        if sum(v is not None for v in raw.values()) >= 3:
            data = _apc(raw) if mib == "apc" else _rfc(raw)
            break
    if not data:
        raise snmp.SnmpError("Weder UPS-MIB (RFC 1628) noch APC PowerNet-MIB lesbar – SNMP-Zugang/Ansicht der USV prüfen")
    data.update({"ts": time.time(), "sys_name": snmp._str(sysv["name"]), "sys_descr": snmp._str(sysv["descr"]),
                 "object_id": oid, "uptime": (snmp._int(sysv["uptime"], 0) or 0) / 100,
                 "location": snmp._str(sysv["location"]), "contact": snmp._str(sysv["contact"])})
    data["problems"] = problems(data)
    return data


def _rfc(r: dict) -> dict:
    src = snmp._int(r["output_source"])
    bat = snmp._int(r["battery_status"])
    on_bat_s = snmp._int(r["on_battery_s"])
    return {
        "mib": "UPS-MIB (RFC 1628)",
        "manufacturer": snmp._str(r["manufacturer"]), "model": snmp._str(r["model"]), "firmware": snmp._str(r["firmware"]),
        "agent": snmp._str(r["agent"]), "name": snmp._str(r["name"]), "serial": None,
        "on_battery": src == 5, "output_state": RFC_SOURCE.get(src, "unbekannt" if src is None else str(src)),
        "battery_state": RFC_BATTERY.get(bat, "unbekannt"), "battery_low": bat in (3, 4),
        "battery_replace": None, "on_battery_min": round(on_bat_s / 60, 1) if on_bat_s else 0,
        "runtime_min": _n(r["runtime_min"]), "charge": _n(r["charge"]),
        "battery_v": _n(r["battery_v"], 0.1), "battery_temp": _n(r["battery_temp"]),
        "input_v": _n(r["input_v"]), "input_freq": _n(r["input_freq"], 0.1), "input_events": _n(r["input_line_bads"]),
        "output_v": _n(r["output_v"]), "output_freq": _n(r["output_freq"], 0.1), "output_a": _n(r["output_a"], 0.1),
        "output_w": _n(r["output_w"]), "load": _n(r["load"]),
        "alarms": _n(r["alarms"]), "test_result": RFC_TEST.get(snmp._int(r["test_result"])),
        "test_failed": snmp._int(r["test_result"]) in (2, 3), "test_date": None,
        "rated_va": _n(r["rated_va"]), "rated_w": _n(r["rated_w"]), "fail_cause": None, "battery_replaced": None,
    }


def _apc(r: dict) -> dict:
    out = snmp._int(r["output_status"])
    bat = snmp._int(r["battery_status"])
    return {
        "mib": "APC PowerNet-MIB",
        "manufacturer": "APC / Schneider Electric", "model": snmp._str(r["model"]), "firmware": snmp._str(r["firmware"]),
        "agent": None, "name": snmp._str(r["name"]), "serial": snmp._str(r["serial"]), "manufactured": snmp._str(r["manufactured"]),
        "on_battery": out in (3, 16), "output_state": APC_OUTPUT.get(out, "unbekannt" if out is None else str(out)),
        "battery_state": APC_BATTERY.get(bat, "unbekannt"), "battery_low": bat in (3, 4),
        "battery_replace": snmp._int(r["replace"]) == 2, "on_battery_min": _ticks_min(r["on_battery_t"]) or 0,
        "runtime_min": _ticks_min(r["runtime_t"]), "charge": _n(r["charge"]),
        "battery_v": _n(r["battery_v"]), "battery_temp": _n(r["battery_temp"]),
        "input_v": _n(r["input_v"]), "input_freq": _n(r["input_freq"]), "input_events": None,
        "output_v": _n(r["output_v"]), "output_freq": _n(r["output_freq"]), "output_a": _n(r["output_a"]),
        "output_w": None, "load": _n(r["load"]),
        "alarms": None, "test_result": APC_TEST.get(snmp._int(r["test_result"])), "test_failed": snmp._int(r["test_result"]) == 2,
        "test_date": snmp._str(r["test_date"]) or None, "rated_va": None, "rated_w": None,
        "fail_cause": APC_FAIL.get(snmp._int(r["fail_cause"])), "battery_replaced": snmp._str(r["battery_replaced"]) or None,
    }


def problems(u: dict) -> list[str]:
    p = []
    if u.get("on_battery"):
        p.append(f"Batteriebetrieb seit {u.get('on_battery_min') or 0:g} min")
    if u.get("battery_low"):
        p.append(f"Batterie {u.get('battery_state')}")
    if u.get("battery_replace"):
        p.append("Batterie muss ersetzt werden")
    if u.get("test_failed"):
        p.append(f"Selbsttest: {u.get('test_result')}")
    if u.get("alarms"):
        p.append(f"{u['alarms']} Alarm(e) aktiv")
    return p
