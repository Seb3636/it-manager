// IT-Manager agent – outbound WebSocket channel to the server (reports + commands, terminal, file write, network relay).
// Ported from the PowerShell agent's embedded C#; identical wire protocol so the server is unchanged.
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

namespace ItmAgent {

public static class Channel {
    static string url, token, version, kind; static bool verifyTls, allow;
    public static string Pin; public static volatile bool Connected; public static volatile string Latest;
    public static volatile int Interval = 10;
    public static volatile string LastError;
    public static volatile string HelpConfig;
    public static Action OnTriggersChanged;           // the service sets this; the server nudges us to refetch triggers
    public static Func<string> Snapshot;              // the service sets this; sent on demand after connect
    static readonly Dictionary<string, string> helpAcks = new Dictionary<string, string>();
    public static string TakeHelpAck(string r) { lock (helpAcks) { string v; if (helpAcks.TryGetValue(r, out v)) { helpAcks.Remove(r); return v; } return null; } }
    static ClientWebSocket ws; static readonly object sendLock = new object();
    static readonly Dictionary<string, Proc> procs = new Dictionary<string, Proc>();
    static bool IsWin { get { return Path.DirectorySeparatorChar == '\\'; } }

    public static void Start(string u, string t, bool verify, string pin, bool allowCommands, string ver, string agentKind) {
        url = u.TrimEnd('/'); token = t; verifyTls = verify; Pin = pin; allow = allowCommands; version = ver; kind = agentKind;
        try { ServicePointManager.SecurityProtocol |= SecurityProtocolType.Tls12; } catch {}
        try { ServicePointManager.SecurityProtocol |= (SecurityProtocolType)3072; } catch {}  // Tls13 where available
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
                Send("{\"t\":\"hello\",\"version\":" + J(version) + ",\"platform\":\"windows\",\"agent\":" + J(kind)
                     + ",\"allow_commands\":" + (allow ? "true" : "false") + "}");
                Connected = true; delay = 2;
                if (Snapshot != null) { try { Report(Snapshot()); } catch {} }
                var buf = new byte[65536]; var msg = new MemoryStream();
                while (ws.State == WebSocketState.Open) {
                    var rt = ws.ReceiveAsync(new ArraySegment<byte>(buf), CancellationToken.None);
                    if (!rt.Wait(TimeSpan.FromSeconds(70))) throw new Exception("keine Daten vom Server seit 70 s - neu verbinden");
                    var r = rt.Result;
                    if (r.MessageType == WebSocketMessageType.Close) break;
                    msg.Write(buf, 0, r.Count);
                    if (r.EndOfMessage) { Handle(Encoding.UTF8.GetString(msg.ToArray())); msg.SetLength(0); }
                }
            } catch (Exception e) { LastError = e.GetBaseException().Message; }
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
        if (!Connected || json == null) return false;
        try { Send("{\"t\":\"report\",\"data\":" + json + "}"); return true; } catch { Connected = false; return false; }
    }

    static void Handle(string text) {
        var m = Json.Parse(text); string t = m.Get("t"), id = m.Get("id");
        if (t == "welcome") { int i; if (int.TryParse(m.Get("interval"), out i)) Interval = i; Latest = m.Get("agent_version"); return; }
        if (t == "help_config") { HelpConfig = text; return; }
        if (t == "triggers_changed") { if (OnTriggersChanged != null) { try { OnTriggersChanged(); } catch {} } return; }
        if (t == "notice") { try { Notices.Handle(m); } catch {} return; }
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
        } catch {}
    }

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
                try { while ((n = so.Receive(buf)) > 0) Send("{\"t\":\"tcp_data\",\"id\":" + id + ",\"d\":\"" + Convert.ToBase64String(buf, 0, n) + "\"}"); } catch {}
                CloseSock(id, true);
            }
        } catch (Exception e) {
            try { Send("{\"t\":\"res\",\"id\":" + id + ",\"ok\":false,\"error\":" + J(e.GetBaseException().Message) + "}"); } catch {}
        }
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
            if (pty) {
                si.FileName = "powershell.exe";
                si.Arguments = "-NoLogo -NoProfile -ExecutionPolicy Bypass -Command -";
            } else if (cmd.StartsWith("powershell ", StringComparison.OrdinalIgnoreCase)) {
                si.FileName = "powershell.exe"; si.Arguments = cmd.Substring(11);
            } else {
                si.FileName = "cmd.exe"; si.Arguments = "/d /s /c \"" + cmd + "\"";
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
            try { var k = Process.Start(new ProcessStartInfo("taskkill", "/T /F /PID " + p.Id) { CreateNoWindow = true, UseShellExecute = false }); k.WaitForExit(10000); } catch {}
        }
    }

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
            i = Skip(s, i); if (i >= s.Length || s[i] != '"') return null;
            var sb = new StringBuilder(); i++;
            while (i < s.Length && s[i] != '"') {
                if (s[i] == '\\' && i + 1 < s.Length) {
                    i++; char c = s[i];
                    if (c == 'n') sb.Append('\n'); else if (c == 't') sb.Append('\t'); else if (c == 'r') sb.Append('\r');
                    else if (c == 'u') { sb.Append((char)Convert.ToInt32(s.Substring(i + 1, 4), 16)); i += 4; }
                    else sb.Append(c);
                } else sb.Append(s[i]);
                i++;
            }
            i++; return sb.ToString();
        }
    }
}
}
