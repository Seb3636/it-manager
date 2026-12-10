"""SNMP collector for switches: IF-MIB, EtherLike, Q-BRIDGE (VLANs), BRIDGE (FDB), LLDP, POWER-ETHERNET."""
import asyncio
import logging
import time

from pysnmp.hlapi.v3arch.asyncio import (CommunityData, ContextData, ObjectIdentity, ObjectType, SnmpEngine,
                                         UdpTransportTarget, UsmUserData, bulk_walk_cmd, get_cmd,
                                         usmAesCfb128Protocol, usmAesCfb256Protocol, usmDESPrivProtocol,
                                         usmHMAC192SHA256AuthProtocol, usmHMAC384SHA512AuthProtocol,
                                         usmHMACMD5AuthProtocol, usmHMACSHAAuthProtocol, usmNoAuthProtocol,
                                         usmNoPrivProtocol)

log = logging.getLogger("itm.snmp")

AUTH = {"none": usmNoAuthProtocol, "MD5": usmHMACMD5AuthProtocol, "SHA": usmHMACSHAAuthProtocol,
        "SHA256": usmHMAC192SHA256AuthProtocol, "SHA512": usmHMAC384SHA512AuthProtocol}
PRIV = {"none": usmNoPrivProtocol, "DES": usmDESPrivProtocol, "AES": usmAesCfb128Protocol, "AES256": usmAesCfb256Protocol}

SYS = {"descr": "1.3.6.1.2.1.1.1.0", "object_id": "1.3.6.1.2.1.1.2.0", "uptime": "1.3.6.1.2.1.1.3.0",
       "contact": "1.3.6.1.2.1.1.4.0", "name": "1.3.6.1.2.1.1.5.0", "location": "1.3.6.1.2.1.1.6.0"}
IF = "1.3.6.1.2.1.2.2.1"
IFX = "1.3.6.1.2.1.31.1.1.1"
DUPLEX = "1.3.6.1.2.1.10.7.2.1.19"
BASE_PORT_IF = "1.3.6.1.2.1.17.1.4.1.2"
PVID = "1.3.6.1.2.1.17.7.1.4.5.1.1"
VLAN_NAME = "1.3.6.1.2.1.17.7.1.4.3.1.1"
VLAN_STATIC_EGRESS = "1.3.6.1.2.1.17.7.1.4.3.1.2"
VLAN_STATIC_UNTAGGED = "1.3.6.1.2.1.17.7.1.4.3.1.4"
VLAN_CUR_EGRESS = "1.3.6.1.2.1.17.7.1.4.2.1.4"
VLAN_CUR_UNTAGGED = "1.3.6.1.2.1.17.7.1.4.2.1.5"
FDB_Q = "1.3.6.1.2.1.17.7.1.2.2.1.2"
FDB_D = "1.3.6.1.2.1.17.4.3.1.2"
LLDP_LOC_PORT_ID = "1.0.8802.1.1.2.1.3.7.1.3"
LLDP_LOC_PORT_DESC = "1.0.8802.1.1.2.1.3.7.1.4"
LLDP_REM = "1.0.8802.1.1.2.1.4.1.1"  # .5 chassisId .7 portId .8 portDesc .9 sysName .10 sysDesc
POE_STATUS = "1.3.6.1.2.1.105.1.1.1.6"

ADMIN = {1: "up", 2: "down", 3: "testing"}
OPER = {1: "up", 2: "down", 3: "testing", 4: "unknown", 5: "dormant", 6: "notPresent", 7: "lowerLayerDown"}
DUPLEX_TXT = {1: None, 2: "half", 3: "full"}
POE = {1: "aus", 2: "sucht", 3: "liefert", 4: "Fehler", 5: "Test", 6: "Fehler"}
PHYSICAL_TYPES = {6, 62, 69, 117}  # ethernetCsmacd, fastEther, fastEtherFX, gigabitEthernet
LAG_TYPE = 161


class SnmpError(Exception):
    pass


# Query profiles: "fast" suits most managed switches; "gentle" is for slow smart switches (e.g. D-Link DGS-1210) and
# long paths (probe through an agent): few concurrent requests, small GETBULK responses, longer timeouts.
PROFILES = {
    "fast": {"parallel": 8, "reps": 30, "timeout": 3, "retries": 1},
    "gentle": {"parallel": 2, "reps": 10, "timeout": 6, "retries": 2},
    # fragile devices: one request at a time with a pause in between, polled at most every 5 minutes
    "minimal": {"parallel": 1, "reps": 10, "timeout": 6, "retries": 1, "pace": 0.25, "min_interval": 300},
}

# sysObjectID enterprise number -> vendor; profile = default before auto-detection, hints shown in the UI
VENDORS = {
    171: {"name": "D-Link", "profile": "minimal", "hints": [
        "LLDP ist ab Werk aus: L2 Features → LLDP → LLDP State „Enabled“ (sonst keine Nachbarn).",
        "SNMP: Management → SNMP Settings aktivieren; unter „Trusted Host“ ggf. die IP des abfragenden Systems eintragen.",
        "Smart-Switches (z.B. DGS-1210) vertragen wenig SNMP-Last – voreingestellt ist die minimale Abfrage (eine Anfrage zur Zeit, höchstens alle 5 Minuten)."]},
    4526: {"name": "Netgear", "profile": "fast", "hints": []},
    9: {"name": "Cisco", "profile": "fast", "hints": ["Ohne LLDP liefern Cisco-Geräte Nachbarn oft nur per CDP (wird nicht abgefragt): „lldp run“ aktivieren."]},
    11: {"name": "HPE", "profile": "fast", "hints": []},
    25506: {"name": "HPE/H3C", "profile": "fast", "hints": []},
    47196: {"name": "HPE Aruba", "profile": "fast", "hints": []},
    11863: {"name": "TP-Link", "profile": "gentle", "hints": ["TP-Link Smart-Switches: SNMP und LLDP in der Weboberfläche einzeln aktivieren."]},
    41112: {"name": "Ubiquiti", "profile": "fast", "hints": []},
    4413: {"name": "Ubiquiti/Broadcom", "profile": "fast", "hints": []},
    14988: {"name": "MikroTik", "profile": "fast", "hints": []},
    2011: {"name": "Huawei", "profile": "fast", "hints": []},
    890: {"name": "Zyxel", "profile": "gentle", "hints": []},
    674: {"name": "Dell", "profile": "fast", "hints": []},
    6486: {"name": "Alcatel-Lucent", "profile": "fast", "hints": []},
    1916: {"name": "Extreme", "profile": "fast", "hints": []},
    2636: {"name": "Juniper", "profile": "fast", "hints": []},
    207: {"name": "Allied Telesis", "profile": "fast", "hints": []},
    5624: {"name": "Enterasys", "profile": "fast", "hints": []},
    12356: {"name": "Fortinet", "profile": "fast", "hints": []},
    2604: {"name": "Sophos", "profile": "fast", "hints": []},
    8072: {"name": "Linux/Net-SNMP", "profile": "fast", "hints": []},
    6574: {"name": "Synology", "profile": "fast", "hints": [
        "Synology-NAS zusätzlich auslesen: in DSM unter „Systemsteuerung → Terminal & SNMP → SNMP“ aktivieren "
        "(SNMPv1/v2c-Community oder SNMPv3). Liefert Status, Temperatur, Lüfter, Festplatten und Volumes/RAID."]},
}


def vendor(object_id: str | None) -> dict | None:
    """'1.3.6.1.4.1.171.10.76.28.2' -> D-Link entry."""
    parts = (object_id or "").split(".")
    if len(parts) > 6 and parts[:6] == ["1", "3", "6", "1", "4", "1"]:
        try:
            v = VENDORS.get(int(parts[6]))
        except ValueError:
            return None
        return {**v, "enterprise": int(parts[6])} if v else {"name": f"Enterprise {parts[6]}", "profile": "fast", "hints": [],
                                                           "enterprise": int(parts[6])}
    return None


class Session:
    def __init__(self, address: str, port: int, version: str, community: str | None, v3: dict | None,
                 timeout: float = 3, retries: int = 1, reps: int = 30, pace: float = 0):
        self.engine = SnmpEngine()
        self.address, self.port, self.timeout, self.retries, self.reps = address, port, timeout, retries, reps
        self.pace = pace  # pause between requests (fragile devices)
        if version == "3":
            v3 = v3 or {}
            auth = v3.get("auth_protocol") or "none"
            priv = v3.get("priv_protocol") or "none"
            self.auth = UsmUserData(v3.get("username", ""),
                                    authKey=v3.get("auth_password") if auth != "none" else None,
                                    privKey=v3.get("priv_password") if priv != "none" else None,
                                    authProtocol=AUTH.get(auth, usmNoAuthProtocol),
                                    privProtocol=PRIV.get(priv, usmNoPrivProtocol))
        else:
            self.auth = CommunityData(community or "public", mpModel=1)
        self.target = None

    async def _target(self):
        if not self.target:
            self.target = await UdpTransportTarget.create((self.address, self.port), timeout=self.timeout,
                                                          retries=self.retries)
        return self.target

    async def get(self, oids: dict[str, str]) -> dict:
        err, status, _, binds = await get_cmd(self.engine, self.auth, await self._target(), ContextData(),
                                             *(ObjectType(ObjectIdentity(o)) for o in oids.values()))
        if err:
            raise SnmpError(str(err))
        if status:
            raise SnmpError(status.prettyPrint())
        out = {}
        for key, (_, val) in zip(oids, binds):
            out[key] = None if val.__class__.__name__ in ("NoSuchObject", "NoSuchInstance", "EndOfMibView") else val
        return out

    async def walk(self, base: str, max_rows: int = 20000, diag: dict | None = None) -> dict[tuple, object]:
        """Returns {index-suffix-tuple: value}. Missing tables yield {}. A walk that breaks off midway returns the
        rows read so far and notes the error in diag["partial"]."""
        prefix = tuple(int(x) for x in base.split("."))
        out = {}
        async for err, status, _, binds in bulk_walk_cmd(self.engine, self.auth, await self._target(), ContextData(),
                                                         0, self.reps, ObjectType(ObjectIdentity(base)),
                                                         lexicographicMode=False):
            if err:
                if out:
                    if diag is not None:
                        diag["partial"] = str(err)
                    break
                raise SnmpError(str(err))
            if status:
                break
            for oid, val in binds:
                t = tuple(oid)
                if t[:len(prefix)] != prefix:
                    return out
                out[t[len(prefix):]] = val
                if len(out) >= max_rows:
                    return out
            if self.pace:
                await asyncio.sleep(self.pace)
        return out

    def close(self):
        try:
            self.engine.close_dispatcher()
        except Exception:  # noqa: BLE001
            pass


def _int(v, default=None):
    try:
        return int(v)
    except (TypeError, ValueError):
        return default


def _bytes(v) -> bytes:
    try:
        return bytes(v.asOctets())
    except AttributeError:
        return b""


def _str(v) -> str:
    b = _bytes(v)
    if not b:
        return "" if v is None else str(v)
    try:
        s = b.decode("utf-8")
        if s.isprintable():
            return s.strip("\x00 ").strip()
    except UnicodeDecodeError:
        pass
    return ":".join(f"{x:02x}" for x in b)


def _mac(b: bytes) -> str:
    return ":".join(f"{x:02x}" for x in b) if len(b) == 6 else ""


def _column(table: dict, col: int) -> dict[int, object]:
    return {k[1]: v for k, v in table.items() if len(k) == 2 and k[0] == col}


def _stack_unit(name: str, descr: str) -> int | None:
    """Stack member number from names like '1/g1', '2/0/5', 'unit 2 port 3', 'Gi1/0/1'."""
    import re
    m = re.search(r"unit\s+(\d+)", descr, re.I) or re.match(r"^[A-Za-z-]*(\d+)/", name)
    return int(m.group(1)) if m else None


def _bitmap_ports(b: bytes) -> list[int]:
    ports = []
    for i, byte in enumerate(b):
        for bit in range(8):
            if byte & (0x80 >> bit):
                ports.append(i * 8 + bit + 1)
    return ports


async def test(sess: Session) -> dict:
    vals = await sess.get({"name": SYS["name"], "descr": SYS["descr"]})
    if vals["name"] is None and vals["descr"] is None:
        raise SnmpError("Keine Antwort auf sysName/sysDescr")
    return {"name": _str(vals["name"]), "descr": _str(vals["descr"])}


# only the columns we use are walked (a 48-port ifTable has 22 columns, we need 13; ifXTable 19, we need 5)
IF_COLS = (2, 3, 4, 5, 6, 7, 8, 9, 10, 13, 14, 16, 20)
IFX_COLS = (1, 6, 10, 15, 18)
LLDP_REM_COLS = (5, 7, 8, 9, 10)
TABLE_LABELS = {"if": "Interfaces (IF-MIB)", "ifx": "Interfaces erweitert (64-bit, Namen)", "duplex": "Duplex (EtherLike)",
                "baseport": "Bridge-Ports", "pvid": "Port-VLAN (PVID)", "vname": "VLAN-Namen", "vst_e": "VLAN statisch",
                "vst_u": "VLAN statisch untagged", "vcur_e": "VLAN aktuell", "vcur_u": "VLAN aktuell untagged",
                "lldp_loc_id": "LLDP lokale Ports", "lldp_loc_desc": "LLDP Portbeschreibung", "lldp_rem": "LLDP-Nachbarn",
                "poe": "PoE", "fdb": "MAC-Tabelle"}


async def collect(sess: Session, prev: dict | None = None, parallel: int = 8) -> dict:
    now = time.time()
    t0 = time.monotonic()
    try:
        sysv = await sess.get(SYS)
        if all(v is None for v in sysv.values()):
            raise SnmpError("Gerät antwortet nicht")
    except Exception as e:  # noqa: BLE001 – timeouts, unreachable/unresolvable target: the device does not answer at all
        err = e if isinstance(e, SnmpError) else SnmpError(str(e) or e.__class__.__name__)
        err.diag = {"duration_ms": int((time.monotonic() - t0) * 1000), "parallel": parallel, "reps": sess.reps,
                    "timeout": sess.timeout, "retries": sess.retries, "failed": True, "stage": "system", "error": str(err), "tables": {}}
        raise err from (None if err is e else e)
    uptime = (_int(sysv["uptime"], 0) or 0) / 100

    # (table, oid, column) – tables split into the columns we need; limited concurrency per profile
    jobs = [("if", f"{IF}.{c}", c) for c in IF_COLS] + [("ifx", f"{IFX}.{c}", c) for c in IFX_COLS] + \
        [("lldp_rem", f"{LLDP_REM}.{c}", c) for c in LLDP_REM_COLS] + \
        [(n, o, None) for n, o in (("duplex", DUPLEX), ("baseport", BASE_PORT_IF), ("pvid", PVID), ("vname", VLAN_NAME),
                                   ("vst_e", VLAN_STATIC_EGRESS), ("vst_u", VLAN_STATIC_UNTAGGED), ("vcur_e", VLAN_CUR_EGRESS),
                                   ("vcur_u", VLAN_CUR_UNTAGGED), ("lldp_loc_id", LLDP_LOC_PORT_ID),
                                   ("lldp_loc_desc", LLDP_LOC_PORT_DESC), ("poe", POE_STATUS))]
    sem = asyncio.Semaphore(max(1, parallel))
    diag: dict[str, dict] = {}

    async def run(name, oid, col):
        d = diag.setdefault(name, {"rows": 0, "ms": 0, "error": None, "partial": None})
        async with sem:
            t = time.monotonic()
            info: dict = {}
            try:
                rows = await sess.walk(oid, diag=info)
            except SnmpError as e:
                log.debug("walk %s: %s", oid, e)
                rows, d["error"] = {}, str(e)
            d["ms"] += int((time.monotonic() - t) * 1000)
            d["rows"] += len(rows)
            d["partial"] = d["partial"] or info.get("partial")
            return name, ({(col, *k): v for k, v in rows.items()} if col is not None else rows)

    res: dict[str, dict] = {}
    for name, rows in await asyncio.gather(*(run(*j) for j in jobs)):
        res.setdefault(name, {}).update(rows)

    async def fdb_walk():
        for oid in (FDB_Q, FDB_D):
            name, rows = await run("fdb", oid, None)
            if rows:
                return rows
        return {}
    fdb = await fdb_walk()
    for d in diag.values():
        if d["rows"] and d["error"]:
            d["error"] = None  # one column failed but others delivered – reported as partial
            d["partial"] = d["partial"] or "einzelne Spalten ohne Antwort"

    iftab, ifx = res["if"], res["ifx"]
    if not iftab:
        err = diag["if"]["error"] or "keine Daten"
        e = SnmpError(f"IF-MIB (Interfaces) nicht lesbar: {err}")
        e.diag = {"duration_ms": int((time.monotonic() - t0) * 1000), "parallel": parallel, "reps": sess.reps,
                  "timeout": sess.timeout, "failed": True, "object_id": str(sysv["object_id"] or ""),
                  "tables": {k: {**v, "label": TABLE_LABELS.get(k, k)} for k, v in diag.items()}}
        raise e
    descr, itype, mtu, speed, phys = (_column(iftab, c) for c in (2, 3, 4, 5, 6))
    admin, oper, lastch = (_column(iftab, c) for c in (7, 8, 9))
    in_disc, in_err, out_err = (_column(iftab, c) for c in (13, 14, 20))
    in_oct32, out_oct32 = _column(iftab, 10), _column(iftab, 16)
    xname, in_hc, out_hc, hspeed, alias = (_column(ifx, c) for c in (1, 6, 10, 15, 18))
    duplex = {k[0]: _int(v) for k, v in res["duplex"].items() if len(k) == 1}

    base_to_if = {k[0]: _int(v) for k, v in res["baseport"].items() if len(k) == 1}
    to_if = (lambda bp: base_to_if.get(bp, bp))  # no BRIDGE-MIB mapping -> assume basePort == ifIndex

    ports: dict[int, dict] = {}
    prev_counters = (prev or {}).get("counters", {})
    counters = {}
    for idx in sorted(descr):
        in_o = _int(in_hc.get(idx)) if idx in in_hc else _int(in_oct32.get(idx))
        out_o = _int(out_hc.get(idx)) if idx in out_hc else _int(out_oct32.get(idx))
        wrap = 2 ** 64 if idx in in_hc else 2 ** 32
        counters[str(idx)] = [in_o, out_o, now, _int(in_err.get(idx), 0), _int(out_err.get(idx), 0)]
        in_rate = out_rate = err_delta = None
        p = prev_counters.get(str(idx))
        if p and in_o is not None and p[0] is not None and now > p[2]:
            dt = now - p[2]
            in_rate = ((in_o - p[0]) % wrap) / dt
            out_rate = ((out_o - p[1]) % wrap) / dt if out_o is not None and p[1] is not None else None
            err_delta = max(0, (counters[str(idx)][3] - (p[3] if len(p) > 3 else 0))) + \
                max(0, (counters[str(idx)][4] - (p[4] if len(p) > 4 else 0)))
        hs = _int(hspeed.get(idx))
        sp = hs if hs else ((_int(speed.get(idx), 0) or 0) // 1_000_000)
        lc = _int(lastch.get(idx))
        ports[idx] = {
            "index": idx, "name": _str(xname.get(idx)) or _str(descr.get(idx)), "descr": _str(descr.get(idx)),
            "alias": _str(alias.get(idx)), "type": _int(itype.get(idx)), "mtu": _int(mtu.get(idx)),
            "mac": _mac(_bytes(phys.get(idx))), "speed": sp or None,
            "admin": ADMIN.get(_int(admin.get(idx)), "?"), "oper": OPER.get(_int(oper.get(idx)), "?"),
            "duplex": DUPLEX_TXT.get(duplex.get(idx)), "last_change": (uptime - lc / 100) if lc else None,
            "in_errors": _int(in_err.get(idx), 0), "out_errors": _int(out_err.get(idx), 0),
            "in_discards": _int(in_disc.get(idx), 0), "in_rate": in_rate, "out_rate": out_rate,
            "err_delta": err_delta, "physical": _int(itype.get(idx)) in PHYSICAL_TYPES,
            "lag": _int(itype.get(idx)) == LAG_TYPE, "unit": _stack_unit(_str(xname.get(idx)), _str(descr.get(idx))),
            "_traffic": (in_o or 0) + (out_o or 0),
            "pvid": None, "untagged": [], "tagged": [], "lldp": None, "macs": 0, "mac_list": [], "poe": None,
        }

    # Stackable switches list ports of absent stack members: hide units without any link or traffic ever
    units: dict[int, list[dict]] = {}
    for p in ports.values():
        if p["physical"] and p["unit"] is not None:
            units.setdefault(p["unit"], []).append(p)
    absent_units = [u for u, lst in units.items()
                    if len(units) > 1 and not any(p["oper"] == "up" or p["_traffic"] for p in lst)]
    for u in absent_units:
        for p in units[u]:
            p["physical"], p["absent"] = False, True
    for p in ports.values():
        p.pop("_traffic", None)

    # PVID
    for k, v in res["pvid"].items():
        if len(k) == 1 and to_if(k[0]) in ports:
            ports[to_if(k[0])]["pvid"] = _int(v)

    # VLANs (prefer current table, fall back to static config)
    vnames = {k[0]: _str(v) for k, v in res["vname"].items() if len(k) == 1}
    egress = {k[-1]: _bytes(v) for k, v in res["vcur_e"].items()} or {k[0]: _bytes(v) for k, v in res["vst_e"].items()}
    untag = {k[-1]: _bytes(v) for k, v in res["vcur_u"].items()} or {k[0]: _bytes(v) for k, v in res["vst_u"].items()}
    vlans = []
    for vid in sorted(set(egress) | set(vnames)):
        e = {to_if(p) for p in _bitmap_ports(egress.get(vid, b""))}
        # some vendors (e.g. Netgear) set untagged bits for non-members -> only members count
        u = {to_if(p) for p in _bitmap_ports(untag.get(vid, b""))} & e
        t = e - u
        for i in u:
            if i in ports:
                ports[i]["untagged"].append(vid)
        for i in t:
            if i in ports:
                ports[i]["tagged"].append(vid)
        vlans.append({"id": vid, "name": vnames.get(vid) or "", "untagged": sorted(i for i in u if i in ports),
                      "tagged": sorted(i for i in t if i in ports)})

    # LLDP neighbours: map local port number to ifIndex via port id/desc names, else ifIndex/basePort
    by_name = {}
    for i, p in ports.items():
        for n in (p["name"], p["descr"], p["alias"]):
            if n:
                by_name.setdefault(n.lower(), i)
    loc = {}
    for k, v in res["lldp_loc_id"].items():
        n = _str(v).lower()
        d = _str(res["lldp_loc_desc"].get(k)).lower()
        loc[k[0]] = by_name.get(n) or by_name.get(d)
    rem = res["lldp_rem"]
    neighbours = []
    for k, v in rem.items():
        if len(k) >= 4 and k[0] == 9:  # sysName column: index timeMark.localPort.remIndex
            idx_key = k[1:]
            lport = idx_key[1]
            ifidx = loc.get(lport) or (lport if lport in ports else to_if(lport))
            n = {"sys_name": _str(v), "port_id": _str(rem.get((7, *idx_key))),
                 "port_desc": _str(rem.get((8, *idx_key))), "chassis": _str(rem.get((5, *idx_key))),
                 "sys_desc": _str(rem.get((10, *idx_key)))[:200], "local_port": ifidx}
            neighbours.append(n)
            if ifidx in ports:
                ports[ifidx]["lldp"] = n

    # FDB / MAC table
    mac_rows = []
    for k, v in fdb.items():
        bp = _int(v)
        if not bp or len(k) < 6:
            continue
        mac = ":".join(f"{x:02x}" for x in k[-6:])
        vlan = k[0] if len(k) == 7 else None
        ifidx = to_if(bp)
        mac_rows.append({"mac": mac, "vlan": vlan, "port": ifidx})
        if ifidx in ports:
            ports[ifidx]["macs"] += 1
            if len(ports[ifidx]["mac_list"]) < 50:
                ports[ifidx]["mac_list"].append(mac)

    # PoE (portIndex usually equals basePort/ifIndex)
    for k, v in res["poe"].items():
        if len(k) == 2 and to_if(k[1]) in ports:
            ports[to_if(k[1])]["poe"] = POE.get(_int(v))

    return {
        "ts": now,
        "system": {"name": _str(sysv["name"]), "descr": _str(sysv["descr"]), "location": _str(sysv["location"]),
                   "contact": _str(sysv["contact"]), "object_id": str(sysv["object_id"] or ""), "uptime": uptime},
        "ports": list(ports.values()), "vlans": vlans, "neighbours": neighbours,
        "macs": mac_rows[:5000], "mac_total": len(mac_rows), "counters": counters,
        "features": {"vlans": bool(vlans), "lldp": bool(res["lldp_rem"]), "fdb": bool(fdb), "poe": bool(res["poe"])},
        "absent_units": absent_units,
        "vendor": vendor(str(sysv["object_id"] or "")),
        "snmp_diag": {"duration_ms": int((time.monotonic() - t0) * 1000), "parallel": parallel, "reps": sess.reps,
                      "timeout": sess.timeout, "tables": {k: {**v, "label": TABLE_LABELS.get(k, k)} for k, v in diag.items()}},
    }
