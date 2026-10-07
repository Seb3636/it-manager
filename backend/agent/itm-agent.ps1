<#
  IT-Manager agent for Windows (PowerShell 5.1+). Same snapshot format as the Linux agent.

  itm-agent.ps1 -Once                 print one JSON snapshot (agentless SSH polling)
  itm-agent.ps1 -Config <file>        push snapshots to the IT-Manager server in a loop (scheduled task)
  itm-agent.ps1 -ScanUpdates          search Windows Update, write cache (runs as SYSTEM task)
  itm-agent.ps1 -InstallUpdates [-SecurityOnly]   download + install pending updates (as SYSTEM)
#>
param([switch]$Once, [string]$Config, [switch]$ScanUpdates, [switch]$InstallUpdates, [switch]$SecurityOnly,
      [string]$Enroll, [string]$Token, [switch]$Insecure)

$VERSION = "1.2.1"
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
using System.Text;
using System.Threading;

public static class ItmChannel {
    static string url, token, version; static bool verifyTls, allow;
    public static string Pin; public static volatile bool Connected; public static volatile string Latest;
    public static volatile int Interval = 10;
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
                ws.ConnectAsync(new Uri(wsUrl), CancellationToken.None).Wait();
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
            } catch (Exception e) { Console.Error.WriteLine("channel: " + e.GetBaseException().Message); }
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

    static void Handle(string text) {
        var m = Json.Parse(text); string t = m.Get("t"), id = m.Get("id");
        if (t == "welcome") { int i; if (int.TryParse(m.Get("interval"), out i)) Interval = i; Latest = m.Get("agent_version"); return; }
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

function Invoke-Loop($cfgPath) {
  $cfg = Get-Content $cfgPath -Raw | ConvertFrom-Json
  [Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12
  $interval = [int]$cfg.interval; if ($interval -lt 5) { $interval = 10 }
  $channel = $false
  if ($cfg.channel -ne $false) {
    try {
      if (-not ('ItmChannel' -as [type])) { Add-Type -TypeDefinition $ChannelSource -Language CSharp }
      $allow = -not ($cfg.allow_commands -eq $false)
      [ItmChannel]::Start($cfg.url, $cfg.token, ($cfg.verify_tls -ne $false), [string]$cfg.pin, $allow, $VERSION)
      $channel = $true
      for ($i = 0; $i -lt 20 -and -not [ItmChannel]::Connected; $i++) { Start-Sleep -Milliseconds 500 }
    } catch { Write-Error "Kanal nicht verfügbar: $_" }
  } elseif ($cfg.verify_tls -eq $false) { [Net.ServicePointManager]::ServerCertificateValidationCallback = { $true } }
  $prev = Get-NetBytes
  Start-Sleep -Seconds 1
  while ($true) {
    $start = Get-Date
    try {
      $r = Get-Snapshot $prev
      $prev = $r.net
      $json = $r.snap | ConvertTo-Json -Depth 6 -Compress
      $latest = $null
      if ($channel -and [ItmChannel]::Report($json)) {
        $interval = [ItmChannel]::Interval; $latest = [ItmChannel]::Latest
        if ([ItmChannel]::Pin -and [ItmChannel]::Pin -ne $cfg.pin) { $cfg | Add-Member -Force pin ([ItmChannel]::Pin); Save-Config $cfgPath $cfg }
      } else {
        $resp = Invoke-RestMethod -Uri ($cfg.url.TrimEnd("/") + "/api/agent/report") -Method Post -Body ([Text.Encoding]::UTF8.GetBytes($json)) `
          -ContentType "application/json; charset=utf-8" -Headers @{ Authorization = "Bearer $($cfg.token)" } -TimeoutSec 20 -UseBasicParsing
        if ($resp.interval) { $interval = [int]$resp.interval }
        $latest = $resp.agent_version
      }
      if ($latest -and $latest -ne $VERSION -and $cfg.auto_update -ne $false) {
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
if ($Config) { Invoke-Loop $Config; exit 0 }
# default / -Once: two network samples one second apart
$n = Get-NetBytes
Start-Sleep -Seconds 1
(Get-Snapshot $n).snap | ConvertTo-Json -Depth 6 -Compress
