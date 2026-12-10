<#
  IT-Manager agent for Windows (PowerShell 5.1+). Same snapshot format as the Linux agent.

  itm-agent.ps1 -Once                 print one JSON snapshot (agentless SSH polling)
  itm-agent.ps1 -Config <file>        push snapshots to the IT-Manager server in a loop (scheduled task)
  itm-agent.ps1 -ScanUpdates          search Windows Update, write cache (runs as SYSTEM task)
  itm-agent.ps1 -InstallUpdates [-SecurityOnly]   download + install pending updates (as SYSTEM)
  itm-agent.ps1 -RestartAgent         end the running agent and start it again (task \ITManager\AgentRestart, tray menu)
#>
param([switch]$Once, [string]$Config, [switch]$ScanUpdates, [switch]$InstallUpdates, [switch]$SecurityOnly,
      [string]$Enroll, [string]$Token, [switch]$Insecure, [switch]$RestartAgent)

$VERSION = "1.12.0"
$ErrorActionPreference = "SilentlyContinue"
$ProgressPreference = "SilentlyContinue"
try { [Console]::OutputEncoding = [Text.Encoding]::UTF8 } catch {}
$Base = Join-Path $env:ProgramData "ITManager"
# start diagnosis: with a file "debug" in the agent folder every start step is written to start-trace.log
$TraceStart = Test-Path (Join-Path $Base 'debug')
function Trace-Start($msg) {
  if (-not $TraceStart) { return }
  try { [IO.File]::AppendAllText((Join-Path $Base 'start-trace.log'), ("{0:HH:mm:ss.fff} [{1}] {2}`r`n" -f (Get-Date), $PID, $msg)) } catch { }
}
Trace-Start "Skript geladen als $([Security.Principal.WindowsIdentity]::GetCurrent().Name): $($MyInvocation.Line)"
$UpdCache = Join-Path $Base "updates.json"
$SecurityCats = @("0fa1201d-4330-4fa8-8ae9-b877473b6441", "e6cf1350-c01b-414d-a61f-263d14d133b4")  # Security / Critical

function Get-Epoch($d) { if ($d) { [int64]([DateTimeOffset]$d).ToUnixTimeSeconds() } else { $null } }

# agent log (readable by users through the tray icon): start, connection changes, errors, updates, restarts
$LogDir = Join-Path $Base 'log'
$LogFile = Join-Path $LogDir 'agent.log'
$script:LastError = $null; $script:ErrLogged = @{}
function Write-AgentLog($msg) {
  try {
    if (-not (Test-Path $LogDir)) {
      New-Item -ItemType Directory -Force $LogDir | Out-Null
      icacls $LogDir /inheritance:r /grant:r '*S-1-5-18:(OI)(CI)F' '*S-1-5-32-544:(OI)(CI)F' '*S-1-5-32-545:(OI)(CI)RX' | Out-Null
    }
    $f = Get-Item $LogFile -ErrorAction SilentlyContinue
    if ($f -and $f.Length -gt 512KB) { Move-Item $LogFile "$LogFile.1" -Force }
    [IO.File]::AppendAllText($LogFile, ("{0:yyyy-MM-dd HH:mm:ss}  {1}`r`n" -f (Get-Date), $msg), (New-Object Text.UTF8Encoding $true))
  } catch { }
}
# the same error at most every 10 minutes in the log
function Set-AgentError($msg) {
  $msg = "$msg".Trim()
  $script:LastError = @{ msg = $msg; ts = (Get-Epoch (Get-Date)) }
  $last = $script:ErrLogged[$msg]
  if (-not $last -or ((Get-Date) - $last).TotalMinutes -ge 10) { Write-AgentLog "FEHLER: $msg"; $script:ErrLogged[$msg] = Get-Date }
}

function Test-Admin {
  ([Security.Principal.WindowsPrincipal][Security.Principal.WindowsIdentity]::GetCurrent()).IsInRole(
    [Security.Principal.WindowsBuiltInRole]::Administrator)
}

function Get-NetBytes {
  $rx = 0; $tx = 0
  foreach ($n in (Get-CimInstance Win32_PerfRawData_Tcpip_NetworkInterface -OperationTimeoutSec 20)) {
    $rx += [double]$n.BytesReceivedPersec; $tx += [double]$n.BytesSentPersec
  }
  @{ rx = $rx; tx = $tx; t = [double](Get-Date).ToUniversalTime().Ticks / 1e7 }
}

function Get-RebootRequired {
  (Test-Path "HKLM:\SOFTWARE\Microsoft\Windows\CurrentVersion\WindowsUpdate\Auto Update\RebootRequired") -or
  (Test-Path "HKLM:\SOFTWARE\Microsoft\Windows\CurrentVersion\Component Based Servicing\RebootPending")
}

function Get-Updates {
  $data = @{ count = $null; security = $null; packages = @(); items = @(); reboot_required = [bool](Get-RebootRequired) }
  if (Test-Path $UpdCache) {
    try {
      $c = Get-Content $UpdCache -Raw -Encoding UTF8 | ConvertFrom-Json
      $items = @($c.items)
      $data.count = $items.Count
      $data.security = @($items | Where-Object { $_.security }).Count
      $data.packages = @($items | ForEach-Object { $_.name } | Select-Object -First 200)
      $data.items = $items
      $data.scanned = $c.ts
      $data.scan_error = $c.error
    } catch {}
  }
  # keep the cache fresh: (re)start the SYSTEM scan task when it is older than 2 h (only possible as admin)
  $stale = -not (Test-Path $UpdCache) -or ((Get-Date) - (Get-Item $UpdCache).LastWriteTime).TotalHours -gt 2
  if ($stale -and (Test-Admin)) { Start-UpdateScanTask }
  $data
}

function Start-UpdateScanTask {
  $t = Get-ScheduledTask -TaskPath "\ITManager\" -TaskName "UpdateScan"
  if (-not $t) {
    $a = New-ScheduledTaskAction -Execute "powershell.exe" -Argument ("-NoProfile -ExecutionPolicy Bypass -File `"" + (Join-Path $Base "itm-agent.ps1") + "`" -ScanUpdates")
    $s = New-ScheduledTaskSettingsSet -MultipleInstances IgnoreNew -ExecutionTimeLimit (New-TimeSpan -Hours 2) -StartWhenAvailable
    $t = Register-ScheduledTask -TaskPath "\ITManager\" -TaskName "UpdateScan" -Action $a -Settings $s -User "SYSTEM" -RunLevel Highest -Force
  }
  if ($t.State -ne "Running") { Start-ScheduledTask -TaskPath "\ITManager\" -TaskName "UpdateScan" }
}

# interactive logins = owners of explorer.exe (console and RDP); nobody logged in -> last user from LogonUI
$script:LastUser = @{ ts = 0; data = $null }
function Get-Users {
  if (-not ('Itm.Sess' -as [type])) {
    Add-Type -Namespace Itm -Name Sess -MemberDefinition '[DllImport("kernel32.dll")] public static extern uint WTSGetActiveConsoleSessionId();'
  }
  $console = [Itm.Sess]::WTSGetActiveConsoleSessionId()
  $users = @{}
  foreach ($p in @(Get-CimInstance Win32_Process -OperationTimeoutSec 20 -Filter "Name='explorer.exe'")) {
    $o = Invoke-CimMethod -InputObject $p -MethodName GetOwner -OperationTimeoutSec 10 -ErrorAction SilentlyContinue
    if (-not $o -or $o.ReturnValue -ne 0 -or -not $o.User) { continue }
    $name = if ($o.Domain -and $o.Domain -ne $env:COMPUTERNAME) { "$($o.Domain)\$($o.User)" } else { $o.User }
    $since = Get-Epoch $p.CreationDate
    $kind = if ($p.SessionId -eq $console) { "console" } else { "remote" }
    if (-not $users[$name] -or $since -lt $users[$name].since) { $users[$name] = @{ name = $name; since = $since; kind = $kind; from = $null } }
  }
  $list = @($users.Values | Sort-Object @{ e = { $_.kind -ne "console" } }, @{ e = { -$_.since } })
  $last = $null
  if (-not $list.Count) {
    if ((Get-Epoch (Get-Date)) - $script:LastUser.ts -ge 300) {
      $k = Get-ItemProperty "HKLM:\SOFTWARE\Microsoft\Windows\CurrentVersion\Authentication\LogonUI" -ErrorAction SilentlyContinue
      $data = $null
      if ($k.LastLoggedOnSAMUser) {
        $n = $k.LastLoggedOnSAMUser -replace '^\.\\', ''
        if ($n -like "$env:COMPUTERNAME\*") { $n = $n.Substring($env:COMPUTERNAME.Length + 1) }
        $ts = $null
        if ($k.LastLoggedOnUserSID) {
          # profile unload = logoff (Windows 10 1903+)
          $pl = Get-ItemProperty "HKLM:\SOFTWARE\Microsoft\Windows NT\CurrentVersion\ProfileList\$($k.LastLoggedOnUserSID)" -ErrorAction SilentlyContinue
          if ($pl.LocalProfileUnloadTimeHigh) {
            $ft = ([int64][uint32]$pl.LocalProfileUnloadTimeHigh -shl 32) -bor [int64][uint32]$pl.LocalProfileUnloadTimeLow
            $ts = Get-Epoch ([DateTime]::FromFileTimeUtc($ft))
          }
        }
        $data = @{ name = $n; ts = $ts }
      }
      $script:LastUser = @{ ts = (Get-Epoch (Get-Date)); data = $data }
    }
    $last = $script:LastUser.data
  }
  @{ users = $list; last = $last }
}

# GPUs like the task manager: adapters from the DirectX registry (name, VRAM, LUID), load per engine type and memory from
# the GPU performance counters (matched by LUID), temperature from nvidia-smi if present. Refreshed every 30 s.
$script:GpuCache = @{ ts = [datetime]::MinValue; data = @() }
$GpuVendors = @{ 0x10de = 'NVIDIA'; 0x1002 = 'AMD'; 0x8086 = 'Intel' }
function Get-Gpus {
  if (((Get-Date) - $script:GpuCache.ts).TotalSeconds -lt 30) { return $script:GpuCache.data }
  $util = @{}; $mem = @{}; $shared = @{}
  foreach ($e in @(Get-CimInstance Win32_PerfFormattedData_GPUPerformanceCounters_GPUEngine -OperationTimeoutSec 20)) {
    if ($e.Name -match 'luid_(0x[0-9a-f]+_0x[0-9a-f]+)_phys_\d+_eng_\d+_engtype_(.+)$') {
      $l = $matches[1].ToLower(); $t = $matches[2]
      if (-not $util[$l]) { $util[$l] = @{} }
      $util[$l][$t] = [double]$util[$l][$t] + [double]$e.UtilizationPercentage
    }
  }
  foreach ($m in @(Get-CimInstance Win32_PerfFormattedData_GPUPerformanceCounters_GPUAdapterMemory -OperationTimeoutSec 20)) {
    if ($m.Name -match 'luid_(0x[0-9a-f]+_0x[0-9a-f]+)_phys') {
      $l = $matches[1].ToLower(); $mem[$l] = [double]$mem[$l] + [double]$m.DedicatedUsage; $shared[$l] = [double]$shared[$l] + [double]$m.SharedUsage
    }
  }
  $temps = @{}
  $smi = Join-Path $env:SystemRoot 'System32\nvidia-smi.exe'
  if (Test-Path $smi) {
    foreach ($line in @(& $smi --query-gpu=name,temperature.gpu --format=csv,noheader,nounits 2>$null)) {
      $f = "$line".Split(','); if ($f.Count -ge 2) { $temps[$f[0].Trim()] = [double]$f[1].Trim() }
    }
  }
  $out = @()
  foreach ($k in @(Get-ChildItem 'HKLM:\SOFTWARE\Microsoft\DirectX' -ErrorAction SilentlyContinue)) {
    $p = Get-ItemProperty $k.PSPath
    if (-not $p.Description -or $null -eq $p.AdapterLuid -or $p.VendorId -eq 0x1414) { continue }  # 0x1414 = Microsoft (Basic Render, Hyper-V)
    $luid = [int64]$p.AdapterLuid
    $key = '0x{0:x8}_0x{1:x8}' -f (($luid -shr 32) -band 0xffffffffL), ($luid -band 0xffffffffL)
    if (-not $util.ContainsKey($key) -and -not $mem.ContainsKey($key)) { continue }  # not present in this boot (old registry entry)
    $u = $null
    if ($util[$key]) { $u = [math]::Min(100, [math]::Round((@($util[$key].Values) | Measure-Object -Maximum).Maximum, 1)) }
    $t = $null; foreach ($n in $temps.Keys) { if ($p.Description -like "*$n*" -or $n -like "*$($p.Description)*") { $t = $temps[$n] } }
    $out += @{ name = $p.Description; vendor = $GpuVendors[[int]$p.VendorId]; util = $u; mem_used = $mem[$key]
               mem_total = $(if ($p.DedicatedVideoMemory) { [double]$p.DedicatedVideoMemory } else { $null }); shared_used = $shared[$key]; temp = $t }
  }
  if (-not $out.Count) {  # no GPU counters (older Windows): names only
    foreach ($v in @(Get-CimInstance Win32_VideoController -OperationTimeoutSec 20)) {
      if ($v.Name -and $v.AdapterCompatibility -notmatch 'Microsoft' -and $v.PNPDeviceID -notmatch 'VMBUS|ROOT\\') {
        $out += @{ name = $v.Name; vendor = $v.AdapterCompatibility; util = $null; mem_used = $null; mem_total = $null; temp = $null }
      }
    }
  }
  $script:GpuCache = @{ ts = (Get-Date); data = $out }
  return $out
}

$script:Identity = $null
function Get-Identity {
  # static hardware identity (serial, mainboard, BIOS, timezone) – queried once and cached
  if ($script:Identity) { return $script:Identity }
  $bad = @('', 'To be filled by O.E.M.', 'Default string', 'None', 'System Serial Number', 'Not Specified', 'Unknown')
  $c = { param($v) $v = "$v".Trim(); if ($bad -contains $v) { $null } else { $v } }
  $serial = $null; $bios = $null; $board = $null; $tz = $null
  try { $b = Get-CimInstance Win32_BIOS -OperationTimeoutSec 20; $serial = & $c $b.SerialNumber; $bios = & $c $b.SMBIOSBIOSVersion } catch { }
  try { $bb = Get-CimInstance Win32_BaseBoard -OperationTimeoutSec 20; $board = & $c ("$($bb.Manufacturer) $($bb.Product)").Trim() } catch { }
  try { $tz = (Get-TimeZone).Id } catch { try { $tz = (Get-CimInstance Win32_TimeZone).Caption } catch { } }
  $script:Identity = @{ serial = $serial; board = $board; bios = $bios; tz = $tz }
  return $script:Identity
}

function Get-Nics {
  # physical network adapters with their assigned IPs (for switch-port correlation on the server)
  $cfg = @{}
  foreach ($c in (Get-CimInstance Win32_NetworkAdapterConfiguration -OperationTimeoutSec 20)) { $cfg["$($c.Index)"] = $c }
  $out = @()
  foreach ($a in (Get-CimInstance Win32_NetworkAdapter -OperationTimeoutSec 20 -Filter "PhysicalAdapter=true")) {
    if (-not $a.MACAddress) { continue }
    if ("$($a.PNPDeviceID)".StartsWith('ROOT\') -or "$($a.Description)" -match 'Loopback') { continue }
    $c = $cfg["$($a.Index)"]
    $ips = @(); $gw = $null; $dhcp = $false
    if ($c) { $ips = @($c.IPAddress | Where-Object { $_ }); if ($c.DefaultIPGateway) { $gw = $c.DefaultIPGateway[0] }; $dhcp = [bool]$c.DHCPEnabled }
    $out += @{ name = $(if ($a.NetConnectionID) { $a.NetConnectionID } else { $a.Name }); desc = "$($a.Description)"
      mac = $a.MACAddress.ToLower(); up = ($a.NetConnectionStatus -eq 2); speed = $(if ($a.Speed) { [double]$a.Speed } else { $null })
      ips = @($ips); gateway = $gw; dhcp = $dhcp }
  }
  return @($out)
}

function Get-Pdisks {
  # physical disks: model, serial, size, bus, SSD/HDD, health and the drive letters on each one
  $bad = @('', 'To be filled by O.E.M.', 'Default string', 'None', 'System Serial Number', 'Not Specified', 'Unknown')
  $cl = { param($v) $v = "$v".Trim(); if ($bad -contains $v) { $null } else { $v } }
  $media = @{}; $health = @{}
  try {
    foreach ($p in (Get-CimInstance -Namespace root/Microsoft/Windows/Storage -ClassName MSFT_PhysicalDisk -OperationTimeoutSec 20)) {
      $media["$($p.DeviceId)"] = [int]$p.MediaType; $health["$($p.DeviceId)"] = [int]$p.HealthStatus
    }
  } catch { }
  return @(foreach ($d in (Get-CimInstance Win32_DiskDrive -OperationTimeoutSec 20)) {
    $idx = "$($d.Index)"; $letters = @()
    try {
      foreach ($part in (Get-CimAssociatedInstance $d -ResultClassName Win32_DiskPartition -ErrorAction SilentlyContinue)) {
        foreach ($ld in (Get-CimAssociatedInstance $part -ResultClassName Win32_LogicalDisk -ErrorAction SilentlyContinue)) {
          if ($ld.DeviceID) { $letters += $ld.DeviceID }
        }
      }
    } catch { }
    $mt = $null; if ($media.ContainsKey($idx)) { $m = $media[$idx]; $mt = if ($m -eq 4) { 'SSD' } elseif ($m -eq 3) { 'HDD' } elseif ($m -eq 5) { 'SCM' } else { $null } }
    $hs = $null; if ($health.ContainsKey($idx)) { $h = $health[$idx]; $hs = if ($h -eq 0) { 'ok' } elseif ($h -eq 1) { 'warn' } else { 'crit' } }
    @{ name = (& $cl $d.Model); serial = (& $cl $d.SerialNumber); size = $(if ($d.Size) { [double]$d.Size } else { $null })
       bus = "$($d.InterfaceType)"; media = $mt; health = $hs; status = "$($d.Status)"; partitions = [int]$d.Partitions
       mounts = @($letters) }
  })
}

function Lic-Status($s) { switch ([int]$s) { 0 { 'nicht lizenziert' } 1 { 'aktiviert' } 2 { 'Testzeitraum' } 3 { 'Testzeitraum abgelaufen' } 4 { 'nicht genuine' } 5 { 'Benachrichtigung' } 6 { 'verlängerte Frist' } default { $null } } }

function Get-Licenses {
  # license keys in use: the OEM key embedded in the BIOS (full) plus installed Windows/Office products (partial key,
  # channel and activation status – Windows does not expose the full key for those)
  $bad = @('', 'None', 'Unknown')
  $oem = $null
  try { $s = Get-CimInstance SoftwareLicensingService -OperationTimeoutSec 20; $k = "$($s.OA3xOriginalProductKey)".Trim(); if ($bad -notcontains $k) { $oem = $k } } catch { }
  $apps = @{ '55c92734-d682-4d71-983e-d6ec3f16059f' = 'windows'; '0ff1ce15-a989-479d-af46-f275c6370663' = 'office' }
  $prods = @(try {
    foreach ($p in (Get-CimInstance SoftwareLicensingProduct -OperationTimeoutSec 30 -Filter "PartialProductKey IS NOT NULL")) {
      $kind = $apps["$($p.ApplicationID)"]
      if (-not $kind) { continue }
      @{ name = "$($p.Name)"; kind = $kind; partial = "$($p.PartialProductKey)"; channel = "$($p.ProductKeyChannel)"; status = (Lic-Status $p.LicenseStatus) }
    }
  } catch { })
  @{ oem_key = $oem; products = @($prods) }
}

function Get-NetDrives {
  # persistent mapped network drives per user (HKU\<SID>\Network\<letter>) – the service is SYSTEM, so live user
  # mappings are not visible, but persistent ones are
  $out = @()
  try {
    foreach ($u in (Get-ChildItem Registry::HKEY_USERS -ErrorAction SilentlyContinue)) {
      $sid = Split-Path $u.Name -Leaf
      if ($sid -notmatch '^S-1-5-21') { continue }
      $user = $null; try { $user = (New-Object Security.Principal.SecurityIdentifier($sid)).Translate([Security.Principal.NTAccount]).Value } catch { }
      foreach ($d in (Get-ChildItem "Registry::HKEY_USERS\$sid\Network" -ErrorAction SilentlyContinue)) {
        $letter = Split-Path $d.Name -Leaf
        $remote = (Get-ItemProperty $d.PSPath -Name RemotePath -ErrorAction SilentlyContinue).RemotePath
        if ($remote) { $out += @{ mount = "$($letter.ToUpper()):"; remote = $remote; user = $user; fs = 'SMB' } }
      }
    }
  } catch { }
  return @($out)
}

function Get-Shares {
  # network shares this host offers (SMB)
  return @(foreach ($s in (Get-CimInstance Win32_Share -OperationTimeoutSec 20)) {
    @{ name = "$($s.Name)"; path = "$($s.Path)"; desc = "$($s.Description)"; admin = [bool]("$($s.Name)".EndsWith('$')) }
  })
}

function Get-Snapshot($prevNet) {
  $os = Get-CimInstance Win32_OperatingSystem -OperationTimeoutSec 20
  $cs = Get-CimInstance Win32_ComputerSystem -OperationTimeoutSec 20
  $cpus = @(Get-CimInstance Win32_Processor -OperationTimeoutSec 20)
  $cpu = ($cpus | Measure-Object -Property LoadPercentage -Average).Average
  $queue = (Get-CimInstance Win32_PerfFormattedData_PerfOS_System -OperationTimeoutSec 20).ProcessorQueueLength
  $total = [double]$os.TotalVisibleMemorySize * 1024; $free = [double]$os.FreePhysicalMemory * 1024
  $pf = @(Get-CimInstance Win32_PageFileUsage -OperationTimeoutSec 20)
  $swapT = [double](($pf | Measure-Object AllocatedBaseSize -Sum).Sum) * 1MB
  $swapU = [double](($pf | Measure-Object CurrentUsage -Sum).Sum) * 1MB
  $disks = @(foreach ($d in (Get-CimInstance Win32_LogicalDisk -OperationTimeoutSec 20 -Filter "DriveType=3")) {
    if ($d.Size -gt 0) {
      $used = [double]$d.Size - [double]$d.FreeSpace
      @{ mount = $d.DeviceID; label = "$($d.VolumeName)"; fs = $d.FileSystem; total = [double]$d.Size; used = $used; free = [double]$d.FreeSpace
         percent = [math]::Round($used / $d.Size * 100, 1) }
    }
  })
  $net = Get-NetBytes
  $rate = @{ rx = 0; tx = 0 }
  if ($prevNet) {
    $dt = [math]::Max($net.t - $prevNet.t, 0.001)
    $rate = @{ rx = [math]::Max(0, ($net.rx - $prevNet.rx) / $dt); tx = [math]::Max(0, ($net.tx - $prevNet.tx) / $dt) }
  }
  # automatic services that are stopped with an error code (cleanly stopped trigger-start services are fine)
  $failed = @(Get-CimInstance Win32_Service -OperationTimeoutSec 20 -Filter "StartMode='Auto' AND State='Stopped'" |
    Where-Object { $_.ExitCode -ne 0 -and $_.ExitCode -ne 1077 } | ForEach-Object { $_.Name })
  $uptime = ((Get-Date) - $os.LastBootUpTime).TotalSeconds
  $u = try { Get-Users } catch { @{ users = @(); last = $null } }
  $gpus = @(try { Get-Gpus } catch { })  # @() outside: a try expression unrolls a one-element list
  $snap = @{
    agent_version = $VERSION; platform = "windows"; hostname = $env:COMPUTERNAME
    os = "$($os.Caption) ($($os.Version))".Replace("Microsoft ", ""); kernel = "Build $($os.BuildNumber)"; arch = $os.OSArchitecture
    cpu_model = ($cpus[0].Name -replace "\s+", " ").Trim(); cpu_count = [int](($cpus | Measure-Object NumberOfLogicalProcessors -Sum).Sum)
    uptime = $uptime; cpu = [double]$cpu; load = @([double]$queue, [double]$queue, [double]$queue)
    mem = @{ total = $total; used = $total - $free; available = $free; percent = [math]::Round(($total - $free) / $total * 100, 1)
             swap_total = $swapT; swap_used = $swapU }
    disks = $disks; net = $rate; temp = $null
    docker = @{ containers = @() }; failed_units = $failed; updates = (Get-Updates)
    users = $u.users; last_user = $u.last; gpus = $gpus
    domain = $cs.Domain; manufacturer = $cs.Manufacturer; model = $cs.Model
    nics = @(try { Get-Nics } catch { })
    pdisks = @(try { Get-Pdisks } catch { })
    netdrives = @(try { Get-NetDrives } catch { })
    shares = @(try { Get-Shares } catch { })
    licenses = (try { Get-Licenses } catch { $null })
    ts = (Get-Epoch (Get-Date))
  }
  foreach ($kv in (Get-Identity).GetEnumerator()) { $snap[$kv.Key] = $kv.Value }
  @{ snap = $snap; net = $net }
}

function Search-Updates {
  $session = New-Object -ComObject Microsoft.Update.Session
  $searcher = $session.CreateUpdateSearcher()
  $res = $searcher.Search("IsInstalled=0 and IsHidden=0 and Type='Software'")
  $res.Updates
}

function Convert-Update($u) {
  $cats = @($u.Categories | ForEach-Object { $_.CategoryID.ToLower() })
  $kb = @($u.KBArticleIDs | ForEach-Object { "KB$_" }) -join ", "
  @{ name = $u.Title; new = $kb; current = $null; repo = (@($u.Categories | ForEach-Object { $_.Name }) -join ", ")
     security = [bool](@($cats | Where-Object { $SecurityCats -contains $_ }).Count) -or [bool]$u.MsrcSeverity
     severity = $u.MsrcSeverity; size = [double]$u.MaxDownloadSize; released = (Get-Epoch $u.LastDeploymentChangeTime)
     installed = $null; reboot = [bool]$u.RebootRequired }
}

function Invoke-ScanUpdates {
  New-Item -ItemType Directory -Force -Path $Base | Out-Null
  $out = @{ ts = (Get-Epoch (Get-Date)); items = @(); error = $null }
  try {
    $out.items = @(foreach ($u in (Search-Updates)) { Convert-Update $u })
  } catch { $out.error = "$_" }
  ($out | ConvertTo-Json -Depth 5) | Set-Content -Path $UpdCache -Encoding UTF8
  $out
}

function Invoke-InstallUpdates([bool]$securityOnly) {
  $session = New-Object -ComObject Microsoft.Update.Session
  Write-Output ">>> Suche nach Updates …"
  $all = Search-Updates
  $todo = New-Object -ComObject Microsoft.Update.UpdateColl
  foreach ($u in $all) {
    $c = Convert-Update $u
    if ($securityOnly -and -not $c.security) { continue }
    if (-not $u.EulaAccepted) { $u.AcceptEula() }
    [void]$todo.Add($u)
  }
  if ($todo.Count -eq 0) { Write-Output ">>> Keine passenden Updates."; Invoke-ScanUpdates | Out-Null; $script:rc = 0; return }
  Write-Output ">>> $($todo.Count) Update(s) werden installiert"
  $i = 0; $failed = 0; $reboot = $false
  foreach ($u in $todo) {
    $i++
    $one = New-Object -ComObject Microsoft.Update.UpdateColl; [void]$one.Add($u)
    $pct = [int](($i - 1) / $todo.Count * 100)
    Write-Output "[$pct%] ($i/$($todo.Count)) Lade herunter: $($u.Title)"
    $dl = $session.CreateUpdateDownloader(); $dl.Updates = $one
    $d = $dl.Download()
    if ($d.ResultCode -ne 2 -and $d.ResultCode -ne 3) { Write-Output "    FEHLER beim Download (Code $($d.ResultCode))"; $failed++; continue }
    Write-Output "[$pct%] ($i/$($todo.Count)) Installiere: $($u.Title)"
    $inst = $session.CreateUpdateInstaller(); $inst.Updates = $one
    $r = $inst.Install()
    if ($r.ResultCode -eq 2 -or $r.ResultCode -eq 3) { Write-Output "    OK" } else { Write-Output "    FEHLER (Code $($r.ResultCode), HRESULT $($r.HResult))"; $failed++ }
    if ($r.RebootRequired) { $reboot = $true }
  }
  Invoke-ScanUpdates | Out-Null
  Write-Output "[100%] Fertig: $($todo.Count - $failed) installiert, $failed fehlgeschlagen"
  if ($reboot -or (Get-RebootRequired)) { Write-Output ">>> Neustart erforderlich" }
  $script:rc = [int]($failed -gt 0)
}


# ------------------------------------------------------------------ channel (outbound WebSocket to the server)
# C# 5 (compiles with the .NET Framework compiler used by Add-Type in Windows PowerShell 5.1)
$ChannelSource = @'
using System;
using System.Collections.Generic;
using System.Diagnostics;
using System.IO;
using System.Net;
using System.Net.Security;
using System.Net.WebSockets;
using System.Security.Cryptography;
using System.Security.Cryptography.X509Certificates;
using System.Runtime.InteropServices;
using System.Text;
using System.Threading;

public static class ItmChannel {
    static string url, token, version; static bool verifyTls, allow;
    public static string Pin; public static volatile bool Connected; public static volatile string Latest;
    public static volatile int Interval = 10;
    public static volatile string LastError;  // last connection problem (shown in the tray / agent log)
    public static volatile string HelpConfig;  // last help_config message (flat JSON)
    public static volatile bool TriggersDirty;  // the server asked us to refetch the trigger list
    static readonly Dictionary<string, string> helpAcks = new Dictionary<string, string>();
    public static string TakeHelpAck(string r) { lock (helpAcks) { string v; if (helpAcks.TryGetValue(r, out v)) { helpAcks.Remove(r); return v; } return null; } }
    static ClientWebSocket ws; static readonly object sendLock = new object();
    static readonly Dictionary<string, Proc> procs = new Dictionary<string, Proc>();
    static bool IsWin { get { return Path.DirectorySeparatorChar == '\\'; } }

    public static void Start(string u, string t, bool verify, string pin, bool allowCommands, string ver) {
        url = u.TrimEnd('/'); token = t; verifyTls = verify; Pin = pin; allow = allowCommands; version = ver;
        try { ServicePointManager.SecurityProtocol |= SecurityProtocolType.Tls12; } catch {}
        ServicePointManager.ServerCertificateValidationCallback = Validate;
        var th = new Thread(Run); th.IsBackground = true; th.Start();
    }

    static bool Validate(object s, X509Certificate cert, X509Chain chain, SslPolicyErrors errors) {
        if (verifyTls) return errors == SslPolicyErrors.None;
        string fp;
        using (var sha = SHA256.Create()) fp = BitConverter.ToString(sha.ComputeHash(cert.GetRawCertData())).Replace("-", "").ToLowerInvariant();
        if (string.IsNullOrEmpty(Pin)) { Pin = fp; return true; }  // trust on first use
        return Pin == fp;
    }

    static void Run() {
        int delay = 2;
        while (true) {
            try {
                ws = new ClientWebSocket();
                ws.Options.SetRequestHeader("Authorization", "Bearer " + token);
                ws.Options.KeepAliveInterval = TimeSpan.FromSeconds(20);
                string wsUrl = (url.StartsWith("https") ? "wss" : "ws") + url.Substring(url.IndexOf(':')) + "/api/agent/ws";
                if (!ws.ConnectAsync(new Uri(wsUrl), CancellationToken.None).Wait(TimeSpan.FromSeconds(30)))
                    throw new Exception("Verbindungsaufbau dauert länger als 30 s");
                Send("{\"t\":\"hello\",\"version\":" + J(version) + ",\"platform\":\"windows\",\"allow_commands\":" + (allow ? "true" : "false") + "}");
                Connected = true; delay = 2;
                var buf = new byte[65536]; var msg = new MemoryStream();
                while (ws.State == WebSocketState.Open) {
                    // the server sends a keepalive message every 30 s: silence means a dead connection (e.g. after an IP change)
                    var rt = ws.ReceiveAsync(new ArraySegment<byte>(buf), CancellationToken.None);
                    if (!rt.Wait(TimeSpan.FromSeconds(70))) throw new Exception("keine Daten vom Server seit 70 s - neu verbinden");
                    var r = rt.Result;
                    if (r.MessageType == WebSocketMessageType.Close) break;
                    msg.Write(buf, 0, r.Count);
                    if (r.EndOfMessage) { Handle(Encoding.UTF8.GetString(msg.ToArray())); msg.SetLength(0); }
                }
            } catch (Exception e) { LastError = e.GetBaseException().Message; Console.Error.WriteLine("channel: " + LastError); }
            Connected = false;
            lock (procs) { foreach (var p in procs.Values) p.Kill(); procs.Clear(); }
            List<string> ids; lock (socks) ids = new List<string>(socks.Keys);
            foreach (var sid in ids) CloseSock(sid, false);
            try { ws.Abort(); } catch {}
            try { ws.Dispose(); } catch {}
            Thread.Sleep(delay * 1000); delay = Math.Min(delay * 2, 60);
        }
    }

    public static void Send(string text) {
        var data = Encoding.UTF8.GetBytes(text);
        lock (sendLock) { ws.SendAsync(new ArraySegment<byte>(data), WebSocketMessageType.Text, true, CancellationToken.None).Wait(); }
    }

    public static bool Report(string json) {
        if (!Connected) return false;
        try { Send("{\"t\":\"report\",\"data\":" + json + "}"); return true; } catch { Connected = false; return false; }
    }

    // ---- user notices: pop a dialog in the logged-in user's session that must be acknowledged (service runs in session 0)
    class Notice { public long Id; public string Title, Body, Sev; }
    static readonly object nGate = new object();
    static readonly Queue<Notice> nQueue = new Queue<Notice>();
    static readonly HashSet<long> nSeen = new HashSet<long>();
    static readonly HashSet<long> nDone = new HashSet<long>();
    static bool nRunning;

    static void NoticeHandle(Json m) {
        long id; if (!long.TryParse(m.Get("id") ?? "", out id)) return;
        var it = new Notice { Id = id, Title = m.Get("title"), Body = m.Get("body"), Sev = m.Get("severity") };
        lock (nGate) {
            if (nDone.Contains(id) || nSeen.Contains(id)) return;
            nSeen.Add(id); nQueue.Enqueue(it);
            if (!nRunning) { nRunning = true; var th = new Thread(NoticeWorker); th.IsBackground = true; th.Start(); }
        }
    }

    static void NoticeWorker() {
        while (true) {
            Notice it; lock (nGate) { if (nQueue.Count == 0) { nRunning = false; return; } it = nQueue.Dequeue(); }
            try { NoticeDeliver(it); } catch {}
        }
    }

    static void NoticeDeliver(Notice it) {
        int style = 0x10000 | 0x40000 | 0x1000;  // MB_SETFOREGROUND | MB_TOPMOST | MB_SYSTEMMODAL
        if (it.Sev == "crit") style |= 0x10; else if (it.Sev == "warn") style |= 0x30; else style |= 0x40;
        string title = string.IsNullOrEmpty(it.Title) ? "Mitteilung" : it.Title;
        string body = it.Body ?? "";
        for (int tries = 0; tries < 17280; tries++) {
            int sid; string user;
            if (NoticeSession(out sid, out user)) {
                NoticeAck(it.Id, "shown", user);
                int resp;
                bool ok = WTSSendMessage(IntPtr.Zero, sid, title, title.Length * 2, body, body.Length * 2, style, 0, out resp, true);
                if (ok) { lock (nGate) nDone.Add(it.Id); NoticeAck(it.Id, "acked", user); return; }
            }
            Thread.Sleep(5000);
        }
    }

    static void NoticeAck(long id, string state, string user) {
        try { Send("{\"t\":\"notice_ack\",\"id\":" + id + ",\"state\":" + J(state) + ",\"user\":" + J(user) + "}"); } catch {}
    }

    static bool NoticeSession(out int sid, out string user) {
        sid = -1; user = null;
        IntPtr pInfo; int count;
        if (!WTSEnumerateSessions(IntPtr.Zero, 0, 1, out pInfo, out count)) return false;
        try {
            int size = Marshal.SizeOf(typeof(WTS_SESSION_INFO)); long best = -1; int console = -1;
            try { console = (int)WTSGetActiveConsoleSessionId(); } catch {}
            for (int i = 0; i < count; i++) {
                var si = (WTS_SESSION_INFO)Marshal.PtrToStructure((IntPtr)(pInfo.ToInt64() + i * size), typeof(WTS_SESSION_INFO));
                if (si.State != 0 || si.SessionID == 0) continue;  // 0 = WTSActive
                string u = NoticeName(si.SessionID);
                if (string.IsNullOrEmpty(u)) continue;
                if (si.SessionID == console) { sid = si.SessionID; user = u; return true; }
                if (best < 0) { best = si.SessionID; sid = si.SessionID; user = u; }
            }
            return best >= 0;
        } finally { WTSFreeMemory(pInfo); }
    }

    static string NoticeName(int sid) {
        string u = NoticeQuery(sid, 5), d = NoticeQuery(sid, 7);
        if (string.IsNullOrEmpty(u)) return null;
        return string.IsNullOrEmpty(d) ? u : d + "\\" + u;
    }
    static string NoticeQuery(int sid, int info) {
        IntPtr buf; int bytes;
        if (!WTSQuerySessionInformation(IntPtr.Zero, sid, info, out buf, out bytes)) return null;
        try { return Marshal.PtrToStringAnsi(buf); } finally { WTSFreeMemory(buf); }
    }

    [StructLayout(LayoutKind.Sequential)]
    struct WTS_SESSION_INFO { public int SessionID; [MarshalAs(UnmanagedType.LPStr)] public string pWinStationName; public int State; }
    [DllImport("wtsapi32.dll", SetLastError = true, CharSet = CharSet.Unicode)]
    static extern bool WTSSendMessage(IntPtr hServer, int SessionId, string pTitle, int TitleLength, string pMessage, int MessageLength, int Style, int Timeout, out int pResponse, bool bWait);
    [DllImport("wtsapi32.dll", SetLastError = true)]
    static extern bool WTSEnumerateSessions(IntPtr hServer, int Reserved, int Version, out IntPtr ppSessionInfo, out int pCount);
    [DllImport("wtsapi32.dll")]
    static extern void WTSFreeMemory(IntPtr pMemory);
    [DllImport("wtsapi32.dll", SetLastError = true, CharSet = CharSet.Ansi)]
    static extern bool WTSQuerySessionInformation(IntPtr hServer, int SessionId, int WTSInfoClass, out IntPtr ppBuffer, out int pBytesReturned);
    [DllImport("kernel32.dll")]
    static extern uint WTSGetActiveConsoleSessionId();

    static void Handle(string text) {
        var m = Json.Parse(text); string t = m.Get("t"), id = m.Get("id");
        if (t == "welcome") { int i; if (int.TryParse(m.Get("interval"), out i)) Interval = i; Latest = m.Get("agent_version"); return; }
        if (t == "help_config") { HelpConfig = text; return; }
        if (t == "triggers_changed") { TriggersDirty = true; return; }
        if (t == "notice") { try { NoticeHandle(m); } catch {} return; }
        if (t == "event_ack" || t == "keepalive") return;
        if (t == "help_ack") { lock (helpAcks) helpAcks[m.Get("ref") ?? ""] = m.Get("ok") == "true" ? "ok:" + m.Get("ticket") : "err:" + (m.Get("error") ?? ""); return; }
        if ((t == "spawn" || t == "write") && !allow) {
            Send(t == "spawn" ? "{\"t\":\"exit\",\"id\":" + id + ",\"code\":126}"
                              : "{\"t\":\"res\",\"id\":" + id + ",\"ok\":false,\"error\":\"Befehle sind auf diesem Host deaktiviert\"}");
            return;
        }
        if (t == "tcp_open" || t == "udp" || t == "ping") { var th = new Thread(() => Net(m)); th.IsBackground = true; th.Start(); return; }
        if (t == "tcp_data") {
            System.Net.Sockets.Socket so; lock (socks) socks.TryGetValue(id ?? "", out so);
            if (so != null) { try { so.Send(Convert.FromBase64String(m.Get("d"))); } catch { CloseSock(id, true); } }
            return;
        }
        if (t == "tcp_close") { CloseSock(id, false); return; }
        if (t == "spawn") { Spawn(m); return; }
        if (t == "write") { var th = new Thread(() => Write(m)); th.IsBackground = true; th.Start(); return; }
        Proc p; lock (procs) procs.TryGetValue(id ?? "", out p);
        if (p == null) return;
        try {
            if (t == "stdin") p.Input(Convert.FromBase64String(m.Get("d")));
            else if (t == "eof") p.Eof();
            else if (t == "kill") p.Kill();
        } catch (Exception e) { Console.Error.WriteLine("proc " + id + ": " + e.Message); }
    }

    // ---- network probe: TCP relay, UDP request/response, ping (devices in this computer's network)
    static readonly Dictionary<string, System.Net.Sockets.Socket> socks = new Dictionary<string, System.Net.Sockets.Socket>();

    static void CloseSock(string id, bool notify) {
        System.Net.Sockets.Socket so;
        lock (socks) { if (!socks.TryGetValue(id ?? "", out so)) return; socks.Remove(id); }
        try { so.Close(); } catch {}
        if (notify) { try { Send("{\"t\":\"tcp_close\",\"id\":" + id + "}"); } catch {} }
    }

    static void Net(Json m) {
        string t = m.Get("t"), id = m.Get("id"), host = m.Get("host");
        try {
            if (t == "ping") {
                int count = int.Parse(m.Get("count") ?? "4"); double to = double.Parse(m.Get("timeout") ?? "1.5", System.Globalization.CultureInfo.InvariantCulture);
                var rtts = new List<double>(); string addr = host;
                using (var ping = new System.Net.NetworkInformation.Ping()) {
                    for (int i = 0; i < count; i++) {
                        var r = ping.Send(host, (int)(to * 1000));
                        if (r.Address != null) addr = r.Address.ToString();
                        if (r.Status == System.Net.NetworkInformation.IPStatus.Success) rtts.Add(r.RoundtripTime);
                        if (i < count - 1) Thread.Sleep(200);
                    }
                }
                int n = rtts.Count; var inv = System.Globalization.CultureInfo.InvariantCulture;
                Func<double, string> f = v => v.ToString("0.##", inv);
                double min = n > 0 ? rtts[0] : 0, max = 0, sum = 0; foreach (var v in rtts) { if (v < min) min = v; if (v > max) max = v; sum += v; }
                Send("{\"t\":\"res\",\"id\":" + id + ",\"ok\":true,\"address\":" + J(addr) + ",\"sent\":" + count + ",\"received\":" + n
                     + ",\"loss\":" + f((count - n) * 100.0 / count) + ",\"rtt_min\":" + (n > 0 ? f(min) : "null")
                     + ",\"rtt_avg\":" + (n > 0 ? f(sum / n) : "null") + ",\"rtt_max\":" + (n > 0 ? f(max) : "null") + "}");
            } else if (t == "udp") {
                using (var u = new System.Net.Sockets.UdpClient()) {
                    double to = double.Parse(m.Get("timeout") ?? "3", System.Globalization.CultureInfo.InvariantCulture);
                    u.Client.ReceiveTimeout = (int)(to * 1000);
                    u.Connect(host, int.Parse(m.Get("port")));
                    var data = Convert.FromBase64String(m.Get("d")); u.Send(data, data.Length);
                    var replies = new List<string>(); var ep = new IPEndPoint(IPAddress.Any, 0);
                    try {
                        replies.Add(Convert.ToBase64String(u.Receive(ref ep)));
                        u.Client.ReceiveTimeout = 50;
                        while (true) replies.Add(Convert.ToBase64String(u.Receive(ref ep)));
                    } catch (System.Net.Sockets.SocketException) {}
                    var sb = new StringBuilder();
                    foreach (var r in replies) { if (sb.Length > 0) sb.Append(','); sb.Append('"').Append(r).Append('"'); }
                    Send("{\"t\":\"res\",\"id\":" + id + ",\"ok\":true,\"replies\":[" + sb + "]}");
                }
            } else {  // tcp_open
                var so = new System.Net.Sockets.Socket(System.Net.Sockets.SocketType.Stream, System.Net.Sockets.ProtocolType.Tcp);
                var ar = so.BeginConnect(host, int.Parse(m.Get("port")), null, null);
                if (!ar.AsyncWaitHandle.WaitOne(10000)) { so.Close(); throw new Exception("Timeout beim Verbinden"); }
                so.EndConnect(ar);
                lock (socks) socks[id] = so;
                Send("{\"t\":\"res\",\"id\":" + id + ",\"ok\":true}");
                var buf = new byte[65536]; int n;
                try { while ((n = so.Receive(buf)) > 0) Out2(id, buf, n); } catch {}
                CloseSock(id, true);
            }
        } catch (Exception e) {
            try { Send("{\"t\":\"res\",\"id\":" + id + ",\"ok\":false,\"error\":" + J(e.GetBaseException().Message) + "}"); } catch {}
        }
    }

    static void Out2(string id, byte[] buf, int n) {
        Send("{\"t\":\"tcp_data\",\"id\":" + id + ",\"d\":\"" + Convert.ToBase64String(buf, 0, n) + "\"}");
    }

    static void Write(Json m) {
        string id = m.Get("id");
        try {
            string path = m.Get("path"); string dir = Path.GetDirectoryName(path);
            if (!string.IsNullOrEmpty(dir)) Directory.CreateDirectory(dir);
            string tmp = path + ".itm-tmp";
            File.WriteAllBytes(tmp, Convert.FromBase64String(m.Get("d") ?? ""));
            if (File.Exists(path)) File.Delete(path);
            File.Move(tmp, path);
            Send("{\"t\":\"res\",\"id\":" + id + ",\"ok\":true}");
        } catch (Exception e) { Send("{\"t\":\"res\",\"id\":" + id + ",\"ok\":false,\"error\":" + J(e.Message) + "}"); }
    }

    // started on the receive thread, so stdin/eof messages that follow immediately find the process
    static void Spawn(Json m) {
        string id = m.Get("id");
        Proc p;
        try { p = new Proc(m.Get("cmd"), m.Get("pty") == "true", m.Get("merge") == "true", id); }
        catch (Exception e) {
            Out(id, "e", Encoding.UTF8.GetBytes("start failed: " + e.Message + "\n"));
            Send("{\"t\":\"exit\",\"id\":" + id + ",\"code\":127}"); return;
        }
        lock (procs) procs[id] = p;
        var th = new Thread(() => {
            int code = p.Run();
            lock (procs) procs.Remove(id);
            try { Send("{\"t\":\"exit\",\"id\":" + id + ",\"code\":" + code + "}"); } catch {}
        });
        th.IsBackground = true; th.Start();
    }

    public static void Out(string id, string stream, byte[] data) {
        try { Send("{\"t\":\"out\",\"id\":" + id + ",\"s\":\"" + stream + "\",\"d\":\"" + Convert.ToBase64String(data) + "\"}"); } catch {}
    }

    public static string J(string s) {
        if (s == null) return "null";
        var sb = new StringBuilder("\"");
        foreach (char c in s) {
            if (c == '"' || c == '\\') sb.Append('\\').Append(c);
            else if (c < 0x20) sb.AppendFormat("\\u{0:x4}", (int)c);
            else sb.Append(c);
        }
        return sb.Append('"').ToString();
    }

    public class Proc {
        Process p; string id; bool pty, merge; StringBuilder line = new StringBuilder();
        public Proc(string cmd, bool pty, bool merge, string id) {
            this.id = id; this.pty = pty; this.merge = merge;
            var si = new ProcessStartInfo();
            if (pty) {  // no ConPTY: a PowerShell over pipes with a simple line editor (echo, backspace, enter)
                si.FileName = IsWin ? "powershell.exe" : "/bin/sh";
                si.Arguments = IsWin ? "-NoLogo -NoProfile -ExecutionPolicy Bypass -Command -" : "-i";
            } else if (IsWin && cmd.StartsWith("powershell ", StringComparison.OrdinalIgnoreCase)) {
                si.FileName = "powershell.exe"; si.Arguments = cmd.Substring(11);
            } else if (IsWin) {
                si.FileName = "cmd.exe"; si.Arguments = "/d /s /c \"" + cmd + "\"";
            } else {
                si.FileName = "/bin/sh"; si.Arguments = "-c \"" + cmd.Replace("\\", "\\\\").Replace("\"", "\\\"") + "\"";
            }
            si.UseShellExecute = false; si.CreateNoWindow = true;
            si.RedirectStandardInput = true; si.RedirectStandardOutput = true; si.RedirectStandardError = true;
            p = Process.Start(si);
            if (pty) Out(id, "o", Encoding.UTF8.GetBytes("IT-Manager: PowerShell über den Agent (" + Environment.MachineName + ")\r\nPS> "));
        }
        void Pump(Stream s, string stream) {
            var buf = new byte[65536]; int n;
            while ((n = s.Read(buf, 0, buf.Length)) > 0) {
                var data = new byte[n]; Array.Copy(buf, data, n);
                if (pty) data = Encoding.UTF8.GetBytes(Encoding.UTF8.GetString(data).Replace("\r\n", "\n").Replace("\n", "\r\n"));
                Out(id, merge || pty ? "o" : stream, data);
            }
        }
        public int Run() {
            var t1 = new Thread(() => Pump(p.StandardOutput.BaseStream, "o"));
            var t2 = new Thread(() => Pump(p.StandardError.BaseStream, "e"));
            t1.Start(); t2.Start(); t1.Join(); t2.Join();
            p.WaitForExit();
            return p.ExitCode;
        }
        public void Input(byte[] data) {
            if (!pty) { p.StandardInput.BaseStream.Write(data, 0, data.Length); p.StandardInput.BaseStream.Flush(); return; }
            foreach (char c in Encoding.UTF8.GetString(data)) {
                if (c == '\r' || c == '\n') {
                    Out(id, "o", Encoding.UTF8.GetBytes("\r\n"));
                    var b = Encoding.UTF8.GetBytes(line.ToString() + "\n");
                    p.StandardInput.BaseStream.Write(b, 0, b.Length); p.StandardInput.BaseStream.Flush();
                    line.Clear();
                } else if (c == '\x7f' || c == '\b') {
                    if (line.Length > 0) { line.Length--; Out(id, "o", Encoding.UTF8.GetBytes("\b \b")); }
                } else if (c == '\x03') { line.Clear(); Out(id, "o", Encoding.UTF8.GetBytes("^C\r\nPS> ")); }
                else if (c >= ' ') { line.Append(c); Out(id, "o", Encoding.UTF8.GetBytes(c.ToString())); }
            }
        }
        public void Eof() { p.StandardInput.Close(); }
        public void Kill() {
            try {
                if (IsWin) { var k = Process.Start(new ProcessStartInfo("taskkill", "/T /F /PID " + p.Id) { CreateNoWindow = true, UseShellExecute = false }); k.WaitForExit(10000); }
                else p.Kill();
            } catch {}
        }
    }

    // minimal parser for the flat JSON objects the server sends
    public class Json {
        Dictionary<string, string> d = new Dictionary<string, string>();
        public string Get(string k) { string v; return d.TryGetValue(k, out v) ? v : null; }
        public static Json Parse(string s) {
            var j = new Json(); int i = s.IndexOf('{') + 1;
            while (i < s.Length) {
                i = Skip(s, i); if (i >= s.Length || s[i] == '}') break;
                if (s[i] == ',') { i++; continue; }
                string key = Str(s, ref i); i = Skip(s, i) + 1; i = Skip(s, i);
                string val;
                if (s[i] == '"') val = Str(s, ref i);
                else { int st = i; while (i < s.Length && s[i] != ',' && s[i] != '}') i++; val = s.Substring(st, i - st).Trim(); if (val == "null") val = null; }
                j.d[key] = val;
            }
            return j;
        }
        static int Skip(string s, int i) { while (i < s.Length && char.IsWhiteSpace(s[i])) i++; return i; }
        static string Str(string s, ref int i) {
            var sb = new StringBuilder(); i++;
            while (s[i] != '"') {
                if (s[i] == '\\') {
                    i++; char c = s[i];
                    if (c == 'n') sb.Append('\n'); else if (c == 'r') sb.Append('\r'); else if (c == 't') sb.Append('\t');
                    else if (c == 'u') { sb.Append((char)Convert.ToInt32(s.Substring(i + 1, 4), 16)); i += 4; }
                    else sb.Append(c);
                } else sb.Append(s[i]);
                i++;
            }
            i++; return sb.ToString();
        }
    }
}
'@

function Save-Config($cfgPath, $cfg) {
  ($cfg | ConvertTo-Json -Compress) | Set-Content -Path $cfgPath -Encoding UTF8
  icacls $cfgPath /inheritance:r /grant:r '*S-1-5-18:F' '*S-1-5-32-544:F' | Out-Null
}


# ------------------------------------------------------------------ "Hilfe" shortcut: users report problems
# The form runs as the user and only drops a file into help\outbox; the agent (SYSTEM) forwards it over its channel,
# so users never get access to the agent token. The reporting account is taken from the file owner (set by Windows).
$HelpDir = Join-Path $Base 'help'
$HelpOut = Join-Path $HelpDir 'outbox'
$script:HelpState = ''
$script:HelpSynced = [datetime]::MinValue

$HelpUi = @'
Add-Type -AssemblyName System.Windows.Forms, System.Drawing
[System.Windows.Forms.Application]::EnableVisualStyles()
$dir = Split-Path -Parent $MyInvocation.MyCommand.Path
$out = Join-Path $dir 'outbox'
$cfg = New-Object PSObject -Property @{ company = 'IT-Support' }
try { $cfg = Get-Content (Join-Path $dir 'help.json') -Raw -Encoding UTF8 | ConvertFrom-Json } catch { }
$fullName = $env:USERNAME
try { $fn = ([adsi]"WinNT://$env:USERDOMAIN/$env:USERNAME,user").FullName; if ($fn) { $fullName = [string]$fn } } catch { }

$f = New-Object Windows.Forms.Form
$f.Text = "$($cfg.company) - Problem melden"
$f.Font = New-Object Drawing.Font('Segoe UI', 10)
$f.ClientSize = New-Object Drawing.Size(520, 600)
$f.StartPosition = 'CenterScreen'; $f.FormBorderStyle = 'FixedDialog'; $f.MaximizeBox = $false; $f.MinimizeBox = $false; $f.TopMost = $true
$appIcon = $null
function Read-Image($p) { New-Object Drawing.Bitmap (New-Object IO.MemoryStream (, [IO.File]::ReadAllBytes($p))) }  # no file lock (the agent replaces them)
try { $appIcon = [Drawing.Icon]::FromHandle((Read-Image (Join-Path $dir 'icon.png')).GetHicon()); $f.Icon = $appIcon } catch { }
$y = 14
$logoFile = Join-Path $dir 'logo.png'
if (Test-Path $logoFile) {
  try {
    $pic = New-Object Windows.Forms.PictureBox; $pic.Image = Read-Image $logoFile; $pic.SizeMode = 'Zoom'
    $pic.Location = New-Object Drawing.Point(16, $y); $pic.Size = New-Object Drawing.Size(488, 64); $f.Controls.Add($pic); $y += 76
  } catch { }
}
function Add-Label($text, $bold) {
  $l = New-Object Windows.Forms.Label; $l.Text = $text; $l.Location = New-Object Drawing.Point(16, $script:y); $l.AutoSize = $true
  if ($bold) { $l.Font = New-Object Drawing.Font('Segoe UI', 10, [Drawing.FontStyle]::Bold) }
  $f.Controls.Add($l); $script:y += 24
}
function Add-Box($text, $height) {
  $b = New-Object Windows.Forms.TextBox; $b.Location = New-Object Drawing.Point(16, $script:y); $b.Width = 488; $b.Text = $text
  if ($height) { $b.Multiline = $true; $b.Height = $height; $b.ScrollBars = 'Vertical' }
  $f.Controls.Add($b); $script:y += $b.Height + 12; return $b
}
function Add-Choice($options, $default) {
  $p = New-Object Windows.Forms.FlowLayoutPanel; $p.Location = New-Object Drawing.Point(12, $script:y); $p.Size = New-Object Drawing.Size(496, 30)
  $radios = @{}
  foreach ($o in $options) { $r = New-Object Windows.Forms.RadioButton; $r.Text = $o[1]; $r.AutoSize = $true; $r.Tag = $o[0]; $r.Checked = ($o[0] -eq $default); $p.Controls.Add($r); $radios[$o[0]] = $r }
  $f.Controls.Add($p); $script:y += 38; return $radios
}
$intro = New-Object Windows.Forms.Label
$intro.Text = "Beschreiben Sie Ihr Problem - die Meldung geht direkt an $($cfg.company)."
$intro.Location = New-Object Drawing.Point(16, $y); $intro.Size = New-Object Drawing.Size(488, 40); $f.Controls.Add($intro); $y += 46
Add-Label 'Ihr Name' $true; $name = Add-Box $fullName 0
Add-Label 'Rückruf unter (Telefon oder E-Mail, optional)' $true; $contact = Add-Box '' 0
Add-Label 'Wer hat das Problem?' $true
$scope = Add-Choice @(@('user', 'Nur ich'), @('department', 'Meine Abteilung'), @('company', 'Das ganze Unternehmen')) 'user'
Add-Label 'Kurzbeschreibung' $true; $short = Add-Box '' 0; $short.MaxLength = 150
Add-Label 'Details' $true; $details = Add-Box '' 110; $details.MaxLength = 6000
Add-Label 'Wichtigkeit' $true
$prio = Add-Choice @(@('high', 'Sehr wichtig'), @('normal', 'Wichtig'), @('low', 'Nicht wichtig')) 'normal'
# Screenshot (optional): der ganze Bildschirm wird aufgenommen und als PNG mitgeschickt
Add-Label 'Screenshot (optional)' $true
$script:shotBytes = $null
$shotPanel = New-Object Windows.Forms.FlowLayoutPanel; $shotPanel.Location = New-Object Drawing.Point(13, $script:y); $shotPanel.Size = New-Object Drawing.Size(494, 34); $shotPanel.WrapContents = $false
$btnShot = New-Object Windows.Forms.Button; $btnShot.Text = 'Bildschirm aufnehmen'; $btnShot.AutoSize = $true; $btnShot.Height = 28
$btnShotDel = New-Object Windows.Forms.Button; $btnShotDel.Text = 'Entfernen'; $btnShotDel.AutoSize = $true; $btnShotDel.Height = 28; $btnShotDel.Visible = $false
$shotPanel.Controls.Add($btnShot); $shotPanel.Controls.Add($btnShotDel); $f.Controls.Add($shotPanel); $script:y += 40
$shotPic = New-Object Windows.Forms.PictureBox; $shotPic.Location = New-Object Drawing.Point(16, $script:y); $shotPic.Size = New-Object Drawing.Size(248, 140)
$shotPic.SizeMode = 'Zoom'; $shotPic.BorderStyle = 'FixedSingle'; $shotPic.Visible = $false; $f.Controls.Add($shotPic); $script:y += 150
$btnShot.Add_Click({
  $f.WindowState = 'Minimized'; Start-Sleep -Milliseconds 350; [Windows.Forms.Application]::DoEvents()
  try {
    $vs = [Windows.Forms.SystemInformation]::VirtualScreen
    $bmp = New-Object Drawing.Bitmap $vs.Width, $vs.Height
    $g = [Drawing.Graphics]::FromImage($bmp); $g.CopyFromScreen($vs.Location, [Drawing.Point]::Empty, $vs.Size); $g.Dispose()
    $src = $bmp
    if ($bmp.Width -gt 2560) {
      $nh = [int]($bmp.Height * 2560 / $bmp.Width); $scaled = New-Object Drawing.Bitmap 2560, $nh
      $g2 = [Drawing.Graphics]::FromImage($scaled); $g2.InterpolationMode = 'HighQualityBicubic'; $g2.DrawImage($bmp, 0, 0, 2560, $nh); $g2.Dispose(); $src = $scaled
    }
    $ms = New-Object IO.MemoryStream; $src.Save($ms, [Drawing.Imaging.ImageFormat]::Png); $script:shotBytes = $ms.ToArray(); $ms.Dispose()
    if ($shotPic.Image) { $shotPic.Image.Dispose() }
    $shotPic.Image = New-Object Drawing.Bitmap (New-Object IO.MemoryStream (, $script:shotBytes))
    $shotPic.Visible = $true; $btnShotDel.Visible = $true
    if ($src -ne $bmp) { $src.Dispose() }; $bmp.Dispose()
  } catch { [Windows.Forms.MessageBox]::Show("Der Screenshot konnte nicht erstellt werden: $_", 'Problem melden') | Out-Null }
  $f.WindowState = 'Normal'; $f.Activate()
})
$btnShotDel.Add_Click({ $script:shotBytes = $null; if ($shotPic.Image) { $shotPic.Image.Dispose(); $shotPic.Image = $null }; $shotPic.Visible = $false; $btnShotDel.Visible = $false })
$send = New-Object Windows.Forms.Button; $send.Text = 'Senden'; $send.Location = New-Object Drawing.Point(318, ($y + 6)); $send.Size = New-Object Drawing.Size(90, 32)
$cancel = New-Object Windows.Forms.Button; $cancel.Text = 'Abbrechen'; $cancel.Location = New-Object Drawing.Point(414, ($y + 6)); $cancel.Size = New-Object Drawing.Size(90, 32)
$cancel.Add_Click({ $f.Close() }); $f.AcceptButton = $send; $f.CancelButton = $cancel
$f.Controls.Add($send); $f.Controls.Add($cancel)
$f.ClientSize = New-Object Drawing.Size(520, ($y + 52))
function Get-Choice($radios) { foreach ($k in $radios.Keys) { if ($radios[$k].Checked) { return $k } }; return $null }
$send.Add_Click({
  if (-not $short.Text.Trim()) { [Windows.Forms.MessageBox]::Show('Bitte geben Sie eine Kurzbeschreibung ein.', 'Problem melden') | Out-Null; $short.Focus(); return }
  $id = [guid]::NewGuid().ToString()
  $data = @{ name = $name.Text.Trim(); contact = $contact.Text.Trim(); scope = (Get-Choice $scope); short = $short.Text.Trim();
             details = $details.Text.Trim(); priority = (Get-Choice $prio); computer = $env:COMPUTERNAME } | ConvertTo-Json -Compress
  try {
    if ($script:shotBytes) { [IO.File]::WriteAllBytes((Join-Path $out "$id.png"), $script:shotBytes) }  # vor der JSON – die JSON ist der Auslöser
    [IO.File]::WriteAllText((Join-Path $out "$id.tmp"), $data, (New-Object Text.UTF8Encoding $false))
    Rename-Item (Join-Path $out "$id.tmp") "$id.json"
  } catch { [Windows.Forms.MessageBox]::Show("Die Meldung konnte nicht gespeichert werden: $_", 'Problem melden', 'OK', 'Error') | Out-Null; return }
  $script:sentId = $id
  $f.Close()
})
[void]$f.ShowDialog()
if (-not $script:sentId) { return }

# small confirmation; the ticket number (or a rejection) is filled in as soon as the agent has delivered the report
$c = New-Object Windows.Forms.Form
$c.Text = "$($cfg.company) - Problem melden"; $c.StartPosition = 'CenterScreen'; $c.FormBorderStyle = 'FixedDialog'; $c.MaximizeBox = $false; $c.MinimizeBox = $false
$c.TopMost = $true; $c.ShowInTaskbar = $true; if ($appIcon) { $c.Icon = $appIcon }; $c.ClientSize = New-Object Drawing.Size(380, 130); $c.Font = $f.Font
$ico = New-Object Windows.Forms.PictureBox; $ico.Image = [Drawing.SystemIcons]::Information.ToBitmap(); $ico.Location = New-Object Drawing.Point(18, 20); $ico.Size = New-Object Drawing.Size(32, 32)
$msg = New-Object Windows.Forms.Label; $msg.Location = New-Object Drawing.Point(64, 18); $msg.Size = New-Object Drawing.Size(300, 64)
$msg.Text = "Vielen Dank! Ihre Meldung wird gesendet ..."
$okBtn = New-Object Windows.Forms.Button; $okBtn.Text = 'OK'; $okBtn.Size = New-Object Drawing.Size(90, 28); $okBtn.Location = New-Object Drawing.Point(272, 90)
$okBtn.Add_Click({ $c.Close() }); $c.AcceptButton = $okBtn; $c.CancelButton = $okBtn
$c.Controls.AddRange(@($ico, $msg, $okBtn))
$script:ticks = 0
$timer = New-Object Windows.Forms.Timer; $timer.Interval = 500
$timer.Add_Tick({
  $script:ticks++
  $okF = Join-Path $out "$($script:sentId).ok"; $errF = Join-Path $out "$($script:sentId).err"
  if (Test-Path $okF) { $timer.Stop(); $msg.Text = "Vielen Dank! Ihre Meldung ist eingegangen (Nr. $((Get-Content $okF -Raw).Trim())).`r`nWir kümmern uns darum." }
  elseif (Test-Path $errF) { $timer.Stop(); $ico.Image = [Drawing.SystemIcons]::Warning.ToBitmap(); $msg.Text = "Die Meldung wurde abgelehnt: $((Get-Content $errF -Raw -Encoding UTF8).Trim())" }
  elseif ($script:ticks -ge 60) { $timer.Stop(); $msg.Text = "Vielen Dank! Ihre Meldung wurde gespeichert und wird gesendet, sobald eine Verbindung besteht." }
})
$c.Add_Shown({ $timer.Start(); $okBtn.Focus() })
$c.Add_FormClosed({ $timer.Stop() })
[void]$c.ShowDialog()
'@

function Get-HelpImage($which) {
  # brand image from the server (agent token) → System.Drawing image, or $null
  $tmp = Join-Path $HelpDir "$which.download"
  try {
    [Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12
    if ($cfg.verify_tls -eq $false) { [Net.ServicePointManager]::ServerCertificateValidationCallback = { $true } }
    Invoke-WebRequest -Uri ($cfg.url.TrimEnd("/") + "/api/agent/help-image/$which") -Headers @{ Authorization = "Bearer $($cfg.token)" } `
      -OutFile $tmp -UseBasicParsing -TimeoutSec 30
    $bytes = [IO.File]::ReadAllBytes($tmp)
    return [Drawing.Image]::FromStream((New-Object IO.MemoryStream (, $bytes)))
  } catch { return $null } finally { Remove-Item $tmp -Force -ErrorAction SilentlyContinue }
}

function Get-ScaledPng($img, [int]$w, [int]$h) {
  # draw $img centered into a transparent w×h canvas (aspect ratio kept) and return PNG bytes
  $bmp = New-Object Drawing.Bitmap $w, $h
  $g = [Drawing.Graphics]::FromImage($bmp)
  $g.InterpolationMode = 'HighQualityBicubic'; $g.SmoothingMode = 'HighQuality'; $g.PixelOffsetMode = 'HighQuality'
  $g.Clear([Drawing.Color]::Transparent)
  $r = [Math]::Min($w / $img.Width, $h / $img.Height)
  $dw = [int][Math]::Max(1, [Math]::Round($img.Width * $r)); $dh = [int][Math]::Max(1, [Math]::Round($img.Height * $r))
  $g.DrawImage($img, [int](($w - $dw) / 2), [int](($h - $dh) / 2), $dw, $dh); $g.Dispose()
  $ms = New-Object IO.MemoryStream; $bmp.Save($ms, [Drawing.Imaging.ImageFormat]::Png); $bmp.Dispose()
  return , $ms.ToArray()
}

function Update-HelpImages($hc) {
  # icon (shortcut + windows) and header logo of the help form from the branding; returns the .ico path or $null
  Add-Type -AssemblyName System.Drawing
  foreach ($old in @(Get-ChildItem (Join-Path $HelpDir '*') -Include 'icon-*.ico', 'icon.png', 'logo.png' -File -ErrorAction SilentlyContinue)) {
    Remove-Item $old.FullName -Force -ErrorAction SilentlyContinue
  }
  if ($hc.logo) {
    $img = Get-HelpImage 'logo'
    if ($img) { try { [IO.File]::WriteAllBytes((Join-Path $HelpDir 'logo.png'), (Get-ScaledPng $img ([Math]::Min(976, $img.Width)) ([Math]::Min(976, $img.Width) * $img.Height / $img.Width))) } finally { $img.Dispose() } }
  }
  if (-not $hc.icon) { return $null }
  $img = Get-HelpImage 'icon'
  if (-not $img) { return $null }
  try {
    $sizes = @(16, 24, 32, 48, 64, 256)
    $pngs = @(foreach ($sz in $sizes) { , (Get-ScaledPng $img $sz $sz) })
    [IO.File]::WriteAllBytes((Join-Path $HelpDir 'icon.png'), (Get-ScaledPng $img 64 64))
  } finally { $img.Dispose() }
  # .ico with PNG frames (Windows Vista+); a new file name per version so Explorer's icon cache shows the new one
  $ms = New-Object IO.MemoryStream; $bw = New-Object IO.BinaryWriter $ms
  $bw.Write([uint16]0); $bw.Write([uint16]1); $bw.Write([uint16]$sizes.Count)
  $off = 6 + 16 * $sizes.Count
  for ($i = 0; $i -lt $sizes.Count; $i++) {
    $d = if ($sizes[$i] -ge 256) { 0 } else { $sizes[$i] }
    $bw.Write([byte]$d); $bw.Write([byte]$d); $bw.Write([byte]0); $bw.Write([byte]0)
    $bw.Write([uint16]1); $bw.Write([uint16]32); $bw.Write([uint32]$pngs[$i].Length); $bw.Write([uint32]$off)
    $off += $pngs[$i].Length
  }
  foreach ($p in $pngs) { $bw.Write($p) }
  $bw.Flush()
  $path = Join-Path $HelpDir ("icon-{0}.ico" -f ($hc.icon -replace '[^0-9A-Za-z]', ''))
  [IO.File]::WriteAllBytes($path, $ms.ToArray())
  return $path
}

function Update-Help {
  # configuration from the server (help_config over the channel); refresh files/shortcut on change or hourly
  $raw = [ItmChannel]::HelpConfig
  if (-not $raw) { return }
  $hc = $raw | ConvertFrom-Json
  $state = "$($hc.enabled)|$($hc.name)|$($hc.company)|$($hc.icon)|$($hc.logo)|$VERSION"
  if ($state -eq $script:HelpState -and ((Get-Date) - $script:HelpSynced).TotalMinutes -lt 60) { return }
  $script:HelpState = $state; $script:HelpSynced = Get-Date
  $desk = [Environment]::GetFolderPath('CommonDesktopDirectory')
  $vbs = Join-Path $HelpDir 'Hilfe.vbs'
  $shell = New-Object -ComObject WScript.Shell
  $wanted = Join-Path $desk ("{0}.lnk" -f $hc.name)
  foreach ($l in @(Get-ChildItem $desk -Filter '*.lnk' -ErrorAction SilentlyContinue)) {
    try { $sc = $shell.CreateShortcut($l.FullName); if ($sc.Arguments -like '*ITManager\help\Hilfe.vbs*' -and ($l.FullName -ne $wanted -or -not $hc.enabled)) { Remove-Item $l.FullName -Force } } catch { }
  }
  if (-not $hc.enabled) { return }
  New-Item -ItemType Directory -Force $HelpOut | Out-Null
  # help: users read/execute; outbox: users may create files (and read the answers)
  icacls $HelpDir /inheritance:r /grant:r '*S-1-5-18:(OI)(CI)F' '*S-1-5-32-544:(OI)(CI)F' '*S-1-5-32-545:(OI)(CI)RX' | Out-Null
  icacls $HelpOut /grant '*S-1-5-32-545:(OI)(CI)M' | Out-Null
  $utf8 = New-Object Text.UTF8Encoding $true
  [IO.File]::WriteAllText((Join-Path $HelpDir 'Hilfe.ps1'), $HelpUi, $utf8)
  [IO.File]::WriteAllText((Join-Path $HelpDir 'help.json'), (@{ company = $hc.company; name = $hc.name } | ConvertTo-Json -Compress), $utf8)
  $ico = Update-HelpImages $hc
  $ps = Join-Path $env:SystemRoot 'System32\WindowsPowerShell\v1.0\powershell.exe'
  [IO.File]::WriteAllText($vbs, ('CreateObject("WScript.Shell").Run """{0}"" -NoProfile -ExecutionPolicy Bypass -WindowStyle Hidden -File ""{1}""", 0, False' -f $ps, (Join-Path $HelpDir 'Hilfe.ps1')), (New-Object Text.ASCIIEncoding))
  $sc = $shell.CreateShortcut($wanted)
  $sc.TargetPath = Join-Path $env:SystemRoot 'System32\wscript.exe'
  $sc.Arguments = '"' + $vbs + '"'
  $sc.IconLocation = if ($ico) { "$ico,0" } else { (Join-Path $env:SystemRoot 'System32\shell32.dll') + ',23' }
  $sc.Description = "Problem an $($hc.company) melden"
  $sc.Save()
}

function Send-HelpReports {
  if (-not (Test-Path $HelpOut)) { return }
  foreach ($f in @(Get-ChildItem $HelpOut -Filter '*.json' -ErrorAction SilentlyContinue | Select-Object -First 5)) {
    $id = $f.BaseName
    if ($id -notmatch '^[0-9a-fA-F-]{36}$') { Remove-Item $f.FullName -Force -ErrorAction SilentlyContinue; continue }
    $sent = Join-Path $HelpOut "$id.sent"
    $ack = [ItmChannel]::TakeHelpAck($id)
    if ($ack) {
      $utf8 = New-Object Text.UTF8Encoding $false
      if ($ack.StartsWith('ok:')) { [IO.File]::WriteAllText((Join-Path $HelpOut "$id.ok"), $ack.Substring(3), $utf8) }
      else { [IO.File]::WriteAllText((Join-Path $HelpOut "$id.err"), $ack.Substring(4), $utf8) }
      Remove-Item $f.FullName, $sent, (Join-Path $HelpOut "$id.png") -Force -ErrorAction SilentlyContinue
      continue
    }
    if ((Test-Path $sent) -and ((Get-Date) - (Get-Item $sent).LastWriteTime).TotalSeconds -lt 60) { continue }
    if ($f.Length -gt 65536) { [IO.File]::WriteAllText((Join-Path $HelpOut "$id.err"), 'Meldung zu groß'); Remove-Item $f.FullName -Force; continue }
    try {
      $data = Get-Content $f.FullName -Raw -Encoding UTF8 | ConvertFrom-Json
      $owner = $null; try { $owner = (Get-Acl $f.FullName).Owner } catch { }
      if ($owner) { $data | Add-Member -Force -NotePropertyName user -NotePropertyValue $owner }
      [ItmChannel]::Send((@{ t = 'help'; ref = $id; data = $data } | ConvertTo-Json -Depth 4 -Compress))
      Set-Content $sent (Get-Date -Format o)
    } catch { }
  }
  Get-ChildItem $HelpOut -Include '*.ok', '*.err', '*.sent', '*.png' -Recurse -ErrorAction SilentlyContinue |
    Where-Object { $_.LastWriteTime -lt (Get-Date).AddDays(-1) } | Remove-Item -Force -ErrorAction SilentlyContinue
}

# ------------------------------------------------------------------ trigger checks (client-side, event-driven)
# Watch the Windows event log / a log file directly on this machine and report each matching occurrence over the
# channel the moment it is polled (every report interval). The definitions come from GET /api/agent/triggers.
$script:Triggers = @()
$script:TriggersSynced = [datetime]::MinValue

function Decode-Trig($v) {
  if (-not $v) { return '' }
  $v.Replace('%09', "`t").Replace('%0A', "`n").Replace('%0D', "`r").Replace('%25', '%')
}

function Update-Triggers($cfg) {
  $dirty = $false
  try { $dirty = [ItmChannel]::TriggersDirty } catch { }
  if (-not $dirty -and ((Get-Date) - $script:TriggersSynced).TotalMinutes -lt 60) { return }
  try { [ItmChannel]::TriggersDirty = $false } catch { }
  $script:TriggersSynced = Get-Date
  try {
    $text = Invoke-RestMethod -Uri ($cfg.url.TrimEnd('/') + '/api/agent/triggers') -Headers @{ Authorization = "Bearer $($cfg.token)" } -TimeoutSec 20 -UseBasicParsing
  } catch { return }
  if ($text -is [byte[]]) { $text = [Text.Encoding]::UTF8.GetString($text) }
  $old = @{}; foreach ($t in $script:Triggers) { $old["$($t.id)"] = $t }
  $new = @()
  foreach ($line in ("$text" -split "`n")) {
    if (-not $line.Trim()) { continue }
    $d = @{}
    foreach ($part in ($line -split "`t")) { $i = $part.IndexOf('='); if ($i -ge 0) { $d[$part.Substring(0, $i)] = Decode-Trig $part.Substring($i + 1) } }
    if (-not $d.ContainsKey('id')) { continue }
    $sig = (($d.GetEnumerator() | Sort-Object Name | ForEach-Object { "$($_.Name)=$($_.Value)" }) -join "`t")
    $prev = $old["$($d.id)"]
    if ($prev -and $prev.sig -eq $sig) { $new += $prev; continue }  # unchanged: keep the high-water marks
    $new += [pscustomobject]@{ id = [int]$d.id; cfg = $d; sig = $sig; rid = [int64]0; pos = $null; baselined = $false }
  }
  $script:Triggers = $new
}

function Trig-TextOk($d, $text) {
  if (-not $d.match) { return $true }
  if ($d.mode -eq 're') { try { return [regex]::IsMatch("$text", $d.match, [Text.RegularExpressions.RegexOptions]::IgnoreCase) } catch { return $true } }
  return ("$text".ToLower().Contains($d.match.ToLower()))
}

function Send-TrigEvent($t, $title, $detail) {
  if (-not $title) { $title = $t.cfg.name }
  $title = "$title".Trim(); if ($title.Length -gt 300) { $title = $title.Substring(0, 300) }
  $name = $t.cfg.name
  $full = if ($title -eq $name) { $title } else { $name + ': ' + $title }
  $sev = if ($t.cfg.sev -eq 'crit') { 'crit' } else { 'warn' }
  if ($detail -and $detail.Length -gt 4000) { $detail = $detail.Substring(0, 4000) }
  $msg = @{ t = 'event'; check_id = $t.id; severity = $sev; title = $full; detail = $detail; source = $t.cfg.src } | ConvertTo-Json -Compress
  try { [ItmChannel]::Send($msg) } catch { }
}

function Poll-WinEvent($t) {
  $d = $t.cfg
  $fh = @{ LogName = $(if ($d.channel) { $d.channel } else { 'System' }) }
  if ($d.ids) { $ids = @($d.ids -split ',' | ForEach-Object { $_.Trim() } | Where-Object { $_ -match '^\d+$' } | ForEach-Object { [int]$_ }); if ($ids.Count) { $fh.Id = $ids } }
  if ($d.providers) { $pr = @($d.providers -split ',' | ForEach-Object { $_.Trim() } | Where-Object { $_ }); if ($pr.Count) { $fh.ProviderName = $pr } }
  if ($d.levels) { $lv = @($d.levels -split ',' | ForEach-Object { $_.Trim() } | Where-Object { $_ -match '^\d+$' } | ForEach-Object { [int]$_ }); if ($lv.Count) { $fh.Level = $lv } }
  if (-not $t.baselined) {
    $last = Get-WinEvent -FilterHashtable $fh -MaxEvents 1 -ErrorAction SilentlyContinue
    $t.rid = if ($last) { [int64]$last.RecordId } else { [int64]0 }
    $t.baselined = $true
    return
  }
  $fh.StartTime = (Get-Date).AddMinutes(-15)
  $evs = @(Get-WinEvent -FilterHashtable $fh -MaxEvents 200 -ErrorAction SilentlyContinue | Where-Object { [int64]$_.RecordId -gt $t.rid })
  if (-not $evs.Count) { return }
  $max = $t.rid
  foreach ($e in ($evs | Sort-Object RecordId)) {
    if ([int64]$e.RecordId -gt $max) { $max = [int64]$e.RecordId }
    $m = ''; try { $m = $e.Message } catch { }
    if (-not (Trig-TextOk $d $m)) { continue }
    $title = if ($m) { (("$m" -split "`r?`n")[0]) } else { "$($e.ProviderName) Ereignis $($e.Id)" }
    $detail = "Protokoll: $($fh.LogName)`r`nQuelle: $($e.ProviderName)`r`nEreignis-ID: $($e.Id)" + $(if ($m) { "`r`n`r`n$m" } else { '' })
    Send-TrigEvent $t $title $detail
  }
  $t.rid = $max
}

function Poll-Logfile($t) {
  $path = $t.cfg.path
  if (-not $path) { return }
  if (-not (Test-Path -LiteralPath $path)) { $t.pos = $null; return }
  $len = (Get-Item -LiteralPath $path).Length
  if ($t.pos -eq $null) { $t.pos = $len; return }   # baseline: only new lines from now on
  if ($len -lt $t.pos) { $t.pos = [int64]0 }         # truncated / rotated
  if ($len -le $t.pos) { return }
  $text = ''
  $fs = [IO.File]::Open($path, 'Open', 'Read', 'ReadWrite')
  try { $fs.Seek([int64]$t.pos, 'Begin') | Out-Null; $sr = New-Object IO.StreamReader($fs); $text = $sr.ReadToEnd(); $t.pos = $fs.Position } finally { $fs.Close() }
  foreach ($line in ("$text" -split "`r?`n")) {
    if (-not $line) { continue }
    if (Trig-TextOk $t.cfg $line) { $ln = if ($line.Length -gt 200) { $line.Substring(0, 200) } else { $line }; Send-TrigEvent $t $ln $line }
  }
}

function Poll-Triggers {
  foreach ($t in $script:Triggers) {
    try {
      if ($t.cfg.src -eq 'winevent') { Poll-WinEvent $t }
      elseif ($t.cfg.src -eq 'logfile') { Poll-Logfile $t }
    } catch { }
  }
}

# ------------------------------------------------------------------ tray icon (status, restart, log) for logged-on users
# Tray.ps1 runs as the user (HKLM Run key at logon; the agent starts it in sessions that have none). It only reads
# tray\status.json and log\agent.log; "Agent neu starten" runs the task \ITManager\AgentRestart, which users may start
# but not change – it runs as SYSTEM.
$TrayDir = Join-Path $Base 'tray'
$script:TrayChecked = [datetime]::MinValue

$TrayUi = @'
Add-Type -AssemblyName System.Windows.Forms, System.Drawing
$lock = New-Object Threading.Mutex($false, 'Local\ITManagerTray')
try { if (-not $lock.WaitOne(0)) { exit } } catch [Threading.AbandonedMutexException] { }
[Windows.Forms.Application]::EnableVisualStyles()
$dir = Split-Path -Parent $MyInvocation.MyCommand.Path
$base = Split-Path -Parent $dir
$self = $MyInvocation.MyCommand.Path
$selfStamp = (Get-Item $self).LastWriteTimeUtc
$statusFile = Join-Path $dir 'status.json'
$logFile = Join-Path $base 'log\agent.log'
$helpVbs = Join-Path $base 'help\Hilfe.vbs'

function Read-Status { try { Get-Content $statusFile -Raw -Encoding UTF8 | ConvertFrom-Json } catch { $null } }
function Get-Now { [DateTimeOffset]::UtcNow.ToUnixTimeSeconds() }
function Format-Ts($ts) { if ($ts) { [DateTimeOffset]::FromUnixTimeSeconds([int64]$ts).LocalDateTime.ToString('dd.MM.yyyy HH:mm:ss') } else { '–' } }
function Get-State($s) {
  if (-not $s) { return @('red', 'Agent läuft nicht') }
  if ((Get-Now) - [int64]$s.ts -gt 120) { return @('red', 'Agent reagiert nicht') }
  if ($s.connected -or ($s.last_report -and (Get-Now) - [int64]$s.last_report -lt 60)) { return @('green', 'Verbunden') }
  return @('yellow', 'Keine Verbindung zum Server')
}

# one icon per state: the brand icon (if any) with a coloured dot, otherwise just the dot
$brand = $null
try { $brand = New-Object Drawing.Bitmap (New-Object IO.MemoryStream (, [IO.File]::ReadAllBytes((Join-Path $base 'help\icon.png')))) } catch { }
$colors = @{ green = [Drawing.Color]::FromArgb(34, 197, 94); yellow = [Drawing.Color]::FromArgb(234, 179, 8); red = [Drawing.Color]::FromArgb(239, 68, 68) }
$icons = @{}
foreach ($k in $colors.Keys) {
  $sz = [Windows.Forms.SystemInformation]::SmallIconSize.Width
  $bmp = New-Object Drawing.Bitmap $sz, $sz
  $g = [Drawing.Graphics]::FromImage($bmp); $g.SmoothingMode = 'AntiAlias'; $g.InterpolationMode = 'HighQualityBicubic'
  if ($brand) {
    $g.DrawImage($brand, 0, 0, $sz, $sz)
    $d = [int][Math]::Round($sz * 0.56); $o = $sz - $d
    $g.FillEllipse((New-Object Drawing.SolidBrush ([Drawing.Color]::White)), $o - 1, $o - 1, $d + 1, $d + 1)
    $g.FillEllipse((New-Object Drawing.SolidBrush $colors[$k]), $o, $o, $d - 1, $d - 1)
  } else {
    $g.FillEllipse((New-Object Drawing.SolidBrush $colors[$k]), 1, 1, $sz - 3, $sz - 3)
    $g.DrawEllipse((New-Object Drawing.Pen ([Drawing.Color]::FromArgb(60, 0, 0, 0))), 1, 1, $sz - 3, $sz - 3)
  }
  $g.Dispose()
  $icons[$k] = [Drawing.Icon]::FromHandle($bmp.GetHicon())
}

$ni = New-Object Windows.Forms.NotifyIcon
$menu = New-Object Windows.Forms.ContextMenuStrip
function Add-Item($text, $action, [bool]$bold = $false) {
  $i = New-Object Windows.Forms.ToolStripMenuItem $text
  if ($action) { $i.Add_Click($action) } else { $i.Enabled = $false }
  if ($bold) { $i.Font = New-Object Drawing.Font($i.Font, [Drawing.FontStyle]::Bold) }
  [void]$menu.Items.Add($i); $i
}
$miTitle = Add-Item 'IT-Manager-Agent' $null $true
$miState = Add-Item '' $null
$miSeen = Add-Item '' $null
[void]$menu.Items.Add((New-Object Windows.Forms.ToolStripSeparator))
$showStatus = {
  $s = Read-Status; $st = Get-State $s
  $lines = @("Status: $($st[1])")
  if ($s) {
    $lines += "Computer: $($s.computer)", "Server: $($s.server)", "Agent-Version: $($s.version)", "Läuft seit: $(Format-Ts $s.started)",
      "Letzte Meldung an den Server: $(Format-Ts $s.last_report)"
    if ($s.last_error) { $lines += '', "Letzter Fehler ($(Format-Ts $s.last_error.ts)):", $s.last_error.msg }
  }
  [void][Windows.Forms.MessageBox]::Show(($lines -join "`r`n"), $miTitle.Text, 'OK', $(if ($st[0] -eq 'green') { 'Information' } else { 'Warning' }))
}
$miStatus = Add-Item 'Status anzeigen …' $showStatus
$miStatus.Font = New-Object Drawing.Font($miStatus.Font, [Drawing.FontStyle]::Bold)
[void](Add-Item 'Agent neu starten' {
  try {
    $svc = New-Object -ComObject Schedule.Service; $svc.Connect()
    [void]$svc.GetFolder('\ITManager').GetTask('AgentRestart').Run($null)
    $ni.ShowBalloonTip(4000, $miTitle.Text, 'Der Agent wird neu gestartet. Das dauert etwa eine halbe Minute.', 'Info')
  } catch {
    [void][Windows.Forms.MessageBox]::Show("Der Agent konnte nicht neu gestartet werden:`r`n$($_.Exception.Message)", $miTitle.Text, 'OK', 'Error')
  }
})
[void](Add-Item 'Fehlerprotokoll anzeigen' {
  if (Test-Path $logFile) { Start-Process notepad.exe -ArgumentList ('"' + $logFile + '"') }
  else { [void][Windows.Forms.MessageBox]::Show('Es gibt noch kein Protokoll.', $miTitle.Text, 'OK', 'Information') }
})
$miHelp = Add-Item 'Problem melden …' { Start-Process wscript.exe -ArgumentList ('"' + $helpVbs + '"') }
$ni.ContextMenuStrip = $menu
$ni.Add_MouseDoubleClick($showStatus)

function Update-Tray {
  $s = Read-Status; $st = Get-State $s
  $title = if ($s.company) { "$($s.company) – Agent" } else { 'IT-Manager-Agent' }
  $miTitle.Text = $title
  $miState.Text = "Status: $($st[1])"
  $miSeen.Text = if ($s.last_report) { "Letzte Meldung: $(Format-Ts $s.last_report)" } else { 'Letzte Meldung: –' }
  $miHelp.Visible = Test-Path $helpVbs
  $tip = "$title`n$($st[1])"
  $ni.Text = if ($tip.Length -gt 63) { $tip.Substring(0, 63) } else { $tip }
  $ni.Icon = $icons[$st[0]]
}
Update-Tray
$ni.Visible = $true

$timer = New-Object Windows.Forms.Timer
$timer.Interval = 5000
$timer.Add_Tick({
  # the agent replaced this script (new version): start the new one and leave
  $now = (Get-Item $self -ErrorAction SilentlyContinue).LastWriteTimeUtc
  if ($now -and $now -ne $selfStamp) {
    $timer.Stop(); $ni.Visible = $false; $ni.Dispose()
    try { $lock.ReleaseMutex() } catch { }
    Start-Process wscript.exe -ArgumentList ('"' + (Join-Path $dir 'Tray.vbs') + '"')
    [Windows.Forms.Application]::Exit(); return
  }
  Update-Tray
})
$timer.Start()
[Windows.Forms.Application]::Run()
'@

function Write-TrayFile($name, $content, $enc) {
  $p = Join-Path $TrayDir $name
  if ((Test-Path $p) -and [IO.File]::ReadAllText($p) -eq $content) { return }
  [IO.File]::WriteAllText($p, $content, $enc)
}

function Install-Tray {
  New-Item -ItemType Directory -Force $TrayDir | Out-Null
  icacls $TrayDir /inheritance:r /grant:r '*S-1-5-18:(OI)(CI)F' '*S-1-5-32-544:(OI)(CI)F' '*S-1-5-32-545:(OI)(CI)RX' | Out-Null
  Write-TrayFile 'Tray.ps1' $TrayUi (New-Object Text.UTF8Encoding $true)
  $ps = Join-Path $env:SystemRoot 'System32\WindowsPowerShell\v1.0\powershell.exe'
  Write-TrayFile 'Tray.vbs' ('CreateObject("WScript.Shell").Run """{0}"" -NoProfile -ExecutionPolicy Bypass -STA -WindowStyle Hidden -File ""{1}""", 0, False' -f $ps, (Join-Path $TrayDir 'Tray.ps1')) (New-Object Text.ASCIIEncoding)
  $run = '"' + (Join-Path $env:SystemRoot 'System32\wscript.exe') + '" "' + (Join-Path $TrayDir 'Tray.vbs') + '"'
  Set-ItemProperty 'HKLM:\SOFTWARE\Microsoft\Windows\CurrentVersion\Run' -Name 'ITManagerTray' -Value $run
  # restart task: SYSTEM, users may read and run it (GRGX), only SYSTEM/administrators may change it
  $svc = New-Object -ComObject Schedule.Service; $svc.Connect()
  $td = $svc.NewTask(0)
  $td.RegistrationInfo.Description = 'IT-Manager-Agent neu starten (Tray-Symbol)'
  $td.Principal.UserId = 'S-1-5-18'; $td.Principal.LogonType = 5; $td.Principal.RunLevel = 1
  $td.Settings.MultipleInstances = 2; $td.Settings.ExecutionTimeLimit = 'PT5M'; $td.Settings.AllowDemandStart = $true
  $td.Settings.DisallowStartIfOnBatteries = $false; $td.Settings.StopIfGoingOnBatteries = $false
  $a = $td.Actions.Create(0); $a.Path = $ps
  $a.Arguments = '-NoProfile -NonInteractive -ExecutionPolicy Bypass -File "' + (Join-Path $Base 'itm-agent.ps1') + '" -RestartAgent'
  [void]$svc.GetFolder('\ITManager').RegisterTaskDefinition('AgentRestart', $td, 6, 'SYSTEM', $null, 5, 'D:(A;;FA;;;SY)(A;;FA;;;BA)(A;;GRGX;;;AU)')
}

# start the tray in every desktop session that has none (logged on before the install, or the tray ended)
function Start-TraySessions {
  $vbs = Join-Path $TrayDir 'Tray.vbs'
  $have = @(Get-CimInstance Win32_Process -Filter "Name='powershell.exe'" -OperationTimeoutSec 20 |
    Where-Object { $_.CommandLine -like '*\tray\Tray.ps1*' } | ForEach-Object { $_.SessionId })
  foreach ($p in @(Get-CimInstance Win32_Process -Filter "Name='explorer.exe'" -OperationTimeoutSec 20)) {
    if ($have -contains $p.SessionId) { continue }
    $o = Invoke-CimMethod -InputObject $p -MethodName GetOwner -OperationTimeoutSec 10 -ErrorAction SilentlyContinue
    if (-not $o -or $o.ReturnValue -ne 0 -or -not $o.User) { continue }
    $name = "Tray-$($p.SessionId)"
    try {
      $a = New-ScheduledTaskAction -Execute (Join-Path $env:SystemRoot 'System32\wscript.exe') -Argument ('"' + $vbs + '"')
      $pr = New-ScheduledTaskPrincipal -UserId "$($o.Domain)\$($o.User)" -LogonType Interactive -RunLevel Limited
      Register-ScheduledTask -TaskPath '\ITManager\' -TaskName $name -Action $a -Principal $pr -Force -ErrorAction Stop | Out-Null
      Start-ScheduledTask -TaskPath '\ITManager\' -TaskName $name -ErrorAction Stop
      Start-Sleep -Seconds 3
    } catch { Set-AgentError "Tray-Symbol für $($o.Domain)\$($o.User) nicht gestartet: $($_.Exception.Message)" }
    finally { Unregister-ScheduledTask -TaskPath '\ITManager\' -TaskName $name -Confirm:$false -ErrorAction SilentlyContinue }
    $have += $p.SessionId
  }
}

function Write-TrayStatus($connected) {
  $company = $null
  try { if ('ItmChannel' -as [type]) { $company = ([ItmChannel]::HelpConfig | ConvertFrom-Json).company } } catch { }
  $st = @{ ts = (Get-Epoch (Get-Date)); version = $VERSION; computer = $env:COMPUTERNAME; server = $script:ServerHost
           started = $script:Started; connected = [bool]$connected; last_report = $script:LastReport; last_error = $script:LastError
           company = $company }
  try { [IO.File]::WriteAllText((Join-Path $TrayDir 'status.json'), ($st | ConvertTo-Json -Compress), (New-Object Text.UTF8Encoding $false)) } catch { }
}

# One agent per machine (named mutex) plus a heartbeat file the loop touches every round. The scheduled task starts a
# new instance every 5 minutes: it leaves at once while the running agent is alive, but replaces one whose heartbeat
# is older than 5 minutes – e.g. hung in WMI right after a Windows update reboot.
$Heartbeat = Join-Path $Base 'agent.heartbeat'
function Test-AgentProcess([int]$id) {
  # the PID in the heartbeat file may belong to another program after a reboot – only ever touch a running agent
  if (-not $id -or $id -eq $PID) { return $false }
  $p = Get-CimInstance Win32_Process -Filter "ProcessId=$id" -OperationTimeoutSec 15
  return [bool]($p -and $p.CommandLine -like '*itm-agent.ps1*-Config*')
}
function Enter-AgentLock {
  Trace-Start 'Sperre: Mutex anlegen'
  $m = New-Object Threading.Mutex($false, 'Global\ITManagerAgent')
  $got = $false
  try { $got = $m.WaitOne(0) } catch [Threading.AbandonedMutexException] { $got = $true }
  Trace-Start "Sperre: sofort frei = $got"
  # the previous agent may just be ending (restart, update, installer): give it a moment to release the lock
  if (-not $got) { try { $got = $m.WaitOne(15000) } catch [Threading.AbandonedMutexException] { $got = $true }; Trace-Start "Sperre: nach Wartezeit frei = $got" }
  if (-not $got) {
    $hb = Get-Item $Heartbeat -ErrorAction SilentlyContinue
    $old = 0; try { [void][int]::TryParse(([IO.File]::ReadAllText($Heartbeat)).Trim(), [ref]$old) } catch { }
    $age = if ($hb) { ((Get-Date) - $hb.LastWriteTime).TotalSeconds } else { 99999 }
    $alive = Test-AgentProcess $old
    if ($alive -and $age -lt 300) { exit 0 }  # normal case: the agent is running – this was just the 5-minute check
    if ($alive) {
      Write-AgentLog "Agent (PID $old) meldet sich seit $([int]($age / 60)) Minuten nicht – wird beendet und ersetzt"
      Stop-Process -Id $old -Force -ErrorAction SilentlyContinue
    } else {
      Write-AgentLog "Sperre belegt, aber kein laufender Agent gefunden (Heartbeat-PID $old, Alter $([int]$age) s) – warte auf Freigabe"
    }
    try { $got = $m.WaitOne(30000) } catch [Threading.AbandonedMutexException] { $got = $true }
    if (-not $got) {
      $holders = @(Get-CimInstance Win32_Process -Filter "Name='powershell.exe'" -OperationTimeoutSec 15 |
        Where-Object { $_.CommandLine -like '*itm-agent*' -and $_.ProcessId -ne $PID } | ForEach-Object { "$($_.ProcessId): $($_.CommandLine)" })
      Write-AgentLog ("Sperre nicht frei – Start abgebrochen. Weitere Agent-Prozesse: " + $(if ($holders) { $holders -join ' | ' } else { 'keine' }))
      exit 1
    }
  }
  $script:AgentLock = $m
  Write-Heartbeat
  Trace-Start 'Sperre erhalten, Heartbeat geschrieben'
}
function Write-Heartbeat { try { [IO.File]::WriteAllText($Heartbeat, "$PID") } catch { } }

# tasks registered by older versions use IgnoreNew – a hung instance then blocked every restart
function Repair-AgentTask {
  try {
    $t = Get-ScheduledTask -TaskPath '\ITManager\' -TaskName 'Agent' -ErrorAction Stop
    if ([string]$t.Settings.MultipleInstances -ne 'Parallel') {
      $t.Settings.MultipleInstances = 'Parallel'
      Set-ScheduledTask -InputObject $t -ErrorAction Stop | Out-Null
    }
  } catch { }
}

# after a self-update: start the new version right away instead of waiting up to 5 minutes for the task
function Restart-Agent($cfgPath) {
  try { $script:AgentLock.ReleaseMutex() } catch { }
  Start-Process -FilePath 'powershell.exe' -WindowStyle Hidden -ArgumentList @('-NoProfile', '-NonInteractive', '-ExecutionPolicy', 'Bypass',
    '-File', ('"' + (Join-Path $Base 'itm-agent.ps1') + '"'), '-Config', ('"' + $cfgPath + '"'))
  exit 0
}

function Invoke-Loop($cfgPath) {
  Trace-Start 'Invoke-Loop'
  Enter-AgentLock
  Write-AgentLog "Agent $VERSION gestartet (PID $PID)"
  Trace-Start 'Protokoll geschrieben, prüfe Aufgabe'
  Repair-AgentTask
  Trace-Start 'Aufgabe geprüft, lese Konfiguration'
  $cfg = Get-Content $cfgPath -Raw | ConvertFrom-Json
  $script:Started = Get-Epoch (Get-Date); $script:LastReport = $null
  try { $script:ServerHost = ([uri]$cfg.url).Host } catch { $script:ServerHost = $cfg.url }
  Trace-Start "Konfiguration gelesen (Server $($script:ServerHost)), richte Tray ein"
  try { Install-Tray } catch { Set-AgentError "Tray-Symbol konnte nicht eingerichtet werden: $($_.Exception.Message)" }
  Write-TrayStatus $false
  Trace-Start 'Tray eingerichtet, starte Kanal'
  [Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12
  $interval = [int]$cfg.interval; if ($interval -lt 5) { $interval = 10 }
  $channel = $false
  if ($cfg.channel -ne $false) {
    try {
      if (-not ('ItmChannel' -as [type])) { Trace-Start 'Kanal: C# kompilieren'; Add-Type -TypeDefinition $ChannelSource -Language CSharp; Trace-Start 'Kanal: kompiliert' }
      $allow = -not ($cfg.allow_commands -eq $false)
      [ItmChannel]::Start($cfg.url, $cfg.token, ($cfg.verify_tls -ne $false), [string]$cfg.pin, $allow, $VERSION)
      $channel = $true
      for ($i = 0; $i -lt 20 -and -not [ItmChannel]::Connected; $i++) { Start-Sleep -Milliseconds 500 }
    } catch { Set-AgentError "Kanal nicht verfügbar: $($_.Exception.Message)" }
  } elseif ($cfg.verify_tls -eq $false) { [Net.ServicePointManager]::ServerCertificateValidationCallback = { $true } }
  Trace-Start "Kanal gestartet (verbunden: $($channel -and [ItmChannel]::Connected)), erste Messung"
  $prev = Get-NetBytes
  Start-Sleep -Seconds 1
  $wasConnected = $null
  while ($true) {
    $start = Get-Date
    Write-Heartbeat
    if ($channel) {
      $c = [ItmChannel]::Connected
      if ($c -ne $wasConnected) {
        if ($c) { Write-AgentLog "Verbunden mit $($script:ServerHost)" }
        elseif ($wasConnected -ne $null -or [ItmChannel]::LastError) {
          $why = [ItmChannel]::LastError
          Write-AgentLog ("Keine Verbindung zum Server" + $(if ($why) { ": $why" } else { "" }))
          if ($why) { $script:LastError = @{ msg = "Verbindung: $why"; ts = (Get-Epoch (Get-Date)) } }
        }
        $wasConnected = $c
      }
    }
    try {
      if ($TraceStart) { Trace-Start 'Messung' }
      $r = Get-Snapshot $prev
      if ($TraceStart) { Trace-Start 'Messung fertig, sende'; $TraceStart = $false }  # trace only the first round
      $prev = $r.net
      $json = $r.snap | ConvertTo-Json -Depth 6 -Compress
      $latest = $null
      if ($channel -and [ItmChannel]::Report($json)) {
        $script:LastReport = Get-Epoch (Get-Date)
        $interval = [ItmChannel]::Interval; $latest = [ItmChannel]::Latest
        if ([ItmChannel]::Pin -and [ItmChannel]::Pin -ne $cfg.pin) { $cfg | Add-Member -Force pin ([ItmChannel]::Pin); Save-Config $cfgPath $cfg }
      } else {
        $resp = Invoke-RestMethod -Uri ($cfg.url.TrimEnd("/") + "/api/agent/report") -Method Post -Body ([Text.Encoding]::UTF8.GetBytes($json)) `
          -ContentType "application/json; charset=utf-8" -Headers @{ Authorization = "Bearer $($cfg.token)" } -TimeoutSec 20 -UseBasicParsing
        $script:LastReport = Get-Epoch (Get-Date)
        if ($resp.interval) { $interval = [int]$resp.interval }
        $latest = $resp.agent_version
      }
      if ($latest -and $latest -ne $VERSION -and $cfg.auto_update -ne $false) {
        # self-update: fetch the new script, replace it and exit – the scheduled task restarts the agent
        $new = Invoke-WebRequest -Uri ($cfg.url.TrimEnd("/") + "/api/agent/script?platform=windows") -UseBasicParsing -TimeoutSec 30
        if ($new.Content -match '\$VERSION = "') {
          Set-Content -Path (Join-Path $Base "itm-agent.ps1") -Value $new.Content -Encoding UTF8
          Write-AgentLog "Update von $VERSION auf $latest – Neustart"
          Restart-Agent $cfgPath
        }
      }
    } catch { Set-AgentError "Meldung an den Server fehlgeschlagen: $($_.Exception.Message)" }
    if ($channel -and [ItmChannel]::Connected) { try { Update-Help; Send-HelpReports } catch { }; try { Update-Triggers $cfg; Poll-Triggers } catch { } }
    Write-TrayStatus ($channel -and [ItmChannel]::Connected)
    if (((Get-Date) - $script:TrayChecked).TotalMinutes -ge 5) {
      $script:TrayChecked = Get-Date
      try { Start-TraySessions } catch { Set-AgentError "Tray-Symbol: $($_.Exception.Message)" }
    }
    $sleep = $interval - ((Get-Date) - $start).TotalSeconds
    if ($sleep -gt 0) { Start-Sleep -Milliseconds ([int]($sleep * 1000)) }
  }
}

function Invoke-Enroll($url, $token, [bool]$insecure) {
  [Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12
  if ($insecure) { [Net.ServicePointManager]::ServerCertificateValidationCallback = { $true } }
  $os = Get-CimInstance Win32_OperatingSystem
  $ip = (Get-NetIPConfiguration | Where-Object { $_.IPv4DefaultGateway } | Select-Object -First 1).IPv4Address.IPAddress
  $body = @{ token = $token; hostname = $env:COMPUTERNAME; fqdn = ([Net.Dns]::GetHostEntry($env:COMPUTERNAME)).HostName
             machine_id = (Get-ItemProperty "HKLM:\SOFTWARE\Microsoft\Cryptography").MachineGuid; platform = "windows"
             os = $os.Caption; ip = $ip; version = $VERSION } | ConvertTo-Json
  try {
    $r = Invoke-RestMethod -Uri ($url.TrimEnd("/") + "/api/agent/enroll") -Method Post -Body ([Text.Encoding]::UTF8.GetBytes($body)) `
      -ContentType "application/json; charset=utf-8" -UseBasicParsing -TimeoutSec 30
  } catch {
    $msg = $_.ErrorDetails.Message; try { $msg = ($msg | ConvertFrom-Json).detail } catch {}
    Write-Host "Registrierung fehlgeschlagen: $msg" -ForegroundColor Red; exit 2
  }
  New-Item -ItemType Directory -Force -Path $Base | Out-Null
  $cfg = [pscustomobject]@{ url = $url.TrimEnd("/"); token = $r.agent_token; interval = $r.interval; verify_tls = -not $insecure
                            channel = $true; allow_commands = -not $r.monitor_only; auto_update = $true }
  Save-Config (Join-Path $Base "agent.json") $cfg
  $note = if ($r.pending) { " – wartet auf Freigabe im IT-Manager" } else { "" }
  Write-Host "Registriert als $($r.name) (Host $($r.host_id))$note" -ForegroundColor Green
}

if ($ScanUpdates) {
  $r = Invoke-ScanUpdates
  if ($r.error) { Write-Output "Fehler bei der Suche: $($r.error)"; exit 1 }
  Write-Output "$(@($r.items).Count) ausstehende Update(s):"
  foreach ($i in $r.items) { Write-Output ("  {0}{1}  {2}" -f ($(if ($i.security) { "[Sicherheit] " } else { "" })), $i.new, $i.name) }
  exit 0
}
if ($InstallUpdates) { $script:rc = 1; Invoke-InstallUpdates $SecurityOnly.IsPresent; exit $script:rc }
if ($Enroll) { Invoke-Enroll $Enroll $Token $Insecure.IsPresent; exit 0 }
if ($RestartAgent) {
  Write-AgentLog "Neustart über das Tray-Symbol angefordert"
  $old = 0; try { [void][int]::TryParse(([IO.File]::ReadAllText($Heartbeat)).Trim(), [ref]$old) } catch { }
  if (Test-AgentProcess $old) { Stop-Process -Id $old -Force -ErrorAction SilentlyContinue; Wait-Process -Id $old -Timeout 15 -ErrorAction SilentlyContinue }
  Start-ScheduledTask -TaskPath '\ITManager\' -TaskName 'Agent'
  exit 0
}
if ($Config) { Invoke-Loop $Config; exit 0 }
# default / -Once: two network samples one second apart
$n = Get-NetBytes
Start-Sleep -Seconds 1
(Get-Snapshot $n).snap | ConvertTo-Json -Depth 6 -Compress
