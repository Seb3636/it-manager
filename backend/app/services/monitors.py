"""Monitor layout of a remote desktop, so the browser shows one monitor at a time and can switch between them.

The remote side always delivers the whole desktop (krdp workspace stream, UltraVNC with all monitors); the browser
crops it. Monitors are returned as fractions of the desktop's bounding box (x, y, w, h in 0..1) – independent of the
pixel size the stream actually has (scaling, DPI).
- Linux: kscreen-doctor (KDE, Wayland and X11) in the desktop user's session, xrandr as fallback (X11)
- Windows (assistance/UltraVNC): Screen.AllScreens, per-monitor DPI aware, read in the logged-on user's session via a
  short scheduled task (a SYSTEM service only sees session 0)
"""
import base64
import json
import re

from .linuxdesk import _COMMON

LINUX_SCRIPT = _COMMON + r'''
U=$(seat_user)
[ -z "$U" ] && { echo "NOUSER"; exit 0; }
uid=$(id -u "$U")
if command -v kscreen-doctor >/dev/null; then
  echo "KSCREEN"
  sudo -u "$U" XDG_RUNTIME_DIR=/run/user/$uid DBUS_SESSION_BUS_ADDRESS=unix:path=/run/user/$uid/bus \
    WAYLAND_DISPLAY=wayland-0 DISPLAY=:0 timeout 10 kscreen-doctor -j 2>/dev/null
elif command -v xrandr >/dev/null; then
  echo "XRANDR"
  sudo -u "$U" DISPLAY=:0 XAUTHORITY="$(getent passwd "$U" | cut -d: -f6)/.Xauthority" timeout 10 xrandr --listactivemonitors 2>/dev/null
fi
'''

# runs in the user's session; per-monitor DPI aware so the bounds are physical pixels like UltraVNC's framebuffer
_WIN_INNER = r'''
Add-Type -Namespace ItmW -Name Dpi -MemberDefinition '[DllImport("user32.dll")] public static extern bool SetProcessDpiAwarenessContext(IntPtr v);'
try { [void][ItmW.Dpi]::SetProcessDpiAwarenessContext([IntPtr]-4) } catch {}
Add-Type -AssemblyName System.Windows.Forms
@([System.Windows.Forms.Screen]::AllScreens | ForEach-Object { @{ name = $_.DeviceName; x = $_.Bounds.X; y = $_.Bounds.Y; w = $_.Bounds.Width; h = $_.Bounds.Height; primary = $_.Primary } }) |
  ConvertTo-Json -Compress | Set-Content -Path (Join-Path $env:TEMP 'itm-monitors.json') -Encoding UTF8
'''


def windows_script() -> str:
    enc = base64.b64encode(_WIN_INNER.encode("utf-16-le")).decode()
    return rf'''
$ErrorActionPreference = 'Stop'
$u = (Get-CimInstance Win32_ComputerSystem).UserName
if (-not $u) {{ Write-Output 'NOUSER'; exit 0 }}
$sid = (New-Object System.Security.Principal.NTAccount($u)).Translate([System.Security.Principal.SecurityIdentifier]).Value
$prof = (Get-ItemProperty "HKLM:\SOFTWARE\Microsoft\Windows NT\CurrentVersion\ProfileList\$sid").ProfileImagePath
$out = Join-Path $prof 'AppData\Local\Temp\itm-monitors.json'
Remove-Item $out -ErrorAction SilentlyContinue
$cmd = '-NoProfile -NonInteractive -ExecutionPolicy Bypass -EncodedCommand {enc}'
# conhost --headless: no console window flashes up (Windows 10 1903+), older builds: hidden window
if ([Environment]::OSVersion.Version.Build -ge 18362) {{ $a = New-ScheduledTaskAction -Execute 'conhost.exe' -Argument "--headless powershell.exe $cmd" }}
else {{ $a = New-ScheduledTaskAction -Execute 'powershell.exe' -Argument "-WindowStyle Hidden $cmd" }}
$p = New-ScheduledTaskPrincipal -UserId $u -LogonType Interactive -RunLevel Limited
Register-ScheduledTask -TaskPath '\ITManager\' -TaskName 'Monitors' -Action $a -Principal $p -Force | Out-Null
try {{
  Start-ScheduledTask -TaskPath '\ITManager\' -TaskName 'Monitors'
  $t = 0; while (-not (Test-Path $out) -and $t -lt 40) {{ Start-Sleep -Milliseconds 250; $t++ }}
  Start-Sleep -Milliseconds 200
}} finally {{ Unregister-ScheduledTask -TaskPath '\ITManager\' -TaskName 'Monitors' -Confirm:$false -ErrorAction SilentlyContinue }}
if (Test-Path $out) {{ Write-Output 'SCREENS'; Get-Content $out -Raw; Remove-Item $out -ErrorAction SilentlyContinue }}
else {{ Write-Output 'TIMEOUT' }}
'''


def _kscreen(text: str) -> list[dict]:
    d = json.loads(text[text.index("{"):])
    out = []
    for o in d.get("outputs") or []:
        if not (o.get("enabled") and o.get("connected")):
            continue
        size, pos, scale = o.get("size") or {}, o.get("pos") or {}, o.get("scale") or 1
        w, h = (size.get("width") or 0) / scale, (size.get("height") or 0) / scale
        if o.get("rotation") in (2, 8):  # left/right: portrait
            w, h = h, w
        out.append({"name": o.get("name") or f"Monitor {len(out) + 1}", "x": pos.get("x", 0), "y": pos.get("y", 0),
                    "w": w, "h": h, "primary": o.get("priority") == 1})
    return out


def _xrandr(text: str) -> list[dict]:
    # " 0: +*DP-1 1920/527x1080/296+0+0  DP-1"
    out = []
    for m in re.finditer(r"^\s*\d+:\s+\+?(\*?)(\S+)\s+(\d+)/\d+x(\d+)/\d+\+(-?\d+)\+(-?\d+)", text, re.M):
        out.append({"name": m.group(2), "x": int(m.group(5)), "y": int(m.group(6)), "w": int(m.group(3)), "h": int(m.group(4)),
                    "primary": bool(m.group(1))})
    return out


def _windows(text: str) -> list[dict]:
    d = json.loads(text.strip().lstrip("\ufeff"))
    d = d if isinstance(d, list) else [d]  # PowerShell 5 unwraps single-element arrays
    return [{"name": (s.get("name") or "").lstrip("\\.") or f"Monitor {i + 1}", "x": s["x"], "y": s["y"],
             "w": s["w"], "h": s["h"], "primary": bool(s.get("primary"))} for i, s in enumerate(d)]


def normalize(mons: list[dict]) -> list[dict]:
    """Fractions of the bounding box, ordered left to right (then top to bottom), numbered like the user sees them."""
    mons = [m for m in mons if m["w"] > 0 and m["h"] > 0]
    if not mons:
        return []
    x0, y0 = min(m["x"] for m in mons), min(m["y"] for m in mons)
    W, H = max(m["x"] + m["w"] for m in mons) - x0, max(m["y"] + m["h"] for m in mons) - y0
    mons.sort(key=lambda m: (m["x"], m["y"]))
    return [{"index": i + 1, "name": m["name"], "primary": m["primary"], "width": round(m["w"]), "height": round(m["h"]),
             "x": (m["x"] - x0) / W, "y": (m["y"] - y0) / H, "w": m["w"] / W, "h": m["h"] / H} for i, m in enumerate(mons)]


def parse(stdout: str) -> list[dict]:
    text = (stdout or "").strip()
    try:
        if text.startswith("KSCREEN"):
            return normalize(_kscreen(text[7:]))
        if text.startswith("XRANDR"):
            return normalize(_xrandr(text[6:]))
        if "SCREENS" in text:
            return normalize(_windows(text[text.index("SCREENS") + 7:]))
    except (ValueError, KeyError, TypeError):
        pass
    return []
