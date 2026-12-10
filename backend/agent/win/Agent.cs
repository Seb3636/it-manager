// IT-Manager agent for Windows – compiled service (replaces the PowerShell scheduled task).
//   ITManagerAgent.exe                run as a Windows service (started by the SCM)
//   ITManagerAgent.exe console        run the loop in the foreground (testing)
//   ITManagerAgent.exe once           print one JSON snapshot and exit (agentless SSH polling)
//   ITManagerAgent.exe enroll <url> <token> [--insecure]   register, write config, install+start the service
//   ITManagerAgent.exe install|uninstall                   (un)install the service using the current config
//   ITManagerAgent.exe version
using System;
using System.Collections.Generic;
using System.Diagnostics;
using System.IO;
using System.Net;
using System.ServiceProcess;
using System.Text;
using System.Threading;

namespace ItmAgent {

public class Agent : ServiceBase {
    public const string SvcName = "ITManagerAgent";
    static readonly string Base = Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.CommonApplicationData), "ITManager");
    static readonly string ConfigPath = Path.Combine(Base, "agent.json");
    static readonly string LogDir = Path.Combine(Base, "log");
    static readonly string LogFile = Path.Combine(LogDir, "agent.log");
    static readonly string ExeDir = Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.ProgramFiles), "ITManager");
    static readonly string ExePath = Path.Combine(ExeDir, "ITManagerAgent.exe");
    static readonly Dictionary<string, DateTime> _errLog = new Dictionary<string, DateTime>();

    volatile bool _stop;
    Dictionary<string, string> _cfg;
    DateTime _connectedSince = DateTime.MinValue; bool _retiredPs;
    long _started, _lastReport; DateTime _trayCheck = DateTime.MinValue;

    // once the service is reporting, stand the old PowerShell agent down (idempotent). A service that never connects
    // leaves it running, so a failed migration can't leave the host unmanaged.
    void RetirePowerShellAgent() {
        try {
            // only the PowerShell *agent* is stood down; the tray stays (the service now owns it via \ITManager\AgentRestart)
            Ps(@"Stop-ScheduledTask -TaskPath '\ITManager\' -TaskName 'Agent' -ErrorAction SilentlyContinue
Disable-ScheduledTask -TaskPath '\ITManager\' -TaskName 'Agent' -ErrorAction SilentlyContinue | Out-Null
Get-CimInstance Win32_Process -Filter ""Name='powershell.exe'"" | Where-Object { $_.CommandLine -like '*itm-agent.ps1*-Config*' } | ForEach-Object { Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue }");
            Log("PowerShell-Agent abgelöst (Aufgabe deaktiviert)");
        } catch (Exception e) { Error("Ablösung des PowerShell-Agents: " + e.Message); }
    }
    static void Ps(string script) {
        var psi = new ProcessStartInfo("powershell.exe", "-NoProfile -NonInteractive -ExecutionPolicy Bypass -Command -") { UseShellExecute = false, CreateNoWindow = true, RedirectStandardInput = true };
        var p = Process.Start(psi); p.StandardInput.Write(script); p.StandardInput.Close(); p.WaitForExit(30000);
    }

    static int Main(string[] args) {
        string cmd = args.Length > 0 ? args[0].ToLowerInvariant() : "service";
        try {
            switch (cmd) {
                case "version": Console.WriteLine(Ver.V); return 0;
                case "once": Console.WriteLine(Snapshot.Build(Ver.V)); return 0;
                case "console": new Agent().Loop(); return 0;
                case "enroll": return Enroll(args);
                case "install": return InstallService() ? 0 : 1;
                case "uninstall": return UninstallService() ? 0 : 1;
                default: ServiceBase.Run(new Agent()); return 0;
            }
        } catch (Exception e) { Console.Error.WriteLine(e); return 1; }
    }

    protected override void OnStart(string[] args) { var t = new Thread(Loop) { IsBackground = true }; t.Start(); }
    protected override void OnStop() { _stop = true; }

    // ---- main loop --------------------------------------------------------------------------------
    void Loop() {
        Log("Agent " + Ver.V + " gestartet (Dienst)");
        _cfg = ReadConfig();
        if (_cfg == null || !_cfg.ContainsKey("url") || !_cfg.ContainsKey("token")) { Log("FEHLER: keine Konfiguration (agent.json)"); return; }
        _started = Epoch();
        int interval = CfgInt("interval", 10); if (interval < 5) interval = 10;
        bool channel = CfgBool("channel", true);
        try { Tray.Install(); } catch (Exception e) { Error("Tray einrichten: " + e.Message); }
        Snapshot.Build(Ver.V);  // prime the net-rate counter
        if (channel) {
            Channel.Snapshot = () => { try { return Snapshot.Build(Ver.V); } catch (Exception e) { Error("Snapshot: " + e.Message); return null; } };
            Channel.Start(_cfg["url"], _cfg["token"], CfgBool("verify_tls", true), _cfg.ContainsKey("pin") ? _cfg["pin"] : null,
                          CfgBool("allow_commands", true), Ver.V, "service");
            try {
                Triggers.Configure(_cfg["url"], _cfg["token"]);
                Channel.OnTriggersChanged = Triggers.Refresh;
                Triggers.Start();
            } catch (Exception e) { Error("Trigger einrichten: " + e.Message); }
        }
        bool? wasConnected = null;
        while (!_stop) {
            try {
                if (channel) {
                    bool c = Channel.Connected;
                    if (wasConnected == null || c != wasConnected) {
                        if (c) Log("Verbunden mit " + Host(_cfg["url"]));
                        else if (wasConnected != null || Channel.LastError != null) { Log("Keine Verbindung zum Server" + (Channel.LastError != null ? ": " + Channel.LastError : "")); }
                        wasConnected = c;
                    }
                    string snap = Channel.Snapshot();
                    if (Channel.Report(snap)) {
                        _lastReport = Epoch();
                        if (Channel.Interval >= 5) interval = Channel.Interval;
                        CheckUpdate(Channel.Latest);
                        if (_connectedSince == DateTime.MinValue) _connectedSince = DateTime.Now;
                        else if (!_retiredPs && (DateTime.Now - _connectedSince).TotalSeconds > 10) { _retiredPs = true; RetirePowerShellAgent(); }
                    }
                    WriteStatus(c);
                    if ((DateTime.Now - _trayCheck).TotalMinutes >= 5) { _trayCheck = DateTime.Now; try { Tray.StartSessions(); } catch (Exception e) { Error("Tray starten: " + e.Message); } }
                    try { HelpForm.Provision(_cfg["url"], _cfg["token"], Channel.HelpConfig); } catch (Exception e) { Error("Hilfe-Formular bereitstellen: " + e.Message); }
                    // pin learned on first TLS handshake (self-signed): persist it
                    if (Channel.Pin != null && (!_cfg.ContainsKey("pin") || _cfg["pin"] != Channel.Pin)) { _cfg["pin"] = Channel.Pin; WriteConfig(_cfg); }
                } else {
                    HttpReport();
                }
            } catch (Exception e) { Error("Meldung fehlgeschlagen: " + e.Message); }
            try { Help.ForwardOutbox(_cfg["url"], _cfg["token"]); } catch (Exception e) { Error("Hilfe-Meldungen: " + e.Message); }
            for (int i = 0; i < interval * 2 && !_stop; i++) Thread.Sleep(500);
        }
        Log("Agent wird beendet (Dienst gestoppt)");
    }

    void HttpReport() {
        string snap = Snapshot.Build(Ver.V);
        var resp = Http("POST", _cfg["url"].TrimEnd('/') + "/api/agent/report", Encoding.UTF8.GetBytes(snap),
                        new[] { "Authorization: Bearer " + _cfg["token"], "Content-Type: application/json" });
        CheckUpdate(Channel.Json.Parse(resp).Get("agent_version"));
    }

    // ---- self-update ------------------------------------------------------------------------------
    string _updating;
    void CheckUpdate(string latest) {
        if (string.IsNullOrEmpty(latest) || latest == Ver.V || !CfgBool("auto_update", true) || _updating == latest) return;
        _updating = latest;
        try {
            Log("Update von " + Ver.V + " auf " + latest + " – lade neue Programmdatei");
            string tmp = ExePath + ".new";
            byte[] data = HttpBytes(_cfg["url"].TrimEnd('/') + "/api/agent/win-agent.exe");
            if (data.Length < 2 || data[0] != 'M' || data[1] != 'Z') { Error("Update: keine gültige Programmdatei"); _updating = null; return; }
            File.WriteAllBytes(tmp, data);
            // a detached cmd swaps the exe while the service stops, then restarts it (service children survive the stop)
            string bat = "ping -n 4 127.0.0.1 >nul & net stop " + SvcName + " >nul 2>&1 & "
                       + "move /y \"" + tmp + "\" \"" + ExePath + "\" >nul & net start " + SvcName + " >nul 2>&1";
            Process.Start(new ProcessStartInfo("cmd.exe", "/c " + bat) { UseShellExecute = false, CreateNoWindow = true, WindowStyle = ProcessWindowStyle.Hidden });
            Log("Neue Programmdatei geladen – Dienst wird neu gestartet");
        } catch (Exception e) { Error("Update fehlgeschlagen: " + e.Message); _updating = null; }
    }

    // ---- status file for the tray (phase 2) -------------------------------------------------------
    void WriteStatus(bool connected) {
        try {
            string dir = Path.Combine(Base, "tray"); Directory.CreateDirectory(dir);
            long now = Epoch();
            string company = null;
            try { if (Channel.HelpConfig != null) company = Channel.Json.Parse(Channel.HelpConfig).Get("company"); } catch {}
            var sb = new StringBuilder("{");
            sb.Append("\"ts\":").Append(now).Append(",\"version\":").Append(Channel.J(Ver.V));
            sb.Append(",\"computer\":").Append(Channel.J(Environment.MachineName)).Append(",\"server\":").Append(Channel.J(Host(_cfg["url"])));
            sb.Append(",\"connected\":").Append(connected ? "true" : "false");
            sb.Append(",\"started\":").Append(_started).Append(",\"last_report\":").Append(_lastReport == 0 ? "null" : _lastReport.ToString());
            sb.Append(",\"company\":").Append(Channel.J(company));
            sb.Append(",\"last_error\":").Append(Channel.LastError == null ? "null" : "{\"msg\":" + Channel.J(Channel.LastError) + ",\"ts\":" + now + "}");
            sb.Append("}");
            File.WriteAllText(Path.Combine(dir, "status.json"), sb.ToString(), new UTF8Encoding(false));
        } catch {}
    }

    static long Epoch() { return (long)(DateTime.UtcNow - new DateTime(1970, 1, 1, 0, 0, 0, DateTimeKind.Utc)).TotalSeconds; }

    // ---- enrollment -------------------------------------------------------------------------------
    static int Enroll(string[] args) {
        if (args.Length < 3) { Console.Error.WriteLine("Aufruf: ITManagerAgent.exe enroll <url> <token> [--insecure]"); return 2; }
        string url = args[1].TrimEnd('/'), token = args[2];
        bool insecure = Array.IndexOf(args, "--insecure") >= 0;
        if (insecure) ServicePointManager.ServerCertificateValidationCallback = (a, b, c, d) => true;
        try { ServicePointManager.SecurityProtocol |= SecurityProtocolType.Tls12; } catch {}
        string machineId = "";
        try { using (var k = Microsoft.Win32.Registry.LocalMachine.OpenSubKey(@"SOFTWARE\Microsoft\Cryptography")) machineId = k != null ? k.GetValue("MachineGuid") as string : ""; } catch {}
        string fqdn = Environment.MachineName; try { fqdn = System.Net.Dns.GetHostEntry("").HostName; } catch {}
        string body = "{\"token\":" + Channel.J(token) + ",\"hostname\":" + Channel.J(Environment.MachineName)
                    + ",\"fqdn\":" + Channel.J(fqdn) + ",\"machine_id\":" + Channel.J(machineId)
                    + ",\"platform\":\"windows\",\"os\":" + Channel.J(OsCaption()) + ",\"version\":" + Channel.J(Ver.V) + "}";
        string resp;
        try { resp = HttpStatic("POST", url + "/api/agent/enroll", Encoding.UTF8.GetBytes(body), new[] { "Content-Type: application/json" }); }
        catch (WebException we) { Console.Error.WriteLine("Registrierung fehlgeschlagen: " + ReadError(we)); return 2; }
        var j = Channel.Json.Parse(resp);
        if (j.Get("agent_token") == null) { Console.Error.WriteLine("Registrierung fehlgeschlagen: " + resp); return 2; }
        Directory.CreateDirectory(Base);
        var cfg = new Dictionary<string, string> { { "url", url }, { "token", j.Get("agent_token") }, { "interval", j.Get("interval") ?? "10" },
            { "verify_tls", insecure ? "false" : "true" }, { "channel", "true" }, { "allow_commands", j.Get("monitor_only") == "true" ? "false" : "true" }, { "auto_update", "true" } };
        WriteConfig(cfg);
        Console.WriteLine("Registriert als " + j.Get("name") + " (Host " + j.Get("host_id") + ")");
        if (!InstallService()) return 1;
        Console.WriteLine("Dienst installiert und gestartet.");
        return 0;
    }

    // ---- service install --------------------------------------------------------------------------
    static bool InstallService() {
        try {
            Directory.CreateDirectory(ExeDir);
            string src = Process.GetCurrentProcess().MainModule.FileName;
            if (!string.Equals(src, ExePath, StringComparison.OrdinalIgnoreCase)) File.Copy(src, ExePath, true);
            Sc("stop " + SvcName); Thread.Sleep(1500);
            Sc("create " + SvcName + " binPath= \"" + ExePath + "\" start= auto obj= LocalSystem DisplayName= \"IT-Manager Agent\"");
            Sc("description " + SvcName + " \"Überwachung und Fernwartung durch das IT-Manager-Cockpit\"");
            Sc("failure " + SvcName + " reset= 86400 actions= restart/60000/restart/60000/restart/60000");
            Sc("config " + SvcName + " binPath= \"" + ExePath + "\" start= auto");
            Sc("start " + SvcName);
            return true;
        } catch (Exception e) { Console.Error.WriteLine("Dienst-Installation fehlgeschlagen: " + e.Message); return false; }
    }

    static bool UninstallService() {
        try { Sc("stop " + SvcName); Thread.Sleep(1500); Sc("delete " + SvcName); return true; }
        catch (Exception e) { Console.Error.WriteLine(e.Message); return false; }
    }

    static void Sc(string args) {
        var p = Process.Start(new ProcessStartInfo("sc.exe", args) { UseShellExecute = false, CreateNoWindow = true, RedirectStandardOutput = true, RedirectStandardError = true });
        p.StandardOutput.ReadToEnd(); p.StandardError.ReadToEnd(); p.WaitForExit(20000);
    }

    // ---- config / logging / http helpers ----------------------------------------------------------
    static Dictionary<string, string> ReadConfig() {
        try {
            string s = File.ReadAllText(ConfigPath);
            var j = Channel.Json.Parse(s); var d = new Dictionary<string, string>();
            foreach (var k in new[] { "url", "token", "interval", "verify_tls", "pin", "allow_commands", "auto_update", "channel" }) { var v = j.Get(k); if (v != null) d[k] = v; }
            return d;
        } catch { return null; }
    }
    static void WriteConfig(Dictionary<string, string> cfg) {
        var sb = new StringBuilder("{"); bool first = true;
        foreach (var kv in cfg) {
            if (!first) sb.Append(','); first = false;
            bool raw = (kv.Key == "interval") || kv.Value == "true" || kv.Value == "false";
            sb.Append(Channel.J(kv.Key)).Append(':').Append(raw ? kv.Value : Channel.J(kv.Value));
        }
        sb.Append('}');
        Directory.CreateDirectory(Base);
        File.WriteAllText(ConfigPath, sb.ToString(), new UTF8Encoding(false));
        try { var p = Process.Start(new ProcessStartInfo("icacls", "\"" + ConfigPath + "\" /inheritance:r /grant:r \"*S-1-5-18:F\" \"*S-1-5-32-544:F\"") { UseShellExecute = false, CreateNoWindow = true }); p.WaitForExit(10000); } catch {}
    }
    int CfgInt(string k, int def) { int v; return _cfg.ContainsKey(k) && int.TryParse(_cfg[k], out v) ? v : def; }
    bool CfgBool(string k, bool def) { return _cfg.ContainsKey(k) ? _cfg[k] != "false" : def; }

    static void Log(string msg) {
        try {
            if (!Directory.Exists(LogDir)) {
                Directory.CreateDirectory(LogDir);
                try { var p = Process.Start(new ProcessStartInfo("icacls", "\"" + LogDir + "\" /inheritance:r /grant:r \"*S-1-5-18:(OI)(CI)F\" \"*S-1-5-32-544:(OI)(CI)F\" \"*S-1-5-32-545:(OI)(CI)RX\"") { UseShellExecute = false, CreateNoWindow = true }); p.WaitForExit(10000); } catch {}
            }
            var fi = new FileInfo(LogFile); if (fi.Exists && fi.Length > 512 * 1024) File.Copy(LogFile, LogFile + ".1", true);
            File.AppendAllText(LogFile, DateTime.Now.ToString("yyyy-MM-dd HH:mm:ss") + "  " + msg + "\r\n", new UTF8Encoding(true));
        } catch {}
    }
    void Error(string msg) {
        Channel.LastError = msg;
        DateTime last; if (!_errLog.TryGetValue(msg, out last) || (DateTime.Now - last).TotalMinutes >= 10) { Log("FEHLER: " + msg); _errLog[msg] = DateTime.Now; }
    }

    static string Host(string url) { try { return new Uri(url).Host; } catch { return url; } }
    static string OsCaption() { try { foreach (var o in new System.Management.ManagementObjectSearcher("SELECT Caption FROM Win32_OperatingSystem").Get()) return ("" + o["Caption"]).Replace("Microsoft ", ""); } catch {} return "Windows"; }

    string Http(string method, string url, byte[] body, string[] headers) { return Request(method, url, body, headers, CfgBool("verify_tls", true), _cfg.ContainsKey("pin") ? _cfg["pin"] : null); }
    static string HttpStatic(string method, string url, byte[] body, string[] headers) { return Request(method, url, body, headers, true, null); }
    byte[] HttpBytes(string url) {
        var req = (HttpWebRequest)WebRequest.Create(url); req.Method = "GET"; req.Headers["Authorization"] = "Bearer " + _cfg["token"]; req.Timeout = 120000;
        using (var r = req.GetResponse()) using (var s = r.GetResponseStream()) using (var ms = new MemoryStream()) { s.CopyTo(ms); return ms.ToArray(); }
    }
    static string Request(string method, string url, byte[] body, string[] headers, bool verify, string pin) {
        var req = (HttpWebRequest)WebRequest.Create(url); req.Method = method; req.Timeout = 30000;
        if (headers != null) foreach (var h in headers) { int c = h.IndexOf(':'); string k = h.Substring(0, c).Trim(), v = h.Substring(c + 1).Trim(); if (k.Equals("Content-Type", StringComparison.OrdinalIgnoreCase)) req.ContentType = v; else if (k.Equals("Authorization", StringComparison.OrdinalIgnoreCase)) req.Headers["Authorization"] = v; else req.Headers[k] = v; }
        if (body != null) { req.ContentLength = body.Length; using (var s = req.GetRequestStream()) s.Write(body, 0, body.Length); }
        using (var resp = req.GetResponse()) using (var rs = new StreamReader(resp.GetResponseStream())) return rs.ReadToEnd();
    }
    static string ReadError(WebException we) { try { using (var r = new StreamReader(we.Response.GetResponseStream())) { var t = r.ReadToEnd(); var j = Channel.Json.Parse(t); return j.Get("detail") ?? t; } } catch { return we.Message; } }
}
}
