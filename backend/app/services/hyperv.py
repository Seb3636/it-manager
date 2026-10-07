"""Hyper-V on Windows hosts: detection, read-only collection via the Hyper-V PowerShell module, VM power actions.

Runs over the host's existing channel (agent or SSH). Data is kept in Host.hyperv – the agent snapshot is replaced on
every report, so it cannot hold it.
"""
import asyncio
import json
import logging
from datetime import datetime, timezone

from ..db import session
from ..models import Host
from . import windows

log = logging.getLogger("itm.hyperv")
INTERVAL = 60  # seconds between collections
DETECT_EVERY = 6 * 3600  # re-check whether the role is (still) installed
_busy: set[int] = set()

DETECT = r"""
$svc = Get-Service vmms -ErrorAction SilentlyContinue
$mod = [bool](Get-Module -ListAvailable Hyper-V)
@{ installed = [bool]$svc; running = ($svc -and $svc.Status -eq 'Running'); module = $mod } | ConvertTo-Json -Compress
"""

COLLECT = r"""
$ErrorActionPreference = 'Stop'
Import-Module Hyper-V
function D($t) { if ($t) { $t.ToUniversalTime().ToString('o') } else { $null } }
$h = Get-VMHost
$vms = @(Get-VM)
$list = foreach ($v in $vms) {
  $nics = @(Get-VMNetworkAdapter -VM $v -ErrorAction SilentlyContinue)
  $disks = foreach ($d in @(Get-VMHardDiskDrive -VM $v -ErrorAction SilentlyContinue)) {
    $size = $null; $file = $null
    try { $vhd = Get-VHD -Path $d.Path -ErrorAction Stop; $size = $vhd.Size; $file = $vhd.FileSize } catch { }
    @{ path = $d.Path; ctrl = "$($d.ControllerType)"; size = $size; file = $file }
  }
  $snaps = @(Get-VMSnapshot -VM $v -ErrorAction SilentlyContinue)
  $rep = $null
  try { $r = Get-VMReplication -VM $v -ErrorAction Stop; $rep = @{ state = "$($r.State)"; health = "$($r.Health)"; mode = "$($r.Mode)"; last = (D $r.LastReplicationTime); partner = $r.ReplicaServerName } } catch { }
  @{
    id = "$($v.Id)"; name = $v.Name; state = "$($v.State)"; status = $v.Status; cpu = $v.CPUUsage; cpus = $v.ProcessorCount
    mem_assigned = $v.MemoryAssigned; mem_demand = $v.MemoryDemand; mem_startup = $v.MemoryStartup; dynamic = $v.DynamicMemoryEnabled
    uptime = [int]$v.Uptime.TotalSeconds; gen = $v.Generation; version = "$($v.Version)"; heartbeat = "$($v.Heartbeat)"
    ips = @($nics | ForEach-Object { $_.IPAddresses } | Where-Object { $_ -and $_ -notmatch ':' })
    switches = @($nics | ForEach-Object { $_.SwitchName } | Where-Object { $_ })
    disks = @($disks); checkpoints = $snaps.Count
    oldest_checkpoint = $(if ($snaps.Count) { D (($snaps | Sort-Object CreationTime | Select-Object -First 1).CreationTime) } else { $null })
    replication = $rep; autostart = "$($v.AutomaticStartAction)"; autostop = "$($v.AutomaticStopAction)"; notes = $v.Notes
  }
}
$os = Get-CimInstance Win32_OperatingSystem
@{
  host = @{ name = $h.ComputerName; lp = $h.LogicalProcessorCount; mem = $h.MemoryCapacity; mem_free = [double]$os.FreePhysicalMemory * 1024
            vm_path = $h.VirtualMachinePath; vhd_path = $h.VirtualHardDiskPath; numa = $h.NumaSpanningEnabled; migration = $h.VirtualMachineMigrationEnabled }
  switches = @(Get-VMSwitch | ForEach-Object { @{ name = $_.Name; type = "$($_.SwitchType)"; nic = $_.NetAdapterInterfaceDescription; mgmt = $_.AllowManagementOS } })
  vms = @($list)
} | ConvertTo-Json -Depth 6 -Compress
"""

ACTIONS = {
    "start": "Start-VM -VM $vm",
    "shutdown": "Stop-VM -VM $vm -Force",  # guest shutdown via integration services
    "turnoff": "Stop-VM -VM $vm -TurnOff -Force",
    "restart": "Restart-VM -VM $vm -Force",
    "save": "Save-VM -VM $vm",
    "pause": "Suspend-VM -VM $vm",
    "resume": "Resume-VM -VM $vm",
}


def _json(out: str):
    out = (out or "").strip()
    start = out.find("{")
    return json.loads(out[start:]) if start >= 0 else None


def _store(host_id: int, **values):
    with session() as db:
        h = db.get(Host, host_id)
        if h:
            h.hyperv = {**(h.hyperv or {}), **values}
            db.commit()


def usable(h: Host) -> bool:
    """Windows host whose channel accepts commands."""
    from . import agentlink
    if (h.platform or "") != "windows" or h.approved is False or h.monitor_only:
        return False
    if (h.transport or "ssh") == "agent":
        return agentlink.is_connected(h.id)
    return h.status == "online"


async def detect(h: Host) -> bool:
    r = await windows.run_ps(h, DETECT, timeout=60)
    info = _json(r.stdout) or {}
    installed = bool(info.get("installed") and info.get("module"))
    _store(h.id, installed=installed, running=bool(info.get("running")),
           checked=datetime.now(timezone.utc).timestamp())
    return installed


async def collect(h: Host) -> dict | None:
    if h.id in _busy:
        return None
    _busy.add(h.id)
    try:
        r = await windows.run_ps(h, COLLECT, timeout=120)
        now = datetime.now(timezone.utc).timestamp()
        if r.exit_status != 0:
            err = (r.stderr or r.stdout or f"Exit {r.exit_status}").strip()[-400:]
            _store(h.id, error=err, error_ts=now)
            return None
        data = _json(r.stdout)
        _store(h.id, data=data, ts=now, error=None)
        return data
    except Exception as e:  # noqa: BLE001
        _store(h.id, error=str(e) or e.__class__.__name__, error_ts=datetime.now(timezone.utc).timestamp())
        return None
    finally:
        _busy.discard(h.id)


async def poll_all():
    """Scheduler: detect the role on Windows hosts every few hours, collect where installed."""
    now = datetime.now(timezone.utc).timestamp()
    with session() as db:
        hosts = [h for h in db.query(Host).all() if usable(h)]
        for h in hosts:
            db.expunge(h)

    async def one(h: Host):
        hv = h.hyperv or {}
        try:
            if not hv.get("checked") or now - hv["checked"] > DETECT_EVERY:
                if not await detect(h):
                    return
            elif not hv.get("installed"):
                return
            if now - (hv.get("ts") or 0) >= INTERVAL - 5:
                await collect(h)
        except Exception as e:  # noqa: BLE001
            log.info("Hyper-V %s: %s", h.name, e)
    await asyncio.gather(*(one(h) for h in hosts))


async def vm_action(h: Host, vm_id: str, action: str) -> str:
    if action not in ACTIONS:
        raise ValueError("Unbekannte Aktion")
    if not all(c in "0123456789abcdefABCDEF-" for c in vm_id):
        raise ValueError("Ungültige VM-ID")
    script = f"""$ErrorActionPreference = 'Stop'
Import-Module Hyper-V
$vm = Get-VM -Id '{vm_id}'
{ACTIONS[action]}
"{{0}}: {{1}}" -f $vm.Name, (Get-VM -Id '{vm_id}').State
"""
    r = await windows.run_ps(h, script, timeout=180)
    out = (r.stdout or "").strip()
    if r.exit_status != 0:
        raise RuntimeError((r.stderr or out or f"Exit {r.exit_status}").strip()[-400:])
    return out.splitlines()[-1] if out else "ok"
