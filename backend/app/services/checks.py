"""User-defined host checks.

Types running on the host via SSH: command (Nagios-compatible), service (systemd), process, file (age).
Types running from the IT-Manager server: http, tcp.
Status: ok | warn | crit | unknown. Numeric values can be judged by warn/crit thresholds.
"""
import asyncio
import logging
import re
import shlex
import ssl
import time
from datetime import datetime, timedelta, timezone

import httpx
from sqlalchemy import delete, func, select

from ..config import METRIC_RETENTION_DAYS
from ..db import session
from ..models import CheckMetric, CheckResult, Host, HostCheck, TriggerEvent
from ..sshutil import SSHError, connect, run
from ..ws import hub

log = logging.getLogger("itm.checks")

TYPES = {
    "command": "Befehl / Skript (Nagios-kompatibel)",
    "service": "systemd-Dienst läuft",
    "process": "Prozess läuft",
    "file": "Datei vorhanden / Alter",
    "http": "HTTP(S)-Abruf",
    "tcp": "TCP-Port erreichbar",
    "trigger": "Trigger auf dem Client (Ereignis meldet sich selbst)",
}
SSH_TYPES = {"command", "service", "process", "file"}
# trigger sources the agent can watch directly on the client (event-driven, no polling from the server)
TRIGGER_SOURCES = {
    "winevent": "Windows-Ereignisprotokoll",  # Windows only
    "journal": "systemd-Journal (journald)",   # Linux only
    "logfile": "Zeile in einer Logdatei",      # both
}
TRIGGER_WIN = {"winevent", "logfile"}
TRIGGER_LINUX = {"journal", "logfile"}
RANK = {"ok": 0, "unknown": 1, "warn": 2, "crit": 3}
_running: set[tuple[int, int]] = set()
_sem = asyncio.Semaphore(8)


def applies(check: HostCheck, host: Host) -> bool:
    if not check.host_ids and not check.tags:
        return True
    return host.id in (check.host_ids or []) or bool(set(check.tags or []) & set(host.tags or []))


def _fill(text: str, host: Host) -> str:
    return (text or "").replace("{address}", host.address).replace("{name}", host.name)


def _threshold(check: HostCheck, value: float | None) -> str:
    if value is None:
        return "ok"
    bad = (lambda v, t: v > t) if check.compare != "lt" else (lambda v, t: v < t)
    if check.crit is not None and bad(value, check.crit):
        return "crit"
    if check.warn is not None and bad(value, check.warn):
        return "warn"
    return "ok"


def _worst(*states: str) -> str:
    return max(states, key=lambda s: RANK[s])


_NUM = re.compile(r"-?\d+(?:[.,]\d+)?")


def _extract_value(check: HostCheck, out: str) -> float | None:
    cfg = check.config or {}
    if cfg.get("value_regex"):
        m = re.search(cfg["value_regex"], out, re.M)
        if not m:
            return None
        s = m.group(1) if m.groups() else m.group(0)
    else:
        # Nagios perfdata "text | label=12.5ms;..." – first value; else output that is just a number
        if "|" in out:
            m = re.search(r"=\s*(-?\d+(?:[.,]\d+)?)", out.split("|", 1)[1])
            s = m.group(1) if m else None
        else:
            s = out.strip() if _NUM.fullmatch(out.strip() or "x") else None
    if s is None:
        return None
    try:
        return float(s.replace(",", "."))
    except ValueError:
        return None


def _ssh_command(check: HostCheck, host: Host) -> str:
    cfg = check.config or {}
    if check.type == "command":
        cmd = _fill(cfg.get("command", ""), host)
        if cmd.startswith("#!"):
            # whole script with shebang: run it with that interpreter (the remote shell is sh/dash, not bash)
            parts = cmd.splitlines()[0][2:].split()
            if parts and parts[0].endswith("/env") and len(parts) > 1:
                parts = parts[1:]
            if parts:
                return f"{' '.join(shlex.quote(p) for p in parts)} -c {shlex.quote(cmd)}"
        return cmd
    if check.type == "service":
        return f"systemctl is-active {shlex.quote(cfg.get('unit', ''))} 2>&1"
    if check.type == "process":
        pat = shlex.quote(cfg.get("pattern", ""))
        if cfg.get("match") != "cmdline":
            return f"pgrep -c -x -- {pat} 2>/dev/null; true"
        # the wrapper shells (ssh/sudo) contain the pattern in their command line too – skip them via a marker
        return (f"pgrep -f -- {pat} 2>/dev/null | while read p; do grep -qa itm-check-self /proc/$p/cmdline 2>/dev/null "
                f"|| echo $p; done | wc -l  # itm-check-self")
    if check.type == "file":
        p = shlex.quote(_fill(cfg.get("path", ""), host))
        return f'if [ -e {p} ]; then echo $(( $(date +%s) - $(stat -c %Y {p}) )); else echo MISSING; fi'
    raise ValueError(check.type)


def _windows_script(check: HostCheck, host: Host) -> str:
    """PowerShell equivalents; output is shaped like the Linux commands so _judge_ssh works for both."""
    from .windows import q
    cfg = check.config or {}
    if check.type == "command":
        return _fill(cfg.get("command", ""), host) + "\nexit $LASTEXITCODE"
    if check.type == "service":
        return (f"$s = Get-Service -Name {q(cfg.get('unit', ''))} -ErrorAction SilentlyContinue; "
                "if (-not $s) { 'unknown' } elseif ($s.Status -eq 'Running') { 'active' } "
                "elseif ($s.Status -match 'Pending') { 'activating' } else { 'inactive' }")
    if check.type == "process":
        pat = cfg.get("pattern", "")
        if cfg.get("match") == "cmdline":
            return (f"@(Get-CimInstance Win32_Process | Where-Object {{ $_.ProcessId -ne $PID -and "
                    f"$_.CommandLine -like ('*' + {q(pat)} + '*') }}).Count")
        return f"@(Get-Process -Name {q(pat.removesuffix('.exe'))} -ErrorAction SilentlyContinue).Count"
    if check.type == "file":
        p = q(_fill(cfg.get("path", ""), host))
        return (f"if (Test-Path -LiteralPath {p}) {{ [int64]((Get-Date) - (Get-Item -LiteralPath {p}).LastWriteTime).TotalSeconds }} "
                "else { 'MISSING' }")
    raise ValueError(check.type)


def _judge_ssh(check: HostCheck, r) -> tuple[str, float | None, str]:
    cfg = check.config or {}
    out = (r.stdout or "").strip()
    err = (r.stderr or "").strip()
    if r.exit_status == 124 and not out:
        return "unknown", None, err or "Timeout"
    if check.type == "command":
        value = _extract_value(check, out)
        mode = cfg.get("exit_mode", "nagios")
        if mode == "nagios":
            st = {0: "ok", 1: "warn", 2: "crit"}.get(r.exit_status, "unknown")
        elif mode == "zero_ok":
            st = "ok" if r.exit_status == 0 else "crit"
        else:
            st = "ok"
        text = (out.split("|", 1)[0].strip() if "|" in out else out) or err
        if value is None and (check.warn is not None or check.crit is not None):
            text = f"{text}\n– kein Messwert erkannt, Schwellwerte nicht geprüft (Wert per Regex oder Perfdata ausgeben)"
        return _worst(st, _threshold(check, value)), value, text
    if check.type == "service":
        state = out.splitlines()[-1] if out else "unbekannt"
        if state not in ("active", "inactive", "failed", "activating", "deactivating", "reloading", "unknown"):
            return "unknown", None, f"{cfg.get('unit')}: {state}"  # e.g. no systemd on this system
        st = "ok" if state == "active" else ("warn" if state in ("activating", "reloading") else "crit")
        return st, None, f"{cfg.get('unit')}: {state}"
    if check.type == "process":
        try:
            n = int(out.splitlines()[0])
        except (ValueError, IndexError):
            return "unknown", None, out or err or "pgrep nicht verfügbar"
        minimum = int(cfg.get("min_count") or 1)
        st = "ok" if n >= minimum else "crit"
        return _worst(st, _threshold(check, n)), float(n), f"{n} Prozess(e) passend zu „{cfg.get('pattern')}“"
    if check.type == "file":
        if out == "MISSING":
            return "crit", None, f"{cfg.get('path')} fehlt"
        try:
            age_min = round(int(out) / 60, 1)
        except ValueError:
            return "unknown", None, out or err
        return _threshold(check, age_min), age_min, f"zuletzt geändert vor {_age_text(age_min)}"
    return "unknown", None, "unbekannter Typ"


def _age_text(minutes: float) -> str:
    if minutes < 90:
        return f"{minutes:g} min"
    if minutes < 48 * 60:
        return f"{minutes / 60:.1f} h"
    return f"{minutes / 1440:.1f} Tagen"


async def _run_http(check: HostCheck, host: Host) -> tuple[str, float | None, str]:
    cfg = check.config or {}
    url = _fill(cfg.get("url") or "https://{address}/", host)
    start = time.monotonic()
    try:
        async with httpx.AsyncClient(verify=cfg.get("verify_tls", True), timeout=check.timeout,
                                     follow_redirects=cfg.get("follow_redirects", True)) as c:
            r = await c.get(url)
    except (httpx.HTTPError, ssl.SSLError) as e:
        return "crit", None, f"{url}: {e.__class__.__name__}: {e}"[:500]
    ms = round((time.monotonic() - start) * 1000, 1)
    expected = str(cfg.get("expect_status") or "").strip()
    ok_status = (str(r.status_code) in [s.strip() for s in expected.split(",")]) if expected else r.status_code < 400
    st = "ok" if ok_status else "crit"
    text = f"HTTP {r.status_code} in {ms:g} ms"
    kw = cfg.get("keyword")
    if kw and kw not in r.text:
        st, text = "crit", text + f" – „{kw}“ nicht gefunden"
    return _worst(st, _threshold(check, ms)), ms, text


async def _run_tcp(check: HostCheck, host: Host) -> tuple[str, float | None, str]:
    cfg = check.config or {}
    target = _fill(cfg.get("host") or "{address}", host)
    port = int(cfg.get("port") or 0)
    start = time.monotonic()
    try:
        _, w = await asyncio.wait_for(asyncio.open_connection(target, port), check.timeout)
        w.close()
    except (OSError, asyncio.TimeoutError) as e:
        return "crit", None, f"{target}:{port} nicht erreichbar ({e.__class__.__name__})"
    ms = round((time.monotonic() - start) * 1000, 1)
    return _threshold(check, ms), ms, f"{target}:{port} offen ({ms:g} ms)"


async def execute(check: HostCheck, host: Host, conn=None) -> dict:
    """Run one check on one host; returns {status, value, output, duration_ms}."""
    start = time.monotonic()
    try:
        if check.type in SSH_TYPES:
            if not host.credential and (host.transport or "ssh") != "agent":
                st, val, out = "unknown", None, "Keine SSH-Zugangsdaten am Host hinterlegt"
            elif (host.platform or "linux") == "windows":
                from .windows import ps, run_ps
                script = _windows_script(check, host)
                r = await (ps(conn, script, timeout=check.timeout) if conn else run_ps(host, script, timeout=check.timeout))
                st, val, out = _judge_ssh(check, r)
            else:
                r = await run(host, _ssh_command(check, host), sudo=check.sudo, timeout=check.timeout, conn=conn)
                st, val, out = _judge_ssh(check, r)
        elif check.type == "http":
            st, val, out = await _run_http(check, host)
        elif check.type == "tcp":
            st, val, out = await _run_tcp(check, host)
        else:
            st, val, out = "unknown", None, f"Unbekannter Typ {check.type}"
    except (SSHError, OSError, asyncio.TimeoutError) as e:
        st, val, out = "unknown", None, f"Verbindung fehlgeschlagen: {e}"
    except Exception as e:  # noqa: BLE001
        log.exception("Check %s auf %s", check.name, host.name)
        st, val, out = "unknown", None, f"{e.__class__.__name__}: {e}"
    return {"status": st, "value": val, "output": (out or "")[:4000],
            "duration_ms": int((time.monotonic() - start) * 1000)}


def _store(check: HostCheck, host: Host, res: dict) -> dict:
    now = datetime.now(timezone.utc)
    with session() as db:
        cr = db.scalar(select(CheckResult).where(CheckResult.check_id == check.id, CheckResult.host_id == host.id))
        if not cr:
            cr = CheckResult(check_id=check.id, host_id=host.id, since=now)
            db.add(cr)
        elif cr.status != res["status"]:
            cr.since = now
        cr.status, cr.value, cr.output, cr.duration_ms, cr.ts = (res["status"], res["value"], res["output"],
                                                                res["duration_ms"], now)
        db.add(CheckMetric(check_id=check.id, host_id=host.id, ts=now, status=res["status"], value=res["value"]))
        db.commit()
        out = result_dict(cr, check)
    hub.publish("check", {"host_id": host.id, "check_id": check.id, "status": res["status"]})
    return out


def result_dict(cr: CheckResult | None, check: HostCheck) -> dict:
    return {"check_id": check.id, "name": check.name, "type": check.type, "unit": check.unit,
            "warn": check.warn, "crit": check.crit, "compare": check.compare, "pinned": check.pinned,
            "description": check.description, "interval": check.interval,
            "status": cr.status if cr else "pending", "value": cr.value if cr else None,
            "output": cr.output if cr else None, "ts": cr.ts if cr else None, "since": cr.since if cr else None,
            "duration_ms": cr.duration_ms if cr else None}


async def run_on_host(host: Host, checks: list[HostCheck]) -> list[dict]:
    """Run several checks on one host, sharing one SSH connection."""
    results = []
    async with _sem:
        conn = None
        if (host.credential or (host.transport or "ssh") == "agent") and any(c.type in SSH_TYPES for c in checks):
            try:
                conn = await connect(host)
            except Exception as e:  # noqa: BLE001
                for c in checks:
                    if c.type in SSH_TYPES:
                        results.append(_store(c, host, {"status": "unknown", "value": None, "duration_ms": None,
                                                        "output": f"SSH-Verbindung fehlgeschlagen: {e}"}))
                checks = [c for c in checks if c.type not in SSH_TYPES]
        try:
            for c in checks:
                results.append(_store(c, host, await execute(c, host, conn)))
        finally:
            if conn:
                conn.close()
    from .alerts import evaluate_checks
    await evaluate_checks(host.id)
    return results


async def _guarded(host: Host, checks: list[HostCheck]):
    keys = {(c.id, host.id) for c in checks}
    _running.update(keys)
    try:
        await run_on_host(host, checks)
    except Exception:  # noqa: BLE001
        log.exception("Checks auf %s fehlgeschlagen", host.name)
    finally:
        _running.difference_update(keys)


async def run_due():
    now = datetime.now(timezone.utc)
    with session() as db:
        checks = db.scalars(select(HostCheck).where(HostCheck.enabled, HostCheck.type != "trigger")).all()
        if not checks:
            return
        hosts = db.scalars(select(Host)).all()
        last = {(r.check_id, r.host_id): r.ts for r in db.scalars(select(CheckResult)).all()}
        for h in hosts:
            _ = h.credential  # load before the session closes
    due: dict[int, list[HostCheck]] = {}
    by_id = {h.id: h for h in hosts}
    for c in checks:
        for h in hosts:
            if not applies(c, h) or (c.id, h.id) in _running:
                continue
            ts = last.get((c.id, h.id))
            if ts and ts + timedelta(seconds=max(30, c.interval)) > now:
                continue
            # SSH checks on hosts that are known offline: don't hammer them, report unknown
            if c.type in SSH_TYPES and h.status == "offline":
                if not ts or ts + timedelta(seconds=max(300, c.interval)) <= now:
                    _store(c, h, {"status": "unknown", "value": None, "duration_ms": None, "output": "Host offline"})
                continue
            due.setdefault(h.id, []).append(c)
    for hid, cs in due.items():
        asyncio.create_task(_guarded(by_id[hid], cs))


def summary_by_host() -> dict[int, dict]:
    """{host_id: {ok, warn, crit, unknown}} of the latest results of enabled checks."""
    out: dict[int, dict] = {}
    with session() as db:
        rows = db.execute(select(CheckResult.host_id, CheckResult.status)
                          .join(HostCheck, HostCheck.id == CheckResult.check_id).where(HostCheck.enabled)).all()
    for hid, st in rows:
        d = out.setdefault(hid, {"ok": 0, "warn": 0, "crit": 0, "unknown": 0})
        d[st] = d.get(st, 0) + 1
    return out


def prune():
    limit = datetime.now(timezone.utc) - timedelta(days=METRIC_RETENTION_DAYS)
    with session() as db:
        db.execute(delete(CheckMetric).where(CheckMetric.ts < limit))
        db.execute(delete(TriggerEvent).where(TriggerEvent.ts < limit))
        # results of hosts that are no longer in a check's scope
        checks = {c.id: c for c in db.scalars(select(HostCheck)).all()}
        hosts = {h.id: h for h in db.scalars(select(Host)).all()}
        for r in db.scalars(select(CheckResult)).all():
            c, h = checks.get(r.check_id), hosts.get(r.host_id)
            if not c or not h or not applies(c, h):
                db.delete(r)
        db.commit()


# ------------------------------------------------------------------ trigger checks (client-side, event-driven)
# A trigger check runs directly on the client: the agent watches a local source (Windows event log, journald, a log
# file) and reports each matching occurrence over the channel the moment it happens – no polling from the server.
# The server pushes the agent the set of applicable triggers (HTTP GET /api/agent/triggers) and nudges it to refetch
# when something changes. Firings are stored as TriggerEvent and raised as alerts via the "trigger" rule kind.

def _enc(v) -> str:
    """Encode a value for the flat, line-based trigger config the agents read (tab/newline/percent safe)."""
    return (str(v if v is not None else "").replace("%", "%25").replace("\t", "%09")
            .replace("\n", "%0A").replace("\r", "%0D"))


def _trigger_line(check: HostCheck) -> str | None:
    cfg = check.config or {}
    src = cfg.get("source")
    if src not in TRIGGER_SOURCES:
        return None
    f = {"id": check.id, "name": check.name, "src": src,
         "sev": "crit" if cfg.get("severity") == "crit" else "warn",
         "cooldown": int(cfg.get("cooldown") or 0),
         "match": cfg.get("match") or "", "mode": "re" if cfg.get("match_mode") == "re" else "sub"}
    if src == "winevent":
        f["channel"] = cfg.get("channel") or "System"
        f["ids"] = ",".join(str(int(x)) for x in (cfg.get("event_ids") or []) if str(x).strip().lstrip("-").isdigit())
        f["providers"] = ",".join(cfg.get("providers") or [])
        f["levels"] = ",".join(str(x) for x in (cfg.get("levels") or []))
    elif src == "journal":
        f["unit"] = cfg.get("unit") or ""
        f["priority"] = str(cfg.get("priority") if cfg.get("priority") not in (None, "") else "")
    elif src == "logfile":
        f["path"] = cfg.get("path") or ""
    return "\t".join(f"{k}={_enc(v)}" for k, v in f.items())


def agent_triggers_text(host: Host) -> str:
    """The trigger definitions this host's agent should watch (only sources valid for its platform)."""
    valid = TRIGGER_WIN if (host.platform or "linux") == "windows" else TRIGGER_LINUX
    lines = []
    with session() as db:
        for c in db.scalars(select(HostCheck).where(HostCheck.enabled, HostCheck.type == "trigger")).all():
            if (c.config or {}).get("source") in valid and applies(c, host):
                line = _trigger_line(c)
                if line:
                    lines.append(line)
    return "\n".join(lines) + ("\n" if lines else "")


async def push_triggers():
    """Nudge every connected agent to refetch its trigger list (after a trigger check changed)."""
    from . import agentlink
    for link in list(agentlink.links.values()):
        if not link.closed:
            try:
                await link.send(t="triggers_changed")
            except Exception:  # noqa: BLE001 – the agent refetches on its next connect anyway
                pass


async def record_event(host_id: int, data: dict) -> dict:
    """A trigger fired on a client: store the occurrence, update the check result and raise an alert."""
    try:
        cid = int(data.get("check_id"))
    except (TypeError, ValueError):
        return {"ok": False, "error": "check_id fehlt"}
    now = datetime.now(timezone.utc)
    sev = "crit" if data.get("severity") == "crit" else "warn"
    with session() as db:
        check = db.get(HostCheck, cid)
        host = db.get(Host, host_id)
        if not check or not host or check.type != "trigger" or not check.enabled or not applies(check, host):
            return {"ok": False, "error": "Unbekannter oder nicht zutreffender Trigger"}
        title = (str(data.get("title") or check.name).strip() or check.name)[:300]
        detail = (str(data.get("detail") or "").strip() or None)
        if detail:
            detail = detail[:8000]
        cfg = check.config or {}
        # server-side dedup as a safety net (the agent already applies the cooldown)
        cooldown = int(cfg.get("cooldown") or 0)
        if cooldown > 0:
            recent = db.scalar(select(TriggerEvent).where(
                TriggerEvent.check_id == cid, TriggerEvent.host_id == host_id, TriggerEvent.title == title,
                TriggerEvent.ts >= now - timedelta(seconds=cooldown)).order_by(TriggerEvent.ts.desc()))
            if recent:
                return {"ok": True, "deduped": True}
        te = TriggerEvent(check_id=cid, host_id=host_id, ts=now, severity=sev, title=title,
                          detail=detail, source=cfg.get("source"))
        db.add(te)
        db.commit()
        count = db.scalar(select(func.count()).select_from(TriggerEvent).where(
            TriggerEvent.check_id == cid, TriggerEvent.host_id == host_id,
            TriggerEvent.ts >= now - timedelta(hours=24))) or 1
        cr = db.scalar(select(CheckResult).where(CheckResult.check_id == cid, CheckResult.host_id == host_id))
        if not cr:
            cr = CheckResult(check_id=cid, host_id=host_id, since=now)
            db.add(cr)
        status = "crit" if sev == "crit" else "warn"
        if cr.status != status:
            cr.since = now
        cr.status, cr.value, cr.output, cr.duration_ms, cr.ts = status, float(count), title, None, now
        db.add(CheckMetric(check_id=cid, host_id=host_id, ts=now, status=status, value=float(count)))
        db.commit()
        name = check.name
        notify = cfg.get("notify") is not False  # "nur protokollieren": no alert, no mail
        te_id, hname = te.id, host.name
    if notify:
        from .alerts import fire_trigger
        await fire_trigger(host_id, cid, name, hname, sev, title, detail, te_id)
    hub.publish("check", {"host_id": host_id, "check_id": cid, "status": status})
    log.info("Trigger „%s“ auf Host %s ausgelöst: %s", name, host_id, title)
    return {"ok": True, "id": te_id}


async def cool_triggers():
    """Let trigger check results fall back to OK and silently resolve their alerts once the auto-resolve window passed."""
    now = datetime.now(timezone.utc)
    cooled: list[int] = []
    with session() as db:
        checks = {c.id: c for c in db.scalars(select(HostCheck).where(HostCheck.type == "trigger")).all()}
        if not checks:
            return
        rows = db.scalars(select(CheckResult).where(CheckResult.check_id.in_(list(checks.keys())),
                                                    CheckResult.status != "ok")).all()
        for cr in rows:
            chk = checks.get(cr.check_id)
            ar = (chk.config or {}).get("auto_resolve") if chk else None
            window = int(ar) if str(ar).strip() not in ("", "None") else 900
            if window <= 0:  # 0 = stays until acknowledged; never auto-cools
                continue
            last = cr.ts.replace(tzinfo=timezone.utc) if cr.ts and cr.ts.tzinfo is None else cr.ts
            if last and (now - last).total_seconds() >= window:
                cr.status, cr.since, cr.value, cr.output = "ok", now, 0.0, "seit dem letzten Auslösen Ruhe"
                cooled.append(cr.host_id)
        db.commit()
    from .alerts import cool_trigger_alerts
    await cool_trigger_alerts()
    for hid in set(cooled):
        hub.publish("check", {"host_id": hid, "check_id": 0, "status": "ok"})
