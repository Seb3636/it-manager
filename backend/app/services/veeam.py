"""Veeam backup status on Windows hosts: detection + read-only collection of job/session results.

Built on the same pattern as hyperv.py: the server runs PowerShell over the host's existing channel
(agent or SSH, via windows.run_ps), stores the result in Host.veeam (the agent snapshot is replaced on every
report, so it cannot hold it). Read-only – no job is started or changed from here.

Two products are detected automatically:
  * Veeam Backup & Replication (B&R server)  – service VeeamBackupSvc, module Veeam.Backup.PowerShell
  * Veeam Agent for Microsoft Windows (endpoint) – service Veeam.EndPoint.Service, module Veeam.Agent.PowerShell,
    with a Windows event-log fallback for the free agent that ships no PowerShell module.

NOTE: the exact cmdlet fields and the free-agent event-log heuristic are best-effort and are meant to be
verified against a real Veeam machine; every branch is wrapped so a missing module/log degrades to an "error"
string instead of throwing.
"""
import asyncio
import json
import logging
from datetime import datetime, timezone

from ..db import session
from ..models import Host
from . import windows

log = logging.getLogger("itm.veeam")
INTERVAL = 300        # seconds between collections (backup status changes slowly; keep load on hosts low)
DETECT_EVERY = 6 * 3600  # re-check whether Veeam is (still) installed
_busy: set[int] = set()

DETECT = r"""
$ErrorActionPreference = 'SilentlyContinue'
$vbr = Get-Service -Name VeeamBackupSvc -ErrorAction SilentlyContinue
$agent = Get-Service -Name 'Veeam.EndPoint.Service','VeeamEndpointBackupSvc' -ErrorAction SilentlyContinue | Select-Object -First 1
$product = $null
if ($vbr) { $product = 'vbr' } elseif ($agent) { $product = 'agent' }
@{ installed = [bool]$product; product = $product
   running = $(if ($vbr) { $vbr.Status -eq 'Running' } elseif ($agent) { $agent.Status -eq 'Running' } else { $false }) } | ConvertTo-Json -Compress
"""

# --- Veeam Backup & Replication (server) --------------------------------------------------------------------------
# The B&R module (v12.3+) requires PowerShell 7; the agent runs Windows PowerShell 5.1. So the actual collection runs
# as a here-string that re-launches itself through pwsh.exe when the current shell is < 7.
_VBR_BODY = r"""
$ErrorActionPreference = 'Stop'
function D($t) { if ($t) { try { $t.ToUniversalTime().ToString('o') } catch { $null } } else { $null } }
# geplante Daily/Weekly-Ausführung: nächster (dir='next') bzw. letzter fälliger (dir='prev') Zeitpunkt, lokal
function DailyOccur($od, $dir) {
  if (-not $od -or -not $od.Enabled) { return $null }
  $t = $null; try { $t = $od.TimeLocal.TimeOfDay } catch { return $null }
  if ($t -eq $null) { return $null }
  $kind = "$($od.Kind)"
  if ($kind -eq 'SelectedDays') { $days = @($od.DaysSrv | ForEach-Object { [int][DayOfWeek]"$_" }) }
  elseif ($kind -eq 'WeekDays' -or $kind -eq 'WorkDays') { $days = @(1,2,3,4,5) }
  else { $days = @(0,1,2,3,4,5,6) }
  if (-not $days.Count) { $days = @(0,1,2,3,4,5,6) }
  $now = Get-Date
  foreach ($i in 0..21) {
    $off = if ($dir -eq 'prev') { -$i } else { $i }
    $d = $now.Date.AddDays($off).Add($t)
    if (([int]$d.DayOfWeek) -in $days) {
      if ($dir -eq 'prev' -and $d -le $now) { return $d }
      if ($dir -ne 'prev' -and $d -gt $now) { return $d }
    }
  }
  return $null
}
$jobs = @(); $err = $null; $loaded = $false; $impErr = $null
try { Import-Module Veeam.Backup.PowerShell -ErrorAction Stop; $loaded = $true } catch { $impErr = $_.Exception.Message }
if (-not $loaded) { try { Add-PSSnapin VeeamPSSnapin -ErrorAction Stop; $loaded = $true } catch {} }
if (-not $loaded) { $err = "Veeam PowerShell nicht ladbar: $impErr" }
if (-not $err) {
  try {
    foreach ($j in @(Get-VBRJob -ErrorAction SilentlyContinue)) {
      $s = $null; try { $s = $j.FindLastSession() } catch {}
      $so = $null; try { $so = $j.ScheduleOptions } catch {}
      $afterJob = $false;    try { $afterJob   = [bool]$so.OptionsScheduleAfterJob.IsEnabled } catch {}
      $continuous = $false;  try { $continuous = [bool]$so.OptionsContinuous.Enabled } catch {}
      $schedEnabled = $false; try { $schedEnabled = [bool]$j.IsScheduleEnabled } catch {}
      # geplanten Lauf nur für Zeitpläne, die wir sicher berechnen können (Daily/Weekly). Kontinuierlich,
      # „nach anderem Job“, deaktiviert, monatlich/periodisch -> kein Zeitpunkt -> next/prev bleibt null.
      $next = $null; $prev = $null; $schedDesc = $null
      if ($afterJob) { $schedDesc = 'nach anderem Job' }
      elseif ($continuous) { $schedDesc = 'kontinuierlich' }
      elseif ($so.OptionsDaily.Enabled) {
        $next = DailyOccur $so.OptionsDaily 'next'
        $prev = DailyOccur $so.OptionsDaily 'prev'
        $hhmm = $null; try { $hhmm = $so.OptionsDaily.TimeLocal.ToString('HH:mm') } catch {}
        $k = "$($so.OptionsDaily.Kind)"
        if ($k -eq 'SelectedDays') { $schedDesc = 'wöchentlich ' + ((@($so.OptionsDaily.DaysSrv) | ForEach-Object { "$_".Substring(0,2) }) -join ',') + " $hhmm" }
        elseif ($k -eq 'WeekDays' -or $k -eq 'WorkDays') { $schedDesc = "werktags $hhmm" }
        else { $schedDesc = "täglich $hhmm" }
      }
      elseif ($so.OptionsMonthly.Enabled) { $schedDesc = 'monatlich' }
      elseif ($so.OptionsPeriodically.Enabled) { $schedDesc = 'periodisch' }
      $jobs += @{ name = $j.Name; type = "$($j.JobType)"
        last_result = $(if ($s) { "$($s.Result)" } else { $null })
        last_state  = $(if ($s) { "$($s.State)" } else { $null })
        last_start  = D $(if ($s) { $s.CreationTime })
        last_end    = D $(if ($s) { $s.EndTime })
        next_run    = D $next
        prev_run    = D $prev
        schedule    = $schedDesc
        after_job   = $afterJob
        continuous  = $continuous
        enabled     = $schedEnabled }
    }
  } catch { if (-not $err) { $err = $_.Exception.Message } }
  # agent jobs managed by this B&R server
  try {
    foreach ($j in @(Get-VBRComputerBackupJob -ErrorAction SilentlyContinue)) {
      $ls = @(Get-VBRComputerBackupJobSession -Name $j.Name -ErrorAction SilentlyContinue | Sort-Object CreationTime -Descending)[0]
      $jobs += @{ name = $j.Name; type = 'AgentJob'
        last_result = $(if ($ls) { "$($ls.Result)" } else { $null })
        last_state  = $(if ($ls) { "$($ls.State)" } else { $null })
        last_start  = D $(if ($ls) { $ls.CreationTime })
        last_end    = D $(if ($ls) { $ls.EndTime })
        next_run = $null; prev_run = $null; schedule = $null; after_job = $false; continuous = $false; enabled = $true }
    }
  } catch {}
}
@{ product = 'vbr'; jobs = @($jobs); error = $err } | ConvertTo-Json -Depth 6 -Compress
"""

COLLECT_VBR = "$inner = @'\n" + _VBR_BODY + "\n'@\n" + r"""
if ($PSVersionTable.PSVersion.Major -ge 7) {
  Invoke-Expression $inner
} else {
  $pwsh = (Get-Command pwsh.exe -ErrorAction SilentlyContinue | Select-Object -First 1).Source
  if (-not $pwsh) { $pwsh = @("$env:ProgramW6432\PowerShell\7\pwsh.exe", "$env:ProgramFiles\PowerShell\7\pwsh.exe") | Where-Object { Test-Path $_ } | Select-Object -First 1 }
  if ($pwsh) {
    $enc = [Convert]::ToBase64String([Text.Encoding]::Unicode.GetBytes($inner))
    & $pwsh -NoProfile -NonInteractive -EncodedCommand $enc
  } else {
    @{ product = 'vbr'; jobs = @(); error = 'Veeam-Modul erfordert PowerShell 7, aber pwsh.exe wurde nicht gefunden' } | ConvertTo-Json -Compress
  }
}
"""

# --- Veeam Agent for Microsoft Windows (endpoint) -----------------------------------------------------------------
COLLECT_AGENT = r"""
$ErrorActionPreference = 'Stop'
function D($t) { if ($t) { try { $t.ToUniversalTime().ToString('o') } catch { $null } } else { $null } }
$jobs = @(); $err = $null; $viaModule = $false
try { Import-Module Veeam.Agent.PowerShell -ErrorAction Stop; $viaModule = $true } catch {}
if ($viaModule) {
  try {
    foreach ($j in @(Get-VBRComputerBackupJob -ErrorAction SilentlyContinue)) {
      $ls = @(Get-VBRComputerBackupJobSession -ErrorAction SilentlyContinue |
              Where-Object { $_.JobName -eq $j.Name } | Sort-Object CreationTime -Descending)[0]
      $jobs += @{ name = $j.Name; type = 'Agent'
        last_result = $(if ($ls) { "$($ls.Result)" } else { $null })
        last_state  = $(if ($ls) { "$($ls.State)" } else { $null })
        last_start  = D $(if ($ls) { $ls.CreationTime })
        last_end    = D $(if ($ls) { $ls.EndTime })
        next_run = $null; enabled = $true }
    }
  } catch { $err = $_.Exception.Message }
}
if (-not $jobs.Count) {
  # free agent without PowerShell module: read the most recent backup-finished event (heuristic, verify on live box)
  $ev = @()
  foreach ($src in @(
      @{ LogName = 'Veeam Agent' },
      @{ LogName = 'Veeam Agent for Microsoft Windows' },
      @{ LogName = 'Application'; ProviderName = 'Veeam Agent' },
      @{ LogName = 'Application'; ProviderName = 'Veeam Endpoint Backup' },
      @{ LogName = 'Application'; ProviderName = 'Veeam Agent for Microsoft Windows' })) {
    try { $ev = @(Get-WinEvent -FilterHashtable $src -MaxEvents 100 -ErrorAction Stop); if ($ev.Count) { break } } catch {}
  }
  $last = $ev | Where-Object { $_.Message -match 'backup|Sicherung' } | Select-Object -First 1
  if ($last) {
    $res = switch ([int]$last.Level) { 2 { 'Failed' } 3 { 'Warning' } default { 'Success' } }
    $jobs += @{ name = 'Veeam Agent Backup'; type = 'Agent'; last_result = $res; last_state = 'Stopped'
      last_start = $null; last_end = D $last.TimeCreated; next_run = $null; enabled = $true
      message = (($last.Message -split "`r?`n") | Select-Object -First 1) }
  } elseif (-not $err) { $err = 'Keine Veeam-Agent-Daten gefunden (kein PowerShell-Modul, keine Ereignisse)' }
}
@{ product = 'agent'; jobs = @($jobs); error = $err } | ConvertTo-Json -Depth 5 -Compress
"""


def _json(out: str):
    out = (out or "").strip()
    start = out.find("{")
    return json.loads(out[start:]) if start >= 0 else None


def _store(host_id: int, **values):
    with session() as db:
        h = db.get(Host, host_id)
        if h:
            h.veeam = {**(h.veeam or {}), **values}
            db.commit()


def usable(h: Host) -> bool:
    """Windows host whose channel accepts commands (same rule as hyperv.usable)."""
    from . import agentlink
    if (h.platform or "") != "windows" or h.approved is False or h.monitor_only:
        return False
    if (h.transport or "ssh") == "agent":
        return agentlink.is_connected(h.id)
    return h.status == "online"


async def detect(h: Host) -> bool:
    r = await windows.run_ps(h, DETECT, timeout=60)
    info = _json(r.stdout) or {}
    installed = bool(info.get("installed"))
    _store(h.id, installed=installed, product=info.get("product"), running=bool(info.get("running")),
           checked=datetime.now(timezone.utc).timestamp())
    return installed


async def collect(h: Host) -> dict | None:
    if h.id in _busy:
        return None
    _busy.add(h.id)
    try:
        with session() as db:  # detect() stored product in the DB, not on this in-memory host
            h2 = db.get(Host, h.id)
            product = (h2.veeam or {}).get("product") if h2 else None
        script = COLLECT_VBR if product == "vbr" else COLLECT_AGENT
        r = await windows.run_ps(h, script, timeout=120)
        now = datetime.now(timezone.utc).timestamp()
        if r.exit_status != 0:
            err = (r.stderr or r.stdout or f"Exit {r.exit_status}").strip()[-400:]
            _store(h.id, error=err, error_ts=now)
            return None
        data = _json(r.stdout)
        _store(h.id, data=data, ts=now, error=(data or {}).get("error"))
        return data
    except Exception as e:  # noqa: BLE001
        _store(h.id, error=str(e) or e.__class__.__name__, error_ts=datetime.now(timezone.utc).timestamp())
        return None
    finally:
        _busy.discard(h.id)


async def poll_all():
    """Scheduler: detect Veeam on Windows hosts every few hours, collect where installed."""
    now = datetime.now(timezone.utc).timestamp()
    with session() as db:
        hosts = [h for h in db.query(Host).all() if usable(h)]
        for h in hosts:
            db.expunge(h)

    async def one(h: Host):
        vm = h.veeam or {}
        try:
            if not vm.get("checked") or now - vm["checked"] > DETECT_EVERY:
                if not await detect(h):
                    return
            elif not vm.get("installed"):
                return
            if now - (vm.get("ts") or 0) >= INTERVAL - 5:
                await collect(h)
        except Exception as e:  # noqa: BLE001
            log.info("Veeam %s: %s", h.name, e)
    await asyncio.gather(*(one(h) for h in hosts))
