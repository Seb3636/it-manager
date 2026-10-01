<#
  IT-Manager agent for Windows (PowerShell 5.1+). Same snapshot format as the Linux agent.

  itm-agent.ps1 -Once                 print one JSON snapshot (agentless SSH polling)
  itm-agent.ps1 -Config <file>        push snapshots to the IT-Manager server in a loop (scheduled task)
  itm-agent.ps1 -ScanUpdates          search Windows Update, write cache (runs as SYSTEM task)
  itm-agent.ps1 -InstallUpdates [-SecurityOnly]   download + install pending updates (as SYSTEM)
#>
param([switch]$Once, [string]$Config, [switch]$ScanUpdates, [switch]$InstallUpdates, [switch]$SecurityOnly)

$VERSION = "1.0.0"
$ErrorActionPreference = "SilentlyContinue"
$ProgressPreference = "SilentlyContinue"
try { [Console]::OutputEncoding = [Text.Encoding]::UTF8 } catch {}
$Base = Join-Path $env:ProgramData "ITManager"
$UpdCache = Join-Path $Base "updates.json"
$SecurityCats = @("0fa1201d-4330-4fa8-8ae9-b877473b6441", "e6cf1350-c01b-414d-a61f-263d14d133b4")  # Security / Critical

function Get-Epoch($d) { if ($d) { [int64]([DateTimeOffset]$d).ToUnixTimeSeconds() } else { $null } }

function Test-Admin {
  ([Security.Principal.WindowsPrincipal][Security.Principal.WindowsIdentity]::GetCurrent()).IsInRole(
    [Security.Principal.WindowsBuiltInRole]::Administrator)
}

function Get-NetBytes {
  $rx = 0; $tx = 0
  foreach ($n in (Get-CimInstance Win32_PerfRawData_Tcpip_NetworkInterface)) {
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

function Get-Snapshot($prevNet) {
  $os = Get-CimInstance Win32_OperatingSystem
  $cs = Get-CimInstance Win32_ComputerSystem
  $cpus = @(Get-CimInstance Win32_Processor)
  $cpu = ($cpus | Measure-Object -Property LoadPercentage -Average).Average
  $queue = (Get-CimInstance Win32_PerfFormattedData_PerfOS_System).ProcessorQueueLength
  $total = [double]$os.TotalVisibleMemorySize * 1024; $free = [double]$os.FreePhysicalMemory * 1024
  $pf = @(Get-CimInstance Win32_PageFileUsage)
  $swapT = [double](($pf | Measure-Object AllocatedBaseSize -Sum).Sum) * 1MB
  $swapU = [double](($pf | Measure-Object CurrentUsage -Sum).Sum) * 1MB
  $disks = @(foreach ($d in (Get-CimInstance Win32_LogicalDisk -Filter "DriveType=3")) {
    if ($d.Size -gt 0) {
      $used = [double]$d.Size - [double]$d.FreeSpace
      @{ mount = $d.DeviceID; fs = $d.FileSystem; total = [double]$d.Size; used = $used; free = [double]$d.FreeSpace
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
  $failed = @(Get-CimInstance Win32_Service -Filter "StartMode='Auto' AND State='Stopped'" |
    Where-Object { $_.ExitCode -ne 0 -and $_.ExitCode -ne 1077 } | ForEach-Object { $_.Name })
  $uptime = ((Get-Date) - $os.LastBootUpTime).TotalSeconds
  $snap = @{
    agent_version = $VERSION; platform = "windows"; hostname = $env:COMPUTERNAME
    os = "$($os.Caption) ($($os.Version))".Replace("Microsoft ", ""); kernel = "Build $($os.BuildNumber)"; arch = $os.OSArchitecture
    cpu_model = ($cpus[0].Name -replace "\s+", " ").Trim(); cpu_count = [int](($cpus | Measure-Object NumberOfLogicalProcessors -Sum).Sum)
    uptime = $uptime; cpu = [double]$cpu; load = @([double]$queue, [double]$queue, [double]$queue)
    mem = @{ total = $total; used = $total - $free; available = $free; percent = [math]::Round(($total - $free) / $total * 100, 1)
             swap_total = $swapT; swap_used = $swapU }
    disks = $disks; net = $rate; temp = $null
    docker = @{ containers = @() }; failed_units = $failed; updates = (Get-Updates)
    domain = $cs.Domain; manufacturer = $cs.Manufacturer; model = $cs.Model
    ts = (Get-Epoch (Get-Date))
  }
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

function Invoke-Loop($cfgPath) {
  $cfg = Get-Content $cfgPath -Raw | ConvertFrom-Json
  [Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12
  if ($cfg.verify_tls -eq $false) { [Net.ServicePointManager]::ServerCertificateValidationCallback = { $true } }
  $url = $cfg.url.TrimEnd("/") + "/api/agent/report"
  $interval = [int]$cfg.interval; if ($interval -lt 5) { $interval = 10 }
  $prev = Get-NetBytes
  Start-Sleep -Seconds 1
  while ($true) {
    $start = Get-Date
    try {
      $r = Get-Snapshot $prev
      $prev = $r.net
      $body = [Text.Encoding]::UTF8.GetBytes(($r.snap | ConvertTo-Json -Depth 6 -Compress))
      $resp = Invoke-RestMethod -Uri $url -Method Post -Body $body -ContentType "application/json; charset=utf-8" `
        -Headers @{ Authorization = "Bearer $($cfg.token)" } -TimeoutSec 20 -UseBasicParsing
      if ($resp.interval) { $interval = [int]$resp.interval }
      if ($resp.agent_version -and $resp.agent_version -ne $VERSION -and $cfg.auto_update -ne $false) {
        # self-update: fetch the new script, replace it and exit – the scheduled task restarts the agent
        $new = Invoke-WebRequest -Uri ($cfg.url.TrimEnd("/") + "/api/agent/script?platform=windows") -UseBasicParsing -TimeoutSec 30
        if ($new.Content -match '\$VERSION = "') {
          Set-Content -Path (Join-Path $Base "itm-agent.ps1") -Value $new.Content -Encoding UTF8
          exit 0
        }
      }
    } catch { }
    $sleep = $interval - ((Get-Date) - $start).TotalSeconds
    if ($sleep -gt 0) { Start-Sleep -Milliseconds ([int]($sleep * 1000)) }
  }
}

if ($ScanUpdates) {
  $r = Invoke-ScanUpdates
  if ($r.error) { Write-Output "Fehler bei der Suche: $($r.error)"; exit 1 }
  Write-Output "$(@($r.items).Count) ausstehende Update(s):"
  foreach ($i in $r.items) { Write-Output ("  {0}{1}  {2}" -f ($(if ($i.security) { "[Sicherheit] " } else { "" })), $i.new, $i.name) }
  exit 0
}
if ($InstallUpdates) { $script:rc = 1; Invoke-InstallUpdates $SecurityOnly.IsPresent; exit $script:rc }
if ($Config) { Invoke-Loop $Config; exit 0 }
# default / -Once: two network samples one second apart
$n = Get-NetBytes
Start-Sleep -Seconds 1
(Get-Snapshot $n).snap | ConvertTo-Json -Depth 6 -Compress
