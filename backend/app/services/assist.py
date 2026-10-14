r"""Assisted remote support for Windows (TeamViewer-like): UltraVNC in the logged-on user's session, every connection
must be accepted by the user in a dialog on their screen.

UltraVNC listens on localhost only (LoopbackOnly) and is reached exclusively through the agent tunnel; its service runs
only while a support session is active. Installer: official download (uvnc.eu) pinned by the SHA-256 from the reviewed
winget manifest uvncbvba.UltraVNC 1.8.3.0.

Config location: since 1.8 the service reads ONLY %ProgramData%\UltraVNC\ultravnc.ini (winvnc.cpp extractConfig);
an ini in the install folder is merely migrated once if none exists there. setpasswd.exe also writes there.

Consent logic (UltraVNC source, vncclient.cpp FilterClients_Ask_Permission / vncserver.cpp VerifyHost):
QuerySetting=4 with empty AuthHosts -> every connection is queried; QueryAccept=0 -> refuse on timeout;
QueryIfNoLogon=1 -> also query when nobody is logged on (nobody answers -> refused).
"""
import secrets
import string

VERSION = "1.8.3.0"
DOWNLOADS = {
    "x64": ("https://uvnc.eu/download/1800/UltraVNC_1830_x64_Setup.exe",
            "E9C22419EF3128A707B0D004A2C58E25459528C5C12D104DEA56E5E662BD131E"),
    "x86": ("https://uvnc.eu/download/1800/UltraVNC_1830_x86_Setup.exe",
            "3A6D1E3E63B353C3392D0193E67E349440268FE2D7D6769EC184D3D9EB15AA13"),
}
PORT = 5900
QUERY_TIMEOUT = 30
SERVICE = "uvnc_service"

_FIND_DIR = r"""
function Find-Uvnc {
  $d = (Get-ItemProperty 'HKLM:\SOFTWARE\Microsoft\Windows\CurrentVersion\Uninstall\Ultravnc2_is1' -ErrorAction SilentlyContinue).InstallLocation
  if ($d -and (Test-Path (Join-Path $d 'winvnc.exe'))) { return $d.TrimEnd('\') }
  foreach ($c in @("$env:ProgramFiles\uvnc\UltraVNC", "$env:ProgramFiles\uvnc bvba\UltraVNC", "${env:ProgramFiles(x86)}\uvnc\UltraVNC")) {
    if (Test-Path (Join-Path $c 'winvnc.exe')) { return $c }
  }
  return $null
}
"""


def new_password() -> str:
    """VNC passwords are limited to 8 characters."""
    alphabet = string.ascii_letters + string.digits
    return "".join(secrets.choice(alphabet) for _ in range(8))


def _ps_str(s: str) -> str:
    return "'" + s.replace("'", "''") + "'"


# settings that make the session safe – checked before every session (fail closed)
REQUIRED = {"LoopbackOnly": "1", "QuerySetting": "4", "QueryAccept": "0", "QueryIfNoLogon": "1", "AuthRequired": "1",
            "AllowProperties": "0", "FileTransferEnabled": "0"}
_INI_PATH = r"$cfgDir = Join-Path $env:ProgramData 'UltraVNC'; $cfg = Join-Path $cfgDir 'ultravnc.ini'"
_CHECK_LINES = "".join("  if ($txt -notmatch '(?m)^%s=%s\\s*$') { $bad += '%s=%s' }\n" % (k, v, k, v) for k, v in REQUIRED.items())
_CHECK = _INI_PATH + "\n" + r"""
function Test-UvncConfig {
  if (-not (Test-Path $cfg)) { return "Konfiguration $cfg fehlt" }
  $txt = Get-Content $cfg -Raw
  $bad = @()
""" + _CHECK_LINES + r"""  if ($txt -notmatch '(?m)^passwd=[0-9A-Fa-f]{16}') { $bad += 'Passwort' }
  if ($bad.Count) { return "unsicher: " + ($bad -join ', ') }
  return $null
}
"""


def install_script(password: str, message: str) -> str:
    x64_url, x64_sha = DOWNLOADS["x64"]
    x86_url, x86_sha = DOWNLOADS["x86"]
    # the accept dialog text lives in the ini (ANSI); keep it on one line
    msg = message.replace("\r", " ").replace("\n", " ").replace("$", "").replace("`", "").replace('"@', "").replace("„", "").replace("“", "").replace("”", "")[:200]
    return _FIND_DIR + rf"""
$ErrorActionPreference = 'Stop'
[Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12
$existing = Find-Uvnc
$have = $null; if ($existing) {{ $have = (Get-Item (Join-Path $existing 'winvnc.exe')).VersionInfo.ProductVersion }}
$hasDe = $existing -and (Test-Path (Join-Path $existing 'languages\winvnclang_de.dll'))
if ($have -and $hasDe -and ($have -replace ',', '.' -replace ' ', '') -like '{VERSION.rsplit('.', 1)[0]}*') {{
  Write-Output "UltraVNC $have ist bereits installiert – nur Konfiguration wird neu geschrieben"
}} else {{
if ([Environment]::Is64BitOperatingSystem) {{ $url = '{x64_url}'; $sha = '{x64_sha}' }} else {{ $url = '{x86_url}'; $sha = '{x86_sha}' }}
$work = Join-Path $env:ProgramData 'ITManager'
New-Item -ItemType Directory -Force $work | Out-Null
$setup = Join-Path $work 'uvnc_setup.exe'
Write-Output "Lade $url"
Invoke-WebRequest -Uri $url -OutFile $setup -UseBasicParsing -TimeoutSec 300
$hash = (Get-FileHash $setup -Algorithm SHA256).Hash
if ($hash -ne $sha) {{ Remove-Item $setup -Force; throw "Prüfsumme stimmt nicht ($hash) – Installation abgebrochen" }}
Write-Output "Prüfsumme ok, installiere UltraVNC {VERSION} (Server + Sprachdateien)"
$setuplog = Join-Path $work 'uvnc-setup.log'
$p = Start-Process $setup -ArgumentList '/VERYSILENT', '/SUPPRESSMSGBOXES', '/NORESTART', '/SP-', "/LOG=$setuplog", '/COMPONENTS="UltraVNC_Server,UltraVNC_Viewer"', '/TASKS="installservice"' -PassThru
# bounded wait: a silent installer that hangs (e.g. GUI init in session 0 on some servers) must not block for ever
if (-not $p.WaitForExit(240000)) {{
  try {{ Stop-Process -Id $p.Id -Force -ErrorAction SilentlyContinue }} catch {{}}
  Get-Process uvnc_setup -ErrorAction SilentlyContinue | Stop-Process -Force -ErrorAction SilentlyContinue
  Remove-Item $setup -Force -ErrorAction SilentlyContinue
  throw "Installer reagiert nicht (nach 240 s abgebrochen). Letzte Logzeile: " + ((Get-Content $setuplog -ErrorAction SilentlyContinue | Select-Object -Last 1))
}}
Remove-Item $setup -Force -ErrorAction SilentlyContinue
if ($p.ExitCode -ne 0) {{ throw "Installer beendet mit Code $($p.ExitCode)" }}
}} # end of download/install
$dir = Find-Uvnc
if (-not $dir) {{ throw 'winvnc.exe nach der Installation nicht gefunden' }}
Stop-Service {SERVICE} -ErrorAction SilentlyContinue
Start-Sleep -Seconds 1
$ini = @"
[admin]
UseRegistry=0
MSLogonRequired=0
NewMSLogon=0
DebugMode=0
path=$dir
kickrdp=0
Language=de
service_commandline=
DisableTrayIcon=0
rdpmode=0
LoopbackOnly=1
AllowLoopback=1
AuthRequired=1
AuthHosts=
UseDSMPlugin=0
ConnectPriority=1
AllowShutdown=0
AllowProperties=0
AllowEditClients=0
FileTransferEnabled=0
FTUserImpersonation=1
BlankMonitorEnabled=0
BlankInputsOnly=0
SocketConnect=1
HTTPConnect=0
AutoPortSelect=0
PortNumber={PORT}
HTTPPortNumber=5800
IdleTimeout=0
RemoveWallpaper=0
RemoveAero=0
QuerySetting=4
QueryTimeout={QUERY_TIMEOUT}
QueryAccept=0
QueryIfNoLogon=1
InputsEnabled=1
LockSetting=0
LocalInputsDisabled=0
accept_reject_mesg={msg}
[UltraVNC]
passwd=
passwd2=
"@
{_CHECK}
# UltraVNC 1.8 service reads only %ProgramData%\UltraVNC\ultravnc.ini – write the full config there first,
# then let setpasswd.exe add the encrypted passwords to that same file (it keeps all other keys)
New-Item -ItemType Directory -Force $cfgDir | Out-Null
Set-Content -Path $cfg -Value $ini -Encoding Default
Set-Content -Path (Join-Path $dir 'ultravnc.ini') -Value $ini -Encoding Default  # keep the install folder copy consistent
& (Join-Path $dir 'setpasswd.exe') {_ps_str(password)} {_ps_str(new_password())} | Out-Null
# ProgramData config readable for users, writable only for admins/SYSTEM (users must not weaken the consent settings)
$acl = New-Object System.Security.AccessControl.DirectorySecurity
$acl.SetAccessRuleProtection($true, $false)
foreach ($r in @(@('*S-1-5-18', 'FullControl'), @('*S-1-5-32-544', 'FullControl'), @('*S-1-5-32-545', 'ReadAndExecute'))) {{
  $sid = New-Object System.Security.Principal.SecurityIdentifier($r[0].TrimStart('*'))
  $acl.AddAccessRule((New-Object System.Security.AccessControl.FileSystemAccessRule($sid, $r[1], 'ContainerInherit,ObjectInherit', 'None', 'Allow')))
}}
Set-Acl -Path $cfgDir -AclObject $acl
# inbound firewall rules created for winvnc are not needed (localhost only) – disable them
Get-NetFirewallApplicationFilter -ErrorAction SilentlyContinue | Where-Object {{ $_.Program -like '*winvnc*' }} |
  Get-NetFirewallRule -ErrorAction SilentlyContinue | Where-Object {{ $_.Direction -eq 'Inbound' }} | Disable-NetFirewallRule -ErrorAction SilentlyContinue
$problem = Test-UvncConfig
if ($problem) {{ throw "Konfiguration nicht wirksam ($problem) – Abbruch" }}
if (-not (Test-Path (Join-Path $dir 'languages\winvnclang_de.dll'))) {{ Write-Output 'Hinweis: deutsche Sprachdatei fehlt – Dialog erscheint auf Englisch' }}
# the service only runs during a support session
Set-Service {SERVICE} -StartupType Manual
Write-Output "UltraVNC eingerichtet ($cfg) – nur lokal erreichbar, Bestätigung bei jeder Verbindung, geprüft"
"""


LOGO_TMP = r"C:\ProgramData\ITManager\assist_logo.png"


def logo_script() -> str:
    """Convert the transferred brand logo into mylogo.bmp shown in the accept dialog (64x64, dialog background)."""
    return _FIND_DIR + rf"""
$ErrorActionPreference = 'Stop'
Add-Type -AssemblyName System.Drawing
$dir = Find-Uvnc
if (-not $dir) {{ throw 'UltraVNC nicht gefunden' }}
$src = [System.Drawing.Image]::FromFile('{LOGO_TMP}')
$size = 64
$bmp = New-Object System.Drawing.Bitmap($size, $size, [System.Drawing.Imaging.PixelFormat]::Format24bppRgb)
$g = [System.Drawing.Graphics]::FromImage($bmp)
$g.Clear([System.Drawing.SystemColors]::Control)
$g.InterpolationMode = [System.Drawing.Drawing2D.InterpolationMode]::HighQualityBicubic
$scale = [Math]::Min($size / $src.Width, $size / $src.Height)
$w = [int]($src.Width * $scale); $h = [int]($src.Height * $scale)
$g.DrawImage($src, [int](($size - $w) / 2), [int](($size - $h) / 2), $w, $h)
$g.Dispose(); $src.Dispose()
$bmp.Save((Join-Path $dir 'mylogo.bmp'), [System.Drawing.Imaging.ImageFormat]::Bmp)
$bmp.Dispose()
Remove-Item '{LOGO_TMP}' -Force -ErrorAction SilentlyContinue
Write-Output 'Logo für den Bestätigungsdialog gesetzt'
"""


def uninstall_script() -> str:
    return _FIND_DIR + rf"""
$ErrorActionPreference = 'Stop'
Stop-Service {SERVICE} -ErrorAction SilentlyContinue
$u = (Get-ItemProperty 'HKLM:\SOFTWARE\Microsoft\Windows\CurrentVersion\Uninstall\Ultravnc2_is1' -ErrorAction SilentlyContinue).UninstallString
if (-not $u) {{ $d = Find-Uvnc; if ($d) {{ $u = Join-Path $d 'unins000.exe' }} }}
if (-not $u) {{ Write-Output 'UltraVNC ist nicht installiert'; exit 0 }}
$exe = $u.Trim('"')
$p = Start-Process $exe -ArgumentList '/VERYSILENT', '/SUPPRESSMSGBOXES', '/NORESTART' -Wait -PassThru
Write-Output "UltraVNC entfernt (Code $($p.ExitCode))"
"""


def status_script() -> str:
    return _FIND_DIR + _CHECK + rf"""
$d = Find-Uvnc
$s = Get-Service {SERVICE} -ErrorAction SilentlyContinue
$v = $null; if ($d) {{ $v = (Get-Item (Join-Path $d 'winvnc.exe')).VersionInfo.ProductVersion }}
$problem = $null; if ($d) {{ $problem = Test-UvncConfig }}
@{{ installed = [bool]$d; dir = $d; version = $v; service = $(if ($s) {{ "$($s.Status)" }} else {{ $null }}); config = $cfg; config_problem = $problem }} | ConvertTo-Json -Compress
"""


START = _CHECK + rf"""
$ErrorActionPreference = 'Stop'
$problem = Test-UvncConfig
if ($problem) {{ Stop-Service {SERVICE} -ErrorAction SilentlyContinue; throw "Assistenz gesperrt – Konfiguration $problem. Bitte in den Host-Einstellungen neu einrichten." }}
Start-Service {SERVICE}
$t = 0
while ($t -lt 20) {{
  $c = Get-NetTCPConnection -LocalPort {PORT} -State Listen -ErrorAction SilentlyContinue
  if ($c) {{ Write-Output 'bereit'; exit 0 }}
  Start-Sleep -Milliseconds 500; $t++
}}
Write-Output 'Dienst gestartet, Port noch nicht bereit'
"""

STOP = f"Stop-Service {SERVICE} -ErrorAction SilentlyContinue; Write-Output 'gestoppt'"
