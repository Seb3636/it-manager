import asyncio
import hashlib
import json
import re
import secrets
import shlex
import time as _time
from datetime import datetime, timezone

from fastapi import APIRouter, HTTPException, Request, WebSocket, WebSocketDisconnect
from fastapi.responses import FileResponse, PlainTextResponse
from pydantic import BaseModel
from sqlalchemy import select

from ..config import AGENT_FILE
from ..db import session
from ..models import EnrollToken, Host
from ..security import audit, get_setting
from ..services import agentlink, monitor, tenancy
from ..ws import hub

router = APIRouter(prefix="/api/agent", tags=["agent"])


def agent_version() -> str | None:
    m = re.search(r'^VERSION = "([^"]+)"', AGENT_FILE.read_text(), re.M)
    return m.group(1) if m else None


@router.post("/report")
async def report(request: Request):
    auth = request.headers.get("authorization", "")
    if not auth.startswith("Bearer "):
        raise HTTPException(401)
    th = monitor.token_hash(auth[7:])
    with session() as db:
        host = db.scalar(select(Host).where(Host.agent_token_hash == th))
    if not host:
        raise HTTPException(401, "Unbekannter Agent")
    snap = await request.json()
    await monitor.ingest(host.id, snap, "agent")
    return {"ok": True, "interval": monitor.AGENT_INTERVAL, "agent_version": _latest_for(snap)}


def _latest_for(hello_or_snap: dict) -> str | None:
    """Latest version to offer this agent: the compiled service and the PowerShell agent are separate tracks,
    so a PS1 host is never told to 'update' to the service (migration is a deliberate, per-host action)."""
    if hello_or_snap.get("platform") != "windows":
        return agent_version()
    from ..services import windows
    return windows.service_version() if hello_or_snap.get("agent") == "service" else windows.agent_version()


def _agent_host(request: Request) -> Host:
    auth = request.headers.get("authorization", "")
    th = monitor.token_hash(auth[7:]) if auth.startswith("Bearer ") else None
    with session() as db:
        host = db.scalar(select(Host).where(Host.agent_token_hash == th)) if th else None
        if host:
            db.expunge(host)
    if not host:
        raise HTTPException(401, "Unbekannter Agent")
    return host


@router.get("/help-config")
def help_config(request: Request):
    """Whether the agent should place the "Hilfe" shortcut, and how it is called."""
    from ..services import helpdesk
    _agent_host(request)
    return helpdesk.agent_config()


@router.get("/help-image/{which}")
def help_image(which: str, request: Request):
    """Brand image for the help shortcut/window (icon) or the form header (logo)."""
    from ..routers.branding import BRANDING_DIR
    from ..services import helpdesk
    _agent_host(request)
    name = helpdesk.image(which) if which in helpdesk.IMAGES else None
    if not name or not (BRANDING_DIR / name).is_file():
        raise HTTPException(404, "Kein Bild hinterlegt")
    return FileResponse(BRANDING_DIR / name)


@router.post("/help")
async def help_report(request: Request):
    """Problem report from the user (via the agent's outbox – the user never sees the agent token).

    Akzeptiert JSON (wie bisher) ODER multipart/form-data mit Teil ``data`` (JSON) und optionalem Bild ``image``
    (Screenshot vom „Bildschirm aufnehmen"-Button im Hilfe-Formular)."""
    from ..services import attachments, helpdesk
    host = _agent_host(request)
    image, image_name = None, None
    if request.headers.get("content-type", "").startswith("multipart/form-data"):
        form = await request.form()
        raw = form.get("data")
        try:
            data = json.loads(raw) if raw else {}
        except (ValueError, TypeError):
            raise HTTPException(400, "Ungültige Meldungsdaten")  # noqa: B904
        up = form.get("image")
        if up is not None and hasattr(up, "read"):
            image = await up.read(attachments.MAX_BYTES + 1)
            image_name = getattr(up, "filename", None)
    else:
        data = await request.json()
    if not isinstance(data, dict) or not str(data.get("short") or "").strip():
        raise HTTPException(400, "Kurzbeschreibung fehlt")
    try:
        r = await helpdesk.create(host.id, data)
    except ValueError as e:
        raise HTTPException(429, str(e)) from e
    if image:
        try:
            attachments.save(r.id, image, image_name)
        except ValueError:
            pass  # Screenshot ungültig/zu groß: Ticket trotzdem anlegen
    return {"ok": True, "ticket": r.id}


@router.get("/triggers", response_class=PlainTextResponse)
def triggers(request: Request):
    """Trigger definitions this host's agent should watch locally (event-driven checks, client-side)."""
    from ..services import checks
    host = _agent_host(request)
    if host.approved is False:
        return ""
    return checks.agent_triggers_text(host)


@router.get("/script", response_class=PlainTextResponse)
def script(platform: str = "linux"):
    if platform == "windows":
        from ..services import windows
        return windows.AGENT_PS.read_text()
    return AGENT_FILE.read_text()


@router.get("/win-agent.exe")
def win_agent_exe():
    from ..services import windows
    if not windows.SERVICE_EXE.is_file():
        raise HTTPException(404, "Dienst-Agent nicht verfügbar")
    return FileResponse(windows.SERVICE_EXE, media_type="application/octet-stream", filename="ITManagerAgent.exe")


# ------------------------------------------------------------------ channel, enrollment, installer


_enroll_fails: dict[str, list[float]] = {}


@router.websocket("/ws")
async def channel(ws: WebSocket):
    auth = ws.headers.get("authorization", "")
    th = monitor.token_hash(auth[7:]) if auth.startswith("Bearer ") else None
    with session() as db:
        host = db.scalar(select(Host).where(Host.agent_token_hash == th)) if th else None
        hid = host.id if host else None
    if not hid:
        await ws.close(code=4401)
        return
    await ws.accept()
    link = None
    try:
        hello = json.loads(await asyncio.wait_for(ws.receive_text(), 20))
        if hello.get("t") != "hello":
            await ws.close(code=4400)
            return
        old = agentlink.links.get(hid)
        if old:
            old.shutdown()
        link = agentlink.AgentLink(hid, ws, hello.get("version"), bool(hello.get("allow_commands", True)))
        agentlink.links[hid] = link
        with session() as db:
            h = db.get(Host, hid)
            if hello.get("version"):
                h.agent_version = hello["version"]
            db.commit()
            hub.publish("host", monitor.host_summary(h))
        await link.send(t="welcome", interval=monitor.AGENT_INTERVAL, agent_version=_latest_for(hello))
        if hello.get("platform") in ("windows", "linux"):  # beide können ein GUI-„Problem melden"-Formular zeigen
            from ..services import helpdesk
            await link.send(t="help_config", **helpdesk.agent_config())
        await link.send(t="triggers_changed")  # the agent fetches /api/agent/triggers
        from ..services import notices as _notices
        await _notices.push_pending(hid)  # re-deliver unacknowledged user messages

        async def keepalive():  # lets agents detect dead connections (Windows' ClientWebSocket hides protocol pings)
            while not link.closed:
                await asyncio.sleep(30)
                try:
                    await link.send(t="keepalive")
                except Exception:  # noqa: BLE001
                    return
        ka = asyncio.create_task(keepalive())
        while True:
            m = json.loads(await ws.receive_text())
            if m.get("t") == "report":
                await monitor.ingest(hid, m.get("data") or {}, "agent")
            elif m.get("t") == "help":  # problem report from the "Hilfe" shortcut, forwarded by the agent
                from ..services import helpdesk
                ref = str(m.get("ref") or "")[:64]
                try:
                    r = await helpdesk.create(hid, m.get("data") if isinstance(m.get("data"), dict) else {})
                    await link.send(t="help_ack", ref=ref, ok=True, ticket=r.id)
                except Exception as e:  # noqa: BLE001
                    await link.send(t="help_ack", ref=ref, ok=False, error=str(e)[:200])
            elif m.get("t") == "event":  # a trigger check fired on the client
                from ..services import checks as _checks
                ref = str(m.get("ref") or "")[:64]
                try:
                    res = await _checks.record_event(hid, m)
                    await link.send(t="event_ack", ref=ref, ok=bool(res.get("ok")), error=res.get("error"))
                except Exception as e:  # noqa: BLE001
                    await link.send(t="event_ack", ref=ref, ok=False, error=str(e)[:200])
            elif m.get("t") == "notice_ack":  # user saw / acknowledged a pushed message
                from ..services import notices as _notices
                try:
                    await _notices.record_ack(hid, m)
                except Exception:  # noqa: BLE001
                    pass
            else:
                link.dispatch(m)
    except (WebSocketDisconnect, asyncio.TimeoutError, RuntimeError, json.JSONDecodeError):
        pass
    finally:
        if link:
            for t in [x for x in (locals().get("ka"),) if x]:
                t.cancel()
            link.shutdown()
            if agentlink.links.get(hid) is link:
                del agentlink.links[hid]
            with session() as db:
                h = db.get(Host, hid)
                if h:
                    hub.publish("host", monitor.host_summary(h))


class EnrollIn(BaseModel):
    token: str
    hostname: str
    fqdn: str | None = None
    machine_id: str | None = None
    platform: str = "linux"
    os: str | None = None
    ip: str | None = None
    version: str | None = None


def _hash(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


@router.post("/enroll")
def enroll(data: EnrollIn, request: Request):
    ip = request.client.host if request.client else "?"
    now_ts = _time.time()
    recent = [t for t in _enroll_fails.get(ip, []) if now_ts - t < 900]
    _enroll_fails[ip] = recent
    if len(recent) >= 10:
        raise HTTPException(429, "Zu viele fehlgeschlagene Versuche – bitte 15 Minuten warten")

    def fail(msg: str):
        _enroll_fails.setdefault(ip, []).append(now_ts)
        audit(f"agent@{ip}", "enroll_failed", data.hostname[:64], detail=msg)
        raise HTTPException(403, msg)

    now = datetime.now(timezone.utc)
    with session() as db:
        tok = db.scalar(select(EnrollToken).where(EnrollToken.token_hash == _hash(data.token.strip())))
        if not tok:
            fail("Unbekanntes Registrierungs-Token")
        if tok.revoked:
            fail("Registrierungs-Token wurde widerrufen")
        if tok.expires <= now:
            fail("Registrierungs-Token ist abgelaufen")
        if tok.uses >= tok.max_uses:
            fail(f"Registrierungs-Token ist aufgebraucht ({tok.max_uses} Gerät(e))")
        name = (data.hostname or "host").strip()[:120]
        host = db.scalar(select(Host).where(Host.machine_id == data.machine_id)) if data.machine_id else None
        reenroll = host is not None
        if not host:
            if db.scalar(select(Host).where(Host.name == name)):
                name = f"{name} ({data.ip or ip})"
            host = Host(name=name, address=data.ip or ip, port=22, tags=list(tok.tags or []), monitor_mode="agent",
                        customer_id=tok.customer_id or tenancy.own_id(),
                        machine_id=data.machine_id or None, description=f"Per Agent registriert von {ip}")
            db.add(host)
        agent_token = secrets.token_urlsafe(32)
        host.agent_token_hash = monitor.token_hash(agent_token)
        host.transport, host.monitor_mode = "agent", "agent"
        host.platform = data.platform if data.platform in ("linux", "windows") else "linux"
        host.monitor_only = bool(tok.monitor_only)
        host.approved = False if tok.require_approval else True
        host.enroll_token_id = tok.id
        host.status = host.status or "unknown"
        tok.uses += 1
        tok.last_used = now
        db.commit()
        out = {"host_id": host.id, "name": host.name, "agent_token": agent_token, "interval": monitor.AGENT_INTERVAL,
               "monitor_only": host.monitor_only, "pending": host.approved is False}
        summary = monitor.host_summary(host)
        tok_name = tok.name
    old = agentlink.links.get(out["host_id"])
    if old:
        old.shutdown()
    audit(f"agent@{ip}", "host_reenrolled" if reenroll else "host_enrolled", out["name"],
          detail=f"Token „{tok_name}“, {data.os or data.platform}, IP {ip}")
    hub.publish("host", summary)
    return out


def _server_url(request: Request) -> str:
    return (get_setting("agent_server_url") or get_setting("public_url") or str(request.base_url)).rstrip("/")


@router.get("/install.ps1", response_class=PlainTextResponse)
def install_ps1(request: Request):
    """Windows installer (PowerShell as administrator):
    & ([scriptblock]::Create((irm <url>/api/agent/install.ps1))) -Token <TOKEN> [-Insecure]"""
    url = _server_url(request)
    return rf"""param([Parameter(Mandatory=$true)][string]$Token, [switch]$Insecure, [switch]$Script)
# IT-Manager agent installer for Windows. Default: the compiled service agent. Falls back to the PowerShell agent
# if the service does not come up, or install it directly with -Script.
$ErrorActionPreference = 'Stop'
$ProgressPreference = 'SilentlyContinue'
$Url = '{url}'
$admin = ([Security.Principal.WindowsPrincipal][Security.Principal.WindowsIdentity]::GetCurrent()).IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)
if (-not $admin) {{ Write-Host 'Bitte PowerShell als Administrator ausführen' -ForegroundColor Red; return }}
[Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12
if ($Insecure) {{ [Net.ServicePointManager]::ServerCertificateValidationCallback = {{ $true }} }}
$Base = Join-Path $env:ProgramData 'ITManager'
New-Item -ItemType Directory -Force -Path $Base | Out-Null

function Install-ScriptAgent {{
  $agent = Join-Path $Base 'itm-agent.ps1'
  $code = (Invoke-WebRequest -Uri "$Url/api/agent/script?platform=windows" -UseBasicParsing).Content
  if ($code -notmatch '\$VERSION = "') {{ Write-Host 'Agent konnte nicht geladen werden' -ForegroundColor Red; return $false }}
  [IO.File]::WriteAllText($agent, $code, (New-Object Text.UTF8Encoding $true))
  $cfg = Join-Path $Base 'agent.json'
  if (-not (Test-Path $cfg)) {{
    $a = @('-NoProfile', '-ExecutionPolicy', 'Bypass', '-File', $agent, '-Enroll', $Url, '-Token', $Token)
    if ($Insecure) {{ $a += '-Insecure' }}
    & powershell.exe @a
    if ($LASTEXITCODE -ne 0) {{ return $false }}
  }}
  $act = New-ScheduledTaskAction -Execute 'powershell.exe' -Argument ('-NoProfile -NonInteractive -ExecutionPolicy Bypass -File "' + $agent + '" -Config "' + $cfg + '"')
  $t1 = New-ScheduledTaskTrigger -AtStartup
  $t2 = New-ScheduledTaskTrigger -Once -At (Get-Date) -RepetitionInterval (New-TimeSpan -Minutes 5) -RepetitionDuration (New-TimeSpan -Days 3650)
  $set = New-ScheduledTaskSettingsSet -MultipleInstances Parallel -ExecutionTimeLimit (New-TimeSpan -Seconds 0) -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries -RestartCount 999 -RestartInterval (New-TimeSpan -Minutes 1)
  Register-ScheduledTask -TaskPath '\ITManager\' -TaskName 'Agent' -Action $act -Trigger $t1,$t2 -Settings $set -User 'SYSTEM' -RunLevel Highest -Force | Out-Null
  Enable-ScheduledTask -TaskPath '\ITManager\' -TaskName 'Agent' -ErrorAction SilentlyContinue | Out-Null
  Start-ScheduledTask -TaskPath '\ITManager\' -TaskName 'Agent'
  Write-Host '>>> IT-Manager-Agent (PowerShell) installiert und gestartet' -ForegroundColor Green
  return $true
}}

if ($Script) {{ [void](Install-ScriptAgent); return }}

# default: compiled service agent (enroll writes agent.json and installs+starts the service)
$exe = Join-Path (Join-Path $env:ProgramFiles 'ITManager') 'ITManagerAgent.exe'
New-Item -ItemType Directory -Force -Path (Split-Path $exe) | Out-Null
try {{
  Invoke-WebRequest -Uri "$Url/api/agent/win-agent.exe" -OutFile $exe -UseBasicParsing
  Unblock-File $exe -ErrorAction SilentlyContinue
  $a = @('enroll', $Url, $Token); if ($Insecure) {{ $a += '--insecure' }}
  & $exe @a
}} catch {{ Write-Host "Dienst-Agent: $($_.Exception.Message)" -ForegroundColor Yellow }}
Start-Sleep -Seconds 8
if ((Get-Service ITManagerAgent -ErrorAction SilentlyContinue).Status -eq 'Running') {{
  Write-Host '>>> IT-Manager-Agent als Dienst installiert und gestartet (ITManagerAgent)' -ForegroundColor Green
}} else {{
  Write-Host 'Dienst nicht gestartet – weiche auf den PowerShell-Agent aus' -ForegroundColor Yellow
  [void](Install-ScriptAgent)
}}
"""


@router.get("/install.sh", response_class=PlainTextResponse)
def install_sh(request: Request):
    """Linux installer: curl -fsSL <url>/api/agent/install.sh | sudo sh -s -- <TOKEN> [--insecure]"""
    url = _server_url(request)
    return f"""#!/bin/sh
# IT-Manager agent installer – registers this host with an enrollment token
set -e
URL={shlex.quote(url)}
TOKEN="$1"
INSECURE=""
[ "$2" = "--insecure" ] && INSECURE="--insecure"
if [ -z "$TOKEN" ]; then echo "Aufruf: curl -fsSL $URL/api/agent/install.sh | sudo sh -s -- <TOKEN>" >&2; exit 1; fi
if [ "$(id -u)" -ne 0 ]; then echo "Bitte als root bzw. mit sudo ausführen" >&2; exit 1; fi
if ! command -v python3 >/dev/null 2>&1; then
  echo ">>> installiere python3"
  if command -v apt-get >/dev/null; then apt-get update -qq && DEBIAN_FRONTEND=noninteractive apt-get install -y -qq python3
  elif command -v dnf >/dev/null; then dnf -y -q install python3
  elif command -v apk >/dev/null; then apk add -q python3
  else echo "python3 fehlt – bitte manuell installieren" >&2; exit 1; fi
fi
CURL="curl -fsSL"; [ -n "$INSECURE" ] && CURL="curl -kfsSL"
$CURL "$URL/api/agent/script" -o /usr/local/bin/itm-agent.py.new
python3 -c "import ast,sys; ast.parse(open('/usr/local/bin/itm-agent.py.new').read())"
mv /usr/local/bin/itm-agent.py.new /usr/local/bin/itm-agent.py
chmod 755 /usr/local/bin/itm-agent.py
python3 /usr/local/bin/itm-agent.py --enroll "$URL" "$TOKEN" $INSECURE
chmod 600 /etc/itm-agent.conf
cat > /etc/systemd/system/itm-agent.service <<'ITM_UNIT_EOF'
{monitor.UNIT}ITM_UNIT_EOF
systemctl daemon-reload
systemctl enable itm-agent >/dev/null 2>&1
systemctl restart itm-agent
echo ">>> IT-Manager-Agent installiert und gestartet"
"""
