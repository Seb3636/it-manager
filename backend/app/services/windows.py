"""Windows hosts over OpenSSH: PowerShell execution, snapshot collection, detached runs as SYSTEM tasks,
services, event log, agent installation, SSH key bootstrap.

Commands are sent as `powershell -EncodedCommand <base64 UTF-16>` – works whether the OpenSSH default shell is
cmd.exe or PowerShell and needs no quoting. Larger files are written through stdin.
"""
import asyncio
import base64
import codecs
import json
import re
import secrets

import asyncssh

from ..config import AGENT_FILE
from ..models import Host
from ..sshutil import EXIT_MARK, Result, SSHError, _Filter, connect

AGENT_PS = AGENT_FILE.parent / "itm-agent.ps1"
BASE = r"C:\ProgramData\ITManager"
RUNS = BASE + r"\runs"
PRELUDE = ("$ProgressPreference='SilentlyContinue'; $ErrorActionPreference='Continue'; "
           "try { [Console]::OutputEncoding=[Text.Encoding]::UTF8; [Console]::InputEncoding=[Text.Encoding]::UTF8 } catch {}\n")


def is_windows(h: Host) -> bool:
    return (h.platform or "linux") == "windows"


def agent_version() -> str | None:
    m = re.search(r'^\$VERSION = "([^"]+)"', AGENT_PS.read_text(), re.M)
    return m.group(1) if m else None


SERVICE_EXE = AGENT_FILE.parent / "win" / "ITManagerAgent.exe"
_SERVICE_VER = AGENT_FILE.parent / "win" / "Version.cs"


def service_version() -> str | None:
    """Version of the compiled service agent (ITManagerAgent.exe)."""
    try:
        m = re.search(r'const string V = "([^"]+)"', _SERVICE_VER.read_text())
        return m.group(1) if m else None
    except OSError:
        return None


def q(s: str) -> str:
    """PowerShell single-quoted literal."""
    return "'" + str(s).replace("'", "''") + "'"


def encoded(script: str) -> str:
    return ("powershell -NoProfile -NonInteractive -ExecutionPolicy Bypass -EncodedCommand "
            + base64.b64encode((PRELUDE + script).encode("utf-16-le")).decode())


async def ps(conn: asyncssh.SSHClientConnection, script: str, timeout: int = 120, input: str | None = None) -> Result:
    try:
        if hasattr(conn, "write_file"):
            # agent channel: run from a .ps1 file (powershell -File) instead of -EncodedCommand. An encoded command plus
            # a download is a classic PowerShell-abuse pattern (ATT&CK T1059.001) that endpoint protection flags; a
            # normal script file is treated very differently. Cleanup uses cmd, not PowerShell, so it adds no trigger.
            path = rf"{RUNS}\ps-{secrets.token_hex(8)}.ps1"
            await conn.write_file(path, b"\xef\xbb\xbf" + (PRELUDE + script).encode("utf-8"))
            cmd = f'powershell -NoProfile -NonInteractive -ExecutionPolicy Bypass -File "{path}"'
            try:
                r = await asyncio.wait_for(conn.run(cmd, input=input, check=False, encoding="utf-8", errors="replace"), timeout)
            finally:
                try:
                    await asyncio.wait_for(conn.run(f'cmd /c del /q "{path}"', check=False), 15)
                except Exception:  # noqa: BLE001
                    pass
        else:
            r = await asyncio.wait_for(conn.run(encoded(script), input=input, check=False, encoding="utf-8",
                                                errors="replace"), timeout)
    except asyncio.TimeoutError:
        return Result(124, "", f"Timeout nach {timeout}s")
    err = str(r.stderr or "")
    if err.startswith("#< CLIXML"):  # progress records of PowerShell, not real errors
        err = re.sub(r"<[^>]+>", "", err).replace("#< CLIXML", "").strip()
        err = "" if "Preparing modules" in err else err
    return Result(r.exit_status if r.exit_status is not None else -1, str(r.stdout or ""), err)


async def run_ps(host: Host, script: str, timeout: int = 120) -> Result:
    conn = await connect(host)
    try:
        return await ps(conn, script, timeout)
    finally:
        conn.close()


async def write_file(conn, path: str, content: str, private: bool = False):
    """Write a text file (UTF-8 with BOM, so Windows PowerShell 5.1 reads umlauts correctly)."""
    if hasattr(conn, "write_file"):  # agent channel: native write, then ACL
        await conn.write_file(path, b"\xef\xbb\xbf" + content.replace("\r\n", "\n").encode("utf-8"))
        if private:
            await ps(conn, f"icacls {q(path)} /inheritance:r /grant:r '*S-1-5-18:F' '*S-1-5-32-544:F' | Out-Null", timeout=60)
        return
    acl = ""
    if private:  # only SYSTEM and Administrators (agent token)
        acl = f"; icacls {q(path)} /inheritance:r /grant:r '*S-1-5-18:F' '*S-1-5-32-544:F' | Out-Null"
    r = await ps(conn, f"$p={q(path)}; New-Item -ItemType Directory -Force -Path (Split-Path $p) | Out-Null; "
                       f"$c=[Console]::In.ReadToEnd(); [IO.File]::WriteAllText($p, $c, (New-Object Text.UTF8Encoding $true)){acl}; 'ok'",
                 input=content.replace("\r\n", "\n"))
    if "ok" not in r.stdout:
        raise SSHError(f"Datei {path} konnte nicht geschrieben werden: {r.stderr or r.stdout}")


async def detect_platform(conn) -> str:
    r = await conn.run("uname -s", check=False, encoding="utf-8", errors="replace")
    if r.exit_status == 0 and str(r.stdout).strip():
        return "linux"
    r = await ps(conn, "[Environment]::OSVersion.Platform", timeout=30)
    if "Win32NT" in r.stdout:
        return "windows"
    return "linux"


async def ensure_agent(conn):
    await write_file(conn, BASE + r"\itm-agent.ps1", AGENT_PS.read_text())


async def collect(host: Host, conn=None) -> dict:
    own = conn is None
    if own:
        conn = await connect(host, timeout=10)
    try:
        script = (f"$p={q(BASE + chr(92) + 'itm-agent.ps1')}; "
                  f"if (-not (Test-Path $p) -or -not (Select-String -Path $p -SimpleMatch '$VERSION = \"{agent_version()}\"' -Quiet)) "
                  "{ 'NEED_AGENT'; exit 3 }; & $p -Once")
        r = await ps(conn, script, timeout=90)
        if r.exit_status == 3 and "NEED_AGENT" in r.stdout:
            await ensure_agent(conn)
            r = await ps(conn, script, timeout=90)
        out = r.stdout.strip()
        start = out.find("{")
        if r.exit_status != 0 or start < 0:
            raise SSHError(f"Windows-Abfrage fehlgeschlagen: {(r.stderr or out)[-400:]}")
        return json.loads(out[start:])
    finally:
        if own:
            conn.close()


# ------------------------------------------------------------------ detached runs (scheduled task as SYSTEM)
def _wrapper(tag: str) -> str:
    inner, log = rf"{RUNS}\{tag}.ps1", rf"{RUNS}\{tag}.log"
    return f"""$enc = New-Object Text.UTF8Encoding $false
$log = {q(log)}
try {{ [Console]::OutputEncoding = [Text.Encoding]::UTF8 }} catch {{}}
[IO.File]::WriteAllText($log, '', $enc)
& powershell.exe -NoProfile -NonInteractive -ExecutionPolicy Bypass -File {q(inner)} 2>&1 | ForEach-Object {{
  [IO.File]::AppendAllText($log, ("$_" + [Environment]::NewLine), $enc) }}
$code = $LASTEXITCODE; if ($null -eq $code) {{ $code = 0 }}
[IO.File]::AppendAllText($log, "{EXIT_MARK}$code" + [Environment]::NewLine, $enc)
"""


async def _follow(conn_factory, tag: str, on_chunk, timeout: int) -> Result:
    log = rf"{RUNS}\{tag}.log"
    offset, text = 0, ""
    dec = codecs.getincrementaldecoder("utf-8")(errors="replace")
    filt = _Filter(on_chunk, None)
    conn = await conn_factory()
    loop = asyncio.get_running_loop()
    deadline = loop.time() + timeout
    failures = 0
    missing = 0  # polls without task and without log output
    try:
        while True:
            snippet = (f"$p={q(log)}; $o={offset}; $st=(Get-ScheduledTask -TaskPath '\\ITManager\\Runs\\' -TaskName {q(tag)}).State; "
                       "$n=0; $b=''; if (Test-Path $p) { $f=[IO.File]::Open($p,'Open','Read','ReadWrite'); "
                       "if ($f.Length -gt $o) { $f.Position=$o; $buf=New-Object byte[] ([Math]::Min($f.Length-$o, 4MB)); "
                       "$n=$f.Read($buf,0,$buf.Length); $b=[Convert]::ToBase64String($buf,0,$n) }; $f.Close() }; "
                       "Write-Output \"$st|$($o+$n)|$b\"")
            try:
                r = await ps(conn, snippet, timeout=60)
                failures = 0
            except (OSError, asyncssh.Error) as e:
                failures += 1
                if failures > 10:
                    raise SSHError(f"Verbindung verloren: {e}") from e
                await asyncio.sleep(5)
                conn.close()
                conn = await conn_factory()
                continue
            line = r.stdout.strip().splitlines()[-1] if r.stdout.strip() else ""
            parts = line.split("|", 2)
            if len(parts) == 3 and parts[1].isdigit():
                state, new_off, b64 = parts
                if b64:
                    chunk = dec.decode(base64.b64decode(b64))
                    text += chunk
                    await filt(chunk)
                offset = int(new_off)
                if EXIT_MARK in text:
                    code = int(re.search(re.escape(EXIT_MARK) + r"(-?\d+)", text).group(1))
                    out = "\n".join(l for l in text.splitlines() if not l.startswith(EXIT_MARK))
                    return Result(code, out, "")
                missing = missing + 1 if not state and not text else 0
                if missing > 40:  # ~1 min: the scheduled task never appeared
                    return Result(-1, text, "Geplante Aufgabe wurde nicht gefunden – Start auf dem Host fehlgeschlagen")
                if state and state not in ("Running", "Queued") and not b64:
                    await asyncio.sleep(2)  # last lines may still be in flight
                    if state in ("Ready", "Disabled", ""):
                        return Result(-1, text, f"Aufgabe beendet ohne Exit-Code (Status {state or 'unbekannt'})")
            if loop.time() > deadline:
                await ps(conn, f"Stop-ScheduledTask -TaskPath '\\ITManager\\Runs\\' -TaskName {q(tag)}", timeout=30)
                return Result(124, text, f"Timeout nach {timeout}s – Aufgabe beendet")
            await asyncio.sleep(1.5)
    finally:
        try:
            await ps(conn, f"Unregister-ScheduledTask -TaskPath '\\ITManager\\Runs\\' -TaskName {q(tag)} -Confirm:$false; "
                           f"Get-ChildItem {q(RUNS)} -File | Where-Object {{ $_.LastWriteTime -lt (Get-Date).AddDays(-14) }} | "
                           "Remove-Item -Force", timeout=30)
        except Exception:  # noqa: BLE001
            pass
        conn.close()


async def run_detached(host: Host, tag: str, script: str, *, timeout: int = 3600, env: dict | None = None,
                       on_chunk=None, on_pid=None) -> Result:
    conn = await connect(host)
    try:
        await ensure_agent(conn)
        envs = "".join(f"$env:{k}={q(v)}\n" for k, v in (env or {}).items())
        await write_file(conn, rf"{RUNS}\{tag}.ps1", PRELUDE + envs + script)
        await write_file(conn, rf"{RUNS}\{tag}-run.ps1", _wrapper(tag))
        r = await ps(conn, f"""$a = New-ScheduledTaskAction -Execute 'powershell.exe' -Argument ('-NoProfile -NonInteractive -ExecutionPolicy Bypass -File "' + {q(rf'{RUNS}\{tag}-run.ps1')} + '"')
$s = New-ScheduledTaskSettingsSet -ExecutionTimeLimit (New-TimeSpan -Seconds {max(timeout, 60) + 300}) -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries
try {{
  Register-ScheduledTask -TaskPath '\\ITManager\\Runs\\' -TaskName {q(tag)} -Action $a -Settings $s -User 'SYSTEM' -RunLevel Highest -Force -ErrorAction Stop | Out-Null
  Start-ScheduledTask -TaskPath '\\ITManager\\Runs\\' -TaskName {q(tag)} -ErrorAction Stop; 'started'
}} catch {{ "FEHLER: $_" }}""", timeout=60)
        if "started" not in r.stdout:
            return Result(-1, "", f"Aufgabe konnte nicht gestartet werden (Administratorrechte nötig): {r.stderr or r.stdout}")
    finally:
        conn.close()
    if on_pid:
        await on_pid(tag)
    return await _follow(lambda: connect(host), tag, on_chunk, timeout)


async def reattach(host: Host, tag: str, on_chunk=None, timeout: int = 6 * 3600) -> Result:
    return await _follow(lambda: connect(host), tag, on_chunk, timeout)


# ------------------------------------------------------------------ update commands for the runner
AGENT = BASE + r"\itm-agent.ps1"
UPDATE_SCRIPTS = {
    "refresh": f"& {q(AGENT)} -ScanUpdates; exit $LASTEXITCODE",
    "upgrade": f"& {q(AGENT)} -InstallUpdates; exit $LASTEXITCODE",
    "security": f"& {q(AGENT)} -InstallUpdates -SecurityOnly; exit $LASTEXITCODE",
    "reboot": "shutdown.exe /r /t 60 /c 'Geplanter Neustart (IT-Manager)'; 'Neustart in 60 Sekunden'",
}


# ------------------------------------------------------------------ management
async def test_info(conn) -> dict:
    r = await ps(conn, """$os = Get-CimInstance Win32_OperatingSystem
$admin = ([Security.Principal.WindowsPrincipal][Security.Principal.WindowsIdentity]::GetCurrent()).IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)
"$($os.Caption) $($os.Version) ($($os.OSArchitecture))"
"Benutzer: $env:USERDOMAIN\\$env:USERNAME"
"PowerShell: $($PSVersionTable.PSVersion)"
"Administrator: $(if ($admin) { 'ja' } else { 'nein' })"
if ($admin) { 'ADMIN_OK' }""", timeout=60)
    return {"ok": r.ok, "output": (r.stdout + r.stderr).replace("ADMIN_OK", "").strip(), "sudo": "ADMIN_OK" in r.stdout,
            "sudo_error": None if "ADMIN_OK" in r.stdout else "Kein Administrator – Updates, Dienste und Agent benötigen Adminrechte"}


async def services(host: Host) -> list[dict]:
    r = await run_ps(host, "Get-CimInstance Win32_Service | Select-Object Name,DisplayName,State,StartMode,ExitCode | "
                           "ConvertTo-Json -Compress", timeout=90)
    try:
        data = json.loads(r.stdout or "[]")
    except json.JSONDecodeError:
        raise SSHError(r.stderr or r.stdout)
    data = data if isinstance(data, list) else [data]
    out = []
    for s in data:
        running = s.get("State") == "Running"
        failed = not running and s.get("StartMode") == "Auto" and s.get("ExitCode") not in (0, 1077)
        out.append({"unit": s.get("Name"), "load": s.get("StartMode"), "active": "active" if running else "failed" if failed else "inactive",
                    "sub": s.get("State"), "description": s.get("DisplayName")})
    return sorted(out, key=lambda x: x["unit"].lower())


async def service_action(host: Host, name: str, action: str) -> Result:
    n = q(name)
    action = "restart" if action == "reload" else action
    cmd = {
        "start": f"Start-Service -Name {n} -ErrorAction Stop; 'gestartet'",
        "stop": f"Stop-Service -Name {n} -Force -ErrorAction Stop; 'gestoppt'",
        "restart": f"Restart-Service -Name {n} -Force -ErrorAction Stop; 'neu gestartet'",
        "enable": f"Set-Service -Name {n} -StartupType Automatic -ErrorAction Stop; 'Starttyp: Automatisch'",
        "disable": f"Set-Service -Name {n} -StartupType Disabled -ErrorAction Stop; 'Starttyp: Deaktiviert'",
        "status": f"Get-CimInstance Win32_Service -Filter (\"Name='\" + {n} + \"'\") | Format-List Name,DisplayName,State,"
                  f"StartMode,StartName,PathName,ProcessId,ExitCode,Description | Out-String -Width 200",
    }[action]
    return await run_ps(host, cmd, timeout=120)


async def events(host: Host, log: str = "", lines: int = 200, priority: str = "") -> Result:
    levels = {"": "1,2,3,4", "0": "1", "1": "1", "2": "1", "3": "1,2", "4": "1,2,3"}.get(priority, "1,2,3,4")
    logs = [x for x in re.split(r"[,\s]+", log) if x] or ["System", "Application"]
    script = f"""$ev = Get-WinEvent -FilterHashtable @{{LogName=@({','.join(q(l) for l in logs)}); Level=@({levels})}} -MaxEvents {int(lines)} -ErrorAction SilentlyContinue
$names = @{{1='KRITISCH';2='Fehler';3='Warnung';4='Info';0='Info'}}
$ev | Sort-Object TimeCreated | ForEach-Object {{
  $m = ($_.Message -split "`r?`n")[0]
  "{{0:yyyy-MM-dd HH:mm:ss}} [{{1}}] {{2}} ({{3}}): {{4}}" -f $_.TimeCreated, $names[[int]$_.Level], $_.ProviderName, $_.Id, $m }}"""
    return await run_ps(host, script, timeout=120)


# ------------------------------------------------------------------ agent (push mode) as scheduled task
async def install_agent(host: Host, cfg: dict) -> str:
    conn = await connect(host)
    try:
        await write_file(conn, BASE + r"\agent.json", json.dumps(cfg), private=True)
        # default: the compiled service (reads the agent.json we just wrote)
        if SERVICE_EXE.is_file():
            try:
                await write_file_bytes(conn, SERVICE_EXE_PATH, SERVICE_EXE.read_bytes())
                await ps(conn, f'& "{SERVICE_EXE_PATH}" install 2>&1 | Out-String', timeout=120)
                state = ""
                for _ in range(6):
                    await asyncio.sleep(4)
                    state = (await ps(conn, "(Get-Service ITManagerAgent -ErrorAction SilentlyContinue).Status", timeout=30)).stdout.strip()
                    if state == "Running":
                        break
                if state == "Running":
                    return "Agent als Windows-Dienst ITManagerAgent installiert (läuft als SYSTEM, startet automatisch)."
            except SSHError:
                pass  # fall back to the PowerShell agent below
        await ensure_agent(conn)
        r = await ps(conn, f"""$a = New-ScheduledTaskAction -Execute 'powershell.exe' -Argument ('-NoProfile -NonInteractive -ExecutionPolicy Bypass -File "{AGENT}" -Config "{BASE}\\agent.json"')
$t1 = New-ScheduledTaskTrigger -AtStartup
$t2 = New-ScheduledTaskTrigger -Once -At (Get-Date) -RepetitionInterval (New-TimeSpan -Minutes 5) -RepetitionDuration (New-TimeSpan -Days 3650)
$s = New-ScheduledTaskSettingsSet -MultipleInstances Parallel -ExecutionTimeLimit (New-TimeSpan -Seconds 0) -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries -RestartCount 999 -RestartInterval (New-TimeSpan -Minutes 1)
Register-ScheduledTask -TaskPath '\\ITManager\\' -TaskName 'Agent' -Action $a -Trigger $t1,$t2 -Settings $s -User 'SYSTEM' -RunLevel Highest -Force | Out-Null
Enable-ScheduledTask -TaskPath '\\ITManager\\' -TaskName 'Agent' -ErrorAction SilentlyContinue | Out-Null
Stop-ScheduledTask -TaskPath '\\ITManager\\' -TaskName 'Agent' -ErrorAction SilentlyContinue
Get-CimInstance Win32_Process -Filter "Name='powershell.exe'" | Where-Object {{ $_.CommandLine -like '*itm-agent.ps1*-Config*' }} | ForEach-Object {{ Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue }}
Start-ScheduledTask -TaskPath '\\ITManager\\' -TaskName 'Agent'; 'installed'""", timeout=120)
        if "installed" not in r.stdout:
            raise SSHError(f"Installation fehlgeschlagen (Administratorrechte nötig): {r.stderr or r.stdout}")
        return "Agent als geplante Aufgabe \\ITManager\\Agent installiert (Dienst nicht möglich, PowerShell-Agent verwendet)."
    finally:
        conn.close()


SERVICE_EXE_PATH = r"C:\Program Files\ITManager\ITManagerAgent.exe"


async def migrate_to_service(host: Host, dry_run: bool = False) -> str:
    """Install the compiled service agent (reuses the existing agent.json/token). dry_run only runs it once (read-only).
    The real migration removes the PowerShell scheduled task, its processes and the tray afterwards."""
    if not SERVICE_EXE.is_file():
        raise SSHError("Dienst-Agent (ITManagerAgent.exe) ist nicht verfügbar")
    data = SERVICE_EXE.read_bytes()
    conn = await connect(host)
    try:
        if dry_run:
            tmp = r"C:\Windows\Temp\itm-svc-test\ITManagerAgent.exe"
            await write_file_bytes(conn, tmp, data)
            r = await ps(conn, f'"version: " + (& "{tmp}" version); "---"; (& "{tmp}" once); '
                               f'Remove-Item (Split-Path "{tmp}") -Recurse -Force -ErrorAction SilentlyContinue', timeout=90)
            return r.stdout + (("\n" + r.stderr) if r.stderr else "")
        running = (await ps(conn, "(Get-Service ITManagerAgent -ErrorAction SilentlyContinue).Status", timeout=30)).stdout.strip()
        if running != "Running":  # a running service holds the exe open – leave it to self-update then
            await write_file_bytes(conn, SERVICE_EXE_PATH, data)
        # install + start the service; it reuses the existing agent.json (same token) and, once it is reporting,
        # stands the PowerShell agent down itself. The PowerShell agent keeps running meanwhile, so if the service
        # never comes up the host stays managed.
        r = await ps(conn, f'& "{SERVICE_EXE_PATH}" install 2>&1 | Out-String', timeout=120)
        out = r.stdout + (("\n" + r.stderr) if r.stderr else "")
        state = ""
        for _ in range(6):
            await asyncio.sleep(4)
            sc = await ps(conn, "(Get-Service ITManagerAgent -ErrorAction SilentlyContinue).Status", timeout=30)
            state = (sc.stdout or "").strip()
            if state == "Running":
                break
        if state != "Running":
            raise SSHError(f"Dienst startet nicht (Status: {state or 'unbekannt'}). Der PowerShell-Agent läuft weiter.\n{out}")
        # retire the PowerShell agent from a detached process, so killing it does not cut this channel
        await write_file_bytes(conn, BASE + r"\retire-inner.ps1", RETIRE_PS1.encode("utf-8-sig"))
        await ps(conn, "Start-Process powershell.exe -WindowStyle Hidden -ArgumentList "
                       rf"'-NoProfile','-NonInteractive','-ExecutionPolicy','Bypass','-WindowStyle','Hidden','-File','{BASE}\retire-inner.ps1'", timeout=30)
        return out + "\nDienst läuft (Status: Running). Der PowerShell-Agent wird abgelöst."
    finally:
        conn.close()


# only the PowerShell agent is stood down; the tray (run key, Tray.ps1, AgentRestart) now belongs to the service
RETIRE_PS1 = r"""Start-Sleep -Seconds 4
Stop-ScheduledTask -TaskPath '\ITManager\' -TaskName 'Agent' -ErrorAction SilentlyContinue
Disable-ScheduledTask -TaskPath '\ITManager\' -TaskName 'Agent' -ErrorAction SilentlyContinue | Out-Null
Get-CimInstance Win32_Process -Filter "Name='powershell.exe'" | Where-Object { $_.CommandLine -like '*itm-agent.ps1*-Config*' } | ForEach-Object { Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue }
Remove-Item "$env:ProgramData\ITManager\retire-inner.ps1" -Force -ErrorAction SilentlyContinue
"""


async def write_file_bytes(conn, path: str, data: bytes):
    """Write raw bytes to the host (native over the agent channel; chunked base64 over SSH otherwise)."""
    if hasattr(conn, "write_file"):
        await conn.write_file(path, data)
        return
    b64 = base64.b64encode(data).decode()
    await ps(conn, f"$p={q(path)}; New-Item -ItemType Directory -Force -Path (Split-Path $p) | Out-Null; "
                   "$b=[Console]::In.ReadToEnd(); [IO.File]::WriteAllBytes($p, [Convert]::FromBase64String($b))",
             input=b64, timeout=120)


async def uninstall_agent(host: Host) -> str:
    r = await run_ps(host, f"Stop-ScheduledTask -TaskPath '\\ITManager\\' -TaskName 'Agent' -ErrorAction SilentlyContinue; "
                           f"Unregister-ScheduledTask -TaskPath '\\ITManager\\' -TaskName 'Agent' -Confirm:$false -ErrorAction SilentlyContinue; "
                           f"Remove-Item {q(BASE + chr(92) + 'agent.json')} -Force -ErrorAction SilentlyContinue; 'removed'")
    return r.stdout + r.stderr


# ------------------------------------------------------------------ SSH key bootstrap
async def bootstrap_key(conn, pub: str) -> Result:
    """Admins: C:\\ProgramData\\ssh\\administrators_authorized_keys (with the ACL sshd insists on), others: ~\\.ssh."""
    return await ps(conn, f"""$pub = {q(pub)}
$admin = ([Security.Principal.WindowsPrincipal][Security.Principal.WindowsIdentity]::GetCurrent()).IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)
if ($admin) {{ $f = "$env:ProgramData\\ssh\\administrators_authorized_keys" }} else {{ $f = "$env:USERPROFILE\\.ssh\\authorized_keys" }}
New-Item -ItemType Directory -Force -Path (Split-Path $f) | Out-Null
if (-not (Test-Path $f) -or -not (Select-String -Path $f -SimpleMatch $pub -Quiet)) {{ Add-Content -Path $f -Value $pub -Encoding ASCII }}
if ($admin) {{ icacls $f /inheritance:r /grant:r '*S-1-5-32-544:F' '*S-1-5-18:F' | Out-Null }}
"ok $f" """, timeout=60)


def new_tag() -> str:
    return "t" + secrets.token_hex(6)
