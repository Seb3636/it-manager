"""Assisted remote support for Windows (TeamViewer-like): UltraVNC in the logged-on user's session, every connection
must be accepted by the user in a dialog on their screen.

UltraVNC listens on localhost only (LoopbackOnly) and is reached exclusively through the agent tunnel; its service runs
only while a support session is active. Installer: official download (uvnc.eu) pinned by the SHA-256 from the reviewed
winget manifest uvncbvba.UltraVNC 1.8.3.0.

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


def install_script(password: str, message: str) -> str:
    x64_url, x64_sha = DOWNLOADS["x64"]
    x86_url, x86_sha = DOWNLOADS["x86"]
    # the accept dialog text lives in the ini (ANSI); keep it on one line
    msg = message.replace("\r", " ").replace("\n", " ").replace("$", "").replace("`", "").replace('"@', "")[:200]
    return _FIND_DIR + rf"""
$ErrorActionPreference = 'Stop'
[Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12
if ([Environment]::Is64BitOperatingSystem) {{ $url = '{x64_url}'; $sha = '{x64_sha}' }} else {{ $url = '{x86_url}'; $sha = '{x86_sha}' }}
$work = Join-Path $env:ProgramData 'ITManager'
New-Item -ItemType Directory -Force $work | Out-Null
$setup = Join-Path $work 'uvnc_setup.exe'
Write-Output "Lade $url"
Invoke-WebRequest -Uri $url -OutFile $setup -UseBasicParsing -TimeoutSec 300
$hash = (Get-FileHash $setup -Algorithm SHA256).Hash
if ($hash -ne $sha) {{ Remove-Item $setup -Force; throw "Prüfsumme stimmt nicht ($hash) – Installation abgebrochen" }}
Write-Output "Prüfsumme ok, installiere UltraVNC {VERSION} (nur Server-Komponente)"
$p = Start-Process $setup -ArgumentList '/VERYSILENT', '/SUPPRESSMSGBOXES', '/NORESTART', '/SP-', '/COMPONENTS="UltraVNC_Server"', '/TASKS="installservice"' -Wait -PassThru
Remove-Item $setup -Force -ErrorAction SilentlyContinue
if ($p.ExitCode -ne 0) {{ throw "Installer beendet mit Code $($p.ExitCode)" }}
$dir = Find-Uvnc
if (-not $dir) {{ throw 'winvnc.exe nach der Installation nicht gefunden' }}
Stop-Service {SERVICE} -ErrorAction SilentlyContinue
$ini = @"
[admin]
UseRegistry=0
MSLogonRequired=0
NewMSLogon=0
DebugMode=0
path=$dir
kickrdp=0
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
Set-Content -Path (Join-Path $dir 'ultravnc.ini') -Value $ini -Encoding Default
& (Join-Path $dir 'setpasswd.exe') {_ps_str(password)} {_ps_str(new_password())} | Out-Null
# the service only runs during a support session
Set-Service {SERVICE} -StartupType Manual
Write-Output "UltraVNC {VERSION} installiert in $dir – nur lokal erreichbar, Bestätigung bei jeder Verbindung"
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
    return _FIND_DIR + rf"""
$d = Find-Uvnc
$s = Get-Service {SERVICE} -ErrorAction SilentlyContinue
$v = $null; if ($d) {{ $v = (Get-Item (Join-Path $d 'winvnc.exe')).VersionInfo.ProductVersion }}
@{{ installed = [bool]$d; dir = $d; version = $v; service = $(if ($s) {{ "$($s.Status)" }} else {{ $null }}) }} | ConvertTo-Json -Compress
"""


START = rf"""
$ErrorActionPreference = 'Stop'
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
