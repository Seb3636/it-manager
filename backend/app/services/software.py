"""Installed software of a host, read on demand (tab „Programme“).

- Windows: uninstall entries in the registry like „Programme und Features“ – the computer (64 and 32 bit) and the users
  whose registry is loaded (logged on); system components and updates are left out
- Linux: packages (dpkg or rpm; dpkg with „manually installed“ from apt-mark), plus snap and flatpak apps
"""
import json
from datetime import datetime, timezone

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
if command -v snap >/dev/null 2>&1; then echo "@@snap"; snap list 2>/dev/null; fi
if command -v flatpak >/dev/null 2>&1; then echo "@@flatpak"; flatpak list --app --columns=name,application,version,origin 2>/dev/null; fi
echo "@@end"
'''


def _day(ts: float | None) -> str | None:
    return datetime.fromtimestamp(ts, timezone.utc).date().isoformat() if ts else None


def _windows(stdout: str) -> list[dict]:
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


def _linux(stdout: str) -> list[dict]:
    sec = _sections(stdout)
    out = []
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
                        "description": f[5], "manual": (base in manual or name in manual) if manual is not None else None})
    for line in sec.get("rpm", []):
        f = line.split("\t")
        if len(f) >= 6:
            out.append({"name": f[0], "version": f[1], "publisher": "" if f[3] == "(none)" else f[3],
                        "installed": _day(int(f[4])) if f[4].isdigit() else None,
                        "size": int(f[2]) if f[2].isdigit() else None, "source": "rpm", "description": f[5], "manual": None})
    for line in sec.get("snap", [])[1:]:  # header: Name Version Rev Tracking Publisher Notes
        f = line.split()
        if len(f) >= 5:
            notes = f[5] if len(f) > 5 else ""
            out.append({"name": f[0], "version": f[1], "publisher": f[4].rstrip("✓*"), "installed": None, "size": None,
                        "source": "snap", "description": "", "manual": notes not in ("base", "snapd", "core")})
    for line in sec.get("flatpak", []):
        f = line.split("\t")
        if len(f) >= 3 and f[0]:
            out.append({"name": f[0], "version": f[2], "publisher": f[3] if len(f) > 3 else "", "installed": None, "size": None,
                        "source": "flatpak", "description": f[1], "manual": True})
    return out


def parse(stdout: str, windows: bool) -> list[dict]:
    items = _windows(stdout) if windows else _linux(stdout)
    return sorted(items, key=lambda i: (i["name"].lower(), i["source"]))
