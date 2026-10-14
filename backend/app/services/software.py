"""Installed software of a host, read on demand (tab „Programme“).

- Windows: uninstall entries in the registry like „Programme und Features“ – the computer (64 and 32 bit) and the users
  whose registry is loaded (logged on); system components and updates are left out
- Linux: packages (dpkg or rpm; dpkg with „manually installed“ from apt-mark), plus snap and flatpak apps
Available updates: Windows via winget (runs as SYSTEM, matched to the uninstall entries by name), Linux from the agent's
update list (apt/dnf) plus snap refresh --list and flatpak remote-ls --updates. Updating runs as a normal job run.
"""
import json
import re
import shlex
from datetime import datetime, timezone

# newest winget of the App Installer package – SYSTEM has no winget on its PATH
FIND_WINGET = r"""
$wg = Get-ChildItem "$env:ProgramFiles\WindowsApps\Microsoft.DesktopAppInstaller_*_x64__8wekyb3d8bbwe\winget.exe" -ErrorAction SilentlyContinue |
  Sort-Object { try { [version](($_.Directory.Name -split '_')[1]) } catch { [version]'0.0' } } -Descending | Select-Object -First 1
"""

WINDOWS_SCRIPT = r'''
$roots = @(@{ p = 'HKLM:\SOFTWARE\Microsoft\Windows\CurrentVersion\Uninstall'; s = 'Computer' },
           @{ p = 'HKLM:\SOFTWARE\WOW6432Node\Microsoft\Windows\CurrentVersion\Uninstall'; s = 'Computer (32 Bit)' })
foreach ($h in @(Get-ChildItem Registry::HKEY_USERS -ErrorAction SilentlyContinue | Where-Object { $_.PSChildName -match '^S-1-5-21-[\d-]+$' })) {
  $n = $h.PSChildName
  try { $n = (New-Object Security.Principal.SecurityIdentifier($h.PSChildName)).Translate([Security.Principal.NTAccount]).Value } catch { }
  $roots += @{ p = "Registry::HKEY_USERS\$($h.PSChildName)\Software\Microsoft\Windows\CurrentVersion\Uninstall"; s = $n }
}
$items = foreach ($r in $roots) {
  foreach ($k in @(Get-ChildItem $r.p -ErrorAction SilentlyContinue)) {
    $v = Get-ItemProperty $k.PSPath -ErrorAction SilentlyContinue
    if (-not $v.DisplayName -or $v.SystemComponent -eq 1 -or $v.ParentKeyName -or $v.ReleaseType -match 'Update|Hotfix') { continue }
    [pscustomobject]@{ name = [string]$v.DisplayName; version = [string]$v.DisplayVersion; publisher = [string]$v.Publisher
                       installed = [string]$v.InstallDate; size = $v.EstimatedSize; scope = $r.s }
  }
}
'SOFTWARE'
ConvertTo-Json -InputObject @($items) -Compress
''' + FIND_WINGET + r'''
if ($wg) {
  [Console]::OutputEncoding = [Text.Encoding]::UTF8
  '@@WINGET'
  & $wg.FullName upgrade --include-unknown --accept-source-agreements --disable-interactivity 2>&1 | ForEach-Object { "$_" }
  '@@WINGETEND'
}
'''

LINUX_SCRIPT = r'''
export LANG=C
if command -v dpkg-query >/dev/null 2>&1; then
  echo "@@dpkg"; dpkg-query -W -f='${db:Status-Abbrev}\t${binary:Package}\t${Version}\t${Installed-Size}\t${Maintainer}\t${binary:Summary}\n' 2>/dev/null
  echo "@@dpkgtime"; stat -c '%Y %n' /var/lib/dpkg/info/*.list 2>/dev/null
  if command -v apt-mark >/dev/null 2>&1; then echo "@@manual"; apt-mark showmanual 2>/dev/null; fi
elif command -v rpm >/dev/null 2>&1; then
  echo "@@rpm"; rpm -qa --qf '%{NAME}\t%{VERSION}-%{RELEASE}\t%{SIZE}\t%{VENDOR}\t%{INSTALLTIME}\t%{SUMMARY}\n' 2>/dev/null
fi
if command -v snap >/dev/null 2>&1; then echo "@@snap"; snap list 2>/dev/null; echo "@@snapupd"; snap refresh --list 2>/dev/null; fi
if command -v flatpak >/dev/null 2>&1; then
  echo "@@flatpak"; flatpak list --app --columns=name,application,version,origin 2>/dev/null
  echo "@@flatpakupd"; flatpak remote-ls --updates --app --columns=application,version 2>/dev/null
fi
echo "@@end"
'''


def _day(ts: float | None) -> str | None:
    return datetime.fromtimestamp(ts, timezone.utc).date().isoformat() if ts else None


def _winget_tables(text: str) -> list[dict]:
    """winget's text tables (columns Name, Id, Version, Available, Source – headers are localised) → updates."""
    lines = [l.rsplit("\r", 1)[-1].rstrip() for l in text.splitlines()]
    out = []
    for i, line in enumerate(lines):
        if i == 0 or not re.fullmatch(r"-{20,}", line.strip()):
            continue
        starts = [m.start() for m in re.finditer(r"\S+", lines[i - 1])]
        if len(starts) < 4:
            continue
        for row in lines[i + 1:]:
            if not row.strip() or re.fullmatch(r"-{20,}", row.strip()) or len(row) < starts[3]:
                break
            cols = [row[a:b].strip() for a, b in zip(starts, starts[1:] + [len(row)])]
            if len(cols) < 4 or not cols[1] or " " in cols[1]:
                break
            out.append({"name": cols[0], "id": cols[1], "version": cols[2], "available": cols[3],
                        "source": cols[4] if len(cols) > 4 else ""})
    return out


def _attach_winget(items: list[dict], updates: list[dict]):
    for u in updates:
        if u["source"] == "msstore":
            continue  # store apps cannot be updated as SYSTEM
        short = u["name"].rstrip("…").strip()
        cands = [i for i in items if i["name"] == u["name"] or (u["name"].endswith("…") and i["name"].startswith(short))]
        cands.sort(key=lambda i: (i["version"] != u["version"], i["source"] != "Computer"))
        upd = {"version": u["available"], "via": "winget", "id": u["id"]}
        if cands and not cands[0].get("update"):
            cands[0]["update"] = upd
        elif not cands:
            items.append({"name": u["name"], "version": u["version"], "publisher": "", "installed": None, "size": None,
                          "source": "winget", "description": u["id"], "manual": None, "update": upd})


def _windows(stdout: str) -> list[dict]:
    wg = ""
    if "@@WINGET" in stdout:
        stdout, wg = stdout.split("@@WINGET", 1)
        wg = wg.split("@@WINGETEND", 1)[0]
    text = stdout[stdout.index("SOFTWARE") + 8:].strip().lstrip("﻿") if "SOFTWARE" in stdout else ""
    raw = json.loads(text) if text else []
    raw = raw if isinstance(raw, list) else [raw]
    seen, out = set(), []
    for i in raw:
        if not isinstance(i, dict) or not i.get("name"):
            continue
        key = (i["name"], i.get("version"), i.get("scope"))
        if key in seen:
            continue
        seen.add(key)
        d = (i.get("installed") or "").strip()
        installed = f"{d[:4]}-{d[4:6]}-{d[6:8]}" if len(d) == 8 and d.isdigit() else None
        size = i.get("size")
        out.append({"name": i["name"].strip(), "version": i.get("version") or "", "publisher": (i.get("publisher") or "").strip(),
                    "installed": installed, "size": int(size) * 1024 if isinstance(size, (int, float)) and size > 0 else None,
                    "source": i.get("scope") or "", "description": "", "manual": None})
    _attach_winget(out, _winget_tables(wg))
    return out


def _sections(stdout: str) -> dict[str, list[str]]:
    sec, cur = {}, None
    for line in stdout.splitlines():
        if line.startswith("@@"):
            cur = line[2:].strip()
            sec[cur] = []
        elif cur:
            sec[cur].append(line)
    return sec


def _linux(stdout: str, pkg_updates: list[dict]) -> list[dict]:
    sec = _sections(stdout)
    out = []
    via = "apt" if "dpkg" in sec else "dnf"
    upd = {u["name"]: {"version": u.get("new"), "via": via, "id": u["name"], "security": bool(u.get("security"))}
           for u in pkg_updates or [] if u.get("name")}
    snap_upd = {}
    for line in sec.get("snapupd", [])[1:]:  # Name Version Rev Size Publisher Notes
        f = line.split()
        if len(f) >= 2:
            snap_upd[f[0]] = {"version": f[1], "via": "snap", "id": f[0]}
    flat_upd = {}
    for line in sec.get("flatpakupd", []):
        f = line.split("\t")
        if f and f[0]:
            flat_upd[f[0]] = {"version": f[1] if len(f) > 1 else "", "via": "flatpak", "id": f[0]}
    if "dpkg" in sec:
        times = {}
        for line in sec.get("dpkgtime", []):
            p = line.split(" ", 1)
            if len(p) == 2 and p[0].isdigit():
                times[p[1].rsplit("/", 1)[-1][:-5]] = int(p[0])  # "pkg.list" / "pkg:amd64.list"
        manual = {m.strip() for m in sec.get("manual", []) if m.strip()} if "manual" in sec else None
        for line in sec["dpkg"]:
            f = line.split("\t")
            if len(f) < 6 or not f[0].startswith("ii"):
                continue
            name = f[1]
            base = name.split(":", 1)[0]
            ts = times.get(name) or times.get(base)
            out.append({"name": name, "version": f[2], "publisher": f[4].split("<", 1)[0].strip(),
                        "installed": _day(ts), "size": int(f[3]) * 1024 if f[3].isdigit() else None, "source": "apt",
                        "description": f[5], "manual": (base in manual or name in manual) if manual is not None else None,
                        "update": upd.get(base)})
    for line in sec.get("rpm", []):
        f = line.split("\t")
        if len(f) >= 6:
            out.append({"name": f[0], "version": f[1], "publisher": "" if f[3] == "(none)" else f[3],
                        "installed": _day(int(f[4])) if f[4].isdigit() else None,
                        "size": int(f[2]) if f[2].isdigit() else None, "source": "rpm", "description": f[5], "manual": None,
                        "update": upd.get(f[0])})
    for line in sec.get("snap", [])[1:]:  # header: Name Version Rev Tracking Publisher Notes
        f = line.split()
        if len(f) >= 5:
            notes = f[5] if len(f) > 5 else ""
            out.append({"name": f[0], "version": f[1], "publisher": f[4].rstrip("✓*"), "installed": None, "size": None,
                        "source": "snap", "description": "", "manual": notes not in ("base", "snapd", "core"),
                        "update": snap_upd.get(f[0])})
    for line in sec.get("flatpak", []):
        f = line.split("\t")
        if len(f) >= 3 and f[0]:
            out.append({"name": f[0], "version": f[2], "publisher": f[3] if len(f) > 3 else "", "installed": None, "size": None,
                        "source": "flatpak", "description": f[1], "manual": True, "update": flat_upd.get(f[1])})
    return out


def parse(stdout: str, windows: bool, pkg_updates: list[dict] | None = None) -> list[dict]:
    items = _windows(stdout) if windows else _linux(stdout, pkg_updates or [])
    for i in items:
        i.setdefault("update", None)
    return sorted(items, key=lambda i: (i["name"].lower(), i["source"]))


# ------------------------------------------------------------------ updating
_ID = re.compile(r"^[A-Za-z0-9][A-Za-z0-9+._:\-]{0,200}$")
APT = "DEBIAN_FRONTEND=noninteractive apt-get -o Dpkg::Options::=--force-confdef -o Dpkg::Options::=--force-confold"
WINGET_UPDATE = r"""
if (-not $wg) { Write-Output 'winget ist auf diesem Rechner nicht installiert'; exit 1 }
[Console]::OutputEncoding = [Text.Encoding]::UTF8
$failed = 0; $n = 0
foreach ($id in $ids) {
  $n++
  Write-Output "[$([int](($n - 1) / $ids.Count * 100))%] ($n/$($ids.Count)) Aktualisiere $id"
  & $wg.FullName upgrade --id $id --exact --silent --include-unknown --accept-package-agreements --accept-source-agreements --disable-interactivity 2>&1 |
    ForEach-Object { $l = ("$_" -split "`r")[-1].Trim(); if ($l -and $l -notmatch '^[-\\|/ ]+$' -and $l -notmatch '[█▒]') { "    $l" } }
  if ($LASTEXITCODE -ne 0) { Write-Output "    FEHLER (Code $LASTEXITCODE)"; $failed++ } else { Write-Output '    OK' }
}
Write-Output "[100%] Fertig: $($ids.Count - $failed) aktualisiert, $failed fehlgeschlagen"
exit [int]($failed -gt 0)
"""


def update_command(windows: bool, items: list[dict]) -> tuple[str, bool]:
    """Command for updating the given {via, id} items; returns (command, needs the package-manager lock)."""
    bad = [i.get("id") for i in items if not _ID.match(str(i.get("id") or ""))]
    if bad:
        raise ValueError(f"Ungültige Paketkennung: {bad[0]}")
    groups: dict[str, list[str]] = {}
    for i in items:
        groups.setdefault(i.get("via"), []).append(i["id"])
    if not groups:
        raise ValueError("Keine Updates gewählt")
    if windows:
        if set(groups) != {"winget"}:
            raise ValueError("Unter Windows werden Programme über winget aktualisiert")
        ids = ", ".join("'" + x.replace("'", "''") + "'" for x in groups["winget"])
        return FIND_WINGET + f"$ids = @({ids})\n" + WINGET_UPDATE, False
    if set(groups) - {"apt", "dnf", "snap", "flatpak"}:
        raise ValueError("Unbekannte Paketquelle")
    q = lambda xs: " ".join(shlex.quote(x) for x in xs)  # noqa: E731
    parts = []
    if "apt" in groups:
        parts.append(f"{APT} update -qq && {APT} install -y --only-upgrade {q(groups['apt'])}")
    if "dnf" in groups:
        parts.append(f"dnf -y upgrade {q(groups['dnf'])}")
    if "snap" in groups:
        parts.append(f"snap refresh {q(groups['snap'])}")
    if "flatpak" in groups:
        parts.append(f"flatpak update -y --noninteractive {q(groups['flatpak'])}")
    return " && ".join(f"( {p} )" for p in parts) + " && echo '>>> Fertig'", bool({"apt", "dnf"} & set(groups))
