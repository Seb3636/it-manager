"""Synology NAS via SNMP, read-only: SYNOLOGY-SYSTEM-MIB / DISK-MIB / RAID-MIB (enterprise 6574).

A handful of GETs for system health plus two small table walks (disks, volumes/RAID) – gentle on the NAS.
Runs in addition to the standard SNMP collect (system + interfaces), triggered when the device's
sysObjectID identifies it as Synology (enterprise 6574) or Synology is chosen as the vendor.
"""
from . import snmp

SYN = "1.3.6.1.4.1.6574"

# scalar system health (SYNOLOGY-SYSTEM-MIB)
SYS = {
    "status": f"{SYN}.1.1.0",        # systemStatus: 1 Normal, 2 Failed
    "temperature": f"{SYN}.1.2.0",   # °C
    "power": f"{SYN}.1.3.0",         # powerStatus: 1 Normal, 2 Failed
    "system_fan": f"{SYN}.1.4.1.0",  # 1 Normal, 2 Failed
    "cpu_fan": f"{SYN}.1.4.2.0",     # 1 Normal, 2 Failed
    "model": f"{SYN}.1.5.1.0",
    "serial": f"{SYN}.1.5.2.0",
    "version": f"{SYN}.1.5.3.0",     # DSM version
    "upgrade": f"{SYN}.1.5.4.0",     # upgradeAvailable: 1 Available, 2 Unavailable, 3 Connecting, 4 Disconnected, 5 Others
}
# disk table (SYNOLOGY-DISK-MIB): 6574.2.1.1.<col>.<i>
DISK = f"{SYN}.2.1.1"
# RAID/volume table (SYNOLOGY-RAID-MIB): 6574.3.1.1.<col>.<i>
RAID = f"{SYN}.3.1.1"

OK_FAIL = {1: "Normal", 2: "Fehler"}
UPGRADE = {1: "Update verfügbar", 2: "aktuell", 3: "verbindet …", 4: "getrennt", 5: "unbekannt"}
DISK_STATUS = {1: "Normal", 2: "Initialisiert", 3: "Nicht initialisiert", 4: "Systempartition defekt", 5: "Abgestürzt"}
RAID_STATUS = {1: "Normal", 2: "Repariert", 3: "Migriert", 4: "Erweitert", 5: "Löscht", 6: "Erstellt",
               7: "Synchronisiert", 8: "Paritätsprüfung", 9: "Zusammenbau", 10: "Abbruch", 11: "Degradiert",
               12: "Abgestürzt", 13: "Data-Scrubbing", 14: "Deploying", 15: "Undeploying", 16: "Cache einbinden",
               17: "Cache aushängen", 18: "SHR-Erweiterung", 19: "SHR→Pool", 20: "SHR1→SHR2", 21: "unbekannt"}
RAID_OK = {1, 2, 3, 4, 7, 8, 13}   # normal or a benign/transitional background task


async def collect(sess: snmp.Session) -> dict:
    v = await sess.get(SYS)
    status = snmp._int(v["status"])
    power = snmp._int(v["power"])
    sfan = snmp._int(v["system_fan"])
    cfan = snmp._int(v["cpu_fan"])

    # disks: walk id/model/type/status/temperature columns (2..6) under diskTable
    disk_cols = {}
    for col in (2, 3, 4, 5, 6):
        disk_cols[col] = await sess.walk(f"{DISK}.{col}")
    idx = sorted({k[-1] for col in disk_cols.values() for k in col})
    disks = []
    for i in idx:
        st = snmp._int(disk_cols[5].get((i,)))
        disks.append({
            "id": snmp._str(disk_cols[2].get((i,))), "model": snmp._str(disk_cols[3].get((i,))),
            "type": snmp._str(disk_cols[4].get((i,))), "status": st,
            "status_label": DISK_STATUS.get(st, "unbekannt"), "temp": snmp._int(disk_cols[6].get((i,))),
        })

    # volumes / RAID: raidName (2), raidStatus (3)
    rname = await sess.walk(f"{RAID}.2")
    rstat = await sess.walk(f"{RAID}.3")
    ridx = sorted({k[-1] for k in list(rname) + list(rstat)})
    raids = []
    for i in ridx:
        st = snmp._int(rstat.get((i,)))
        raids.append({"name": snmp._str(rname.get((i,))) or f"Volume {i}", "status": st,
                      "status_label": RAID_STATUS.get(st, "unbekannt")})

    problems = []
    if status == 2:
        problems.append("Systemstatus: Fehler")
    if power == 2:
        problems.append("Netzteil: Fehler")
    if sfan == 2:
        problems.append("Systemlüfter: Fehler")
    if cfan == 2:
        problems.append("CPU-Lüfter: Fehler")
    for d in disks:
        if d["status"] not in (1, 2):
            problems.append(f"{d['id'] or 'Disk'}: {d['status_label']}")
    for r in raids:
        if r["status"] not in RAID_OK:
            problems.append(f"{r['name']}: {r['status_label']}")

    return {
        "status": status, "status_label": OK_FAIL.get(status, "unbekannt"),
        "power": power, "power_label": OK_FAIL.get(power), "system_fan": sfan, "system_fan_label": OK_FAIL.get(sfan),
        "cpu_fan": cfan, "cpu_fan_label": OK_FAIL.get(cfan), "temperature": snmp._int(v["temperature"]),
        "model": snmp._str(v["model"]), "serial": snmp._str(v["serial"]), "version": snmp._str(v["version"]),
        "upgrade": snmp._int(v["upgrade"]), "upgrade_label": UPGRADE.get(snmp._int(v["upgrade"])),
        "upgrade_available": snmp._int(v["upgrade"]) == 1,
        "disks": disks, "disks_ok": sum(1 for d in disks if d["status"] in (1, 2)), "disks_total": len(disks),
        "raids": raids, "raids_ok": sum(1 for r in raids if r["status"] in RAID_OK), "raids_total": len(raids),
        "problems": problems, "ok": not problems,
    }
