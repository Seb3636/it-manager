// IT-Manager agent – client-side trigger checks for Windows. Watches the Windows event log (and log files) directly
// on the machine and reports each matching occurrence over the channel the moment it happens – no server polling.
using System;
using System.Collections.Generic;
using System.Diagnostics.Eventing.Reader;
using System.IO;
using System.Net;
using System.Text;
using System.Text.RegularExpressions;
using System.Threading;

namespace ItmAgent {

public static class Triggers {
    static string url, token;
    static readonly object gate = new object();
    static readonly Dictionary<int, Watcher> watchers = new Dictionary<int, Watcher>();
    static readonly AutoResetEvent wake = new AutoResetEvent(false);
    static volatile bool running;

    public static void Configure(string u, string t) { url = (u ?? "").TrimEnd('/'); token = t; }
    public static void Refresh() { wake.Set(); }

    public static void Start() {
        if (running) return;
        running = true;
        var th = new Thread(Run) { IsBackground = true }; th.Start();
    }

    static void Run() {
        while (true) {
            try { Sync(); } catch (Exception e) { Channel.LastError = "Trigger: " + e.Message; }
            wake.WaitOne(TimeSpan.FromSeconds(300));  // periodic refetch; the server also nudges us
        }
    }

    static void Sync() {
        if (string.IsNullOrEmpty(url) || string.IsNullOrEmpty(token)) return;
        string body = HttpGet("/api/agent/triggers");
        var wanted = new Dictionary<int, Dictionary<string, string>>();
        foreach (var line in body.Replace("\r\n", "\n").Split('\n')) {
            if (line.Trim().Length == 0) continue;
            var d = new Dictionary<string, string>();
            foreach (var part in line.Split('\t')) {
                int eq = part.IndexOf('=');
                if (eq < 0) continue;
                d[part.Substring(0, eq)] = Decode(part.Substring(eq + 1));
            }
            int id;
            if (d.ContainsKey("id") && int.TryParse(d["id"], out id)) wanted[id] = d;
        }
        lock (gate) {
            var remove = new List<int>();
            foreach (var kv in watchers)
                if (!wanted.ContainsKey(kv.Key) || Sig(wanted[kv.Key]) != kv.Value.Sig) remove.Add(kv.Key);
            foreach (var id in remove) { try { watchers[id].Stop(); } catch {} watchers.Remove(id); }
            foreach (var kv in wanted) {
                if (watchers.ContainsKey(kv.Key)) continue;
                var w = new Watcher(kv.Value);
                watchers[kv.Key] = w;
                try { w.StartWatch(); } catch (Exception e) { Channel.LastError = "Trigger " + kv.Key + ": " + e.Message; }
            }
        }
    }

    static string Sig(Dictionary<string, string> d) {
        var keys = new List<string>(d.Keys); keys.Sort();
        var sb = new StringBuilder();
        foreach (var k in keys) sb.Append(k).Append('=').Append(d[k]).Append('\t');
        return sb.ToString();
    }

    static string Decode(string v) {
        if (v == null) return "";
        return v.Replace("%09", "\t").Replace("%0A", "\n").Replace("%0D", "\r").Replace("%25", "%");
    }

    static string HttpGet(string path) {
        var req = (HttpWebRequest)WebRequest.Create(url + path);
        req.Method = "GET"; req.Timeout = 30000; req.Headers["Authorization"] = "Bearer " + token;
        using (var resp = req.GetResponse()) using (var rs = new StreamReader(resp.GetResponseStream())) return rs.ReadToEnd();
    }

    // ---- one watcher per trigger ------------------------------------------------------------------
    class Watcher {
        public readonly string Sig;
        readonly int cid; readonly string name, src, sev, needle, mode;
        readonly int cooldown;
        readonly Regex rx;
        readonly Dictionary<string, DateTime> last = new Dictionary<string, DateTime>();
        EventLogWatcher elw;
        Thread fileThread; volatile bool stop;

        public Watcher(Dictionary<string, string> d) {
            Sig = Triggers.Sig(d);
            cid = int.Parse(d["id"]);
            name = Get(d, "name", "Trigger"); src = Get(d, "src", ""); sev = Get(d, "sev", "warn") == "crit" ? "crit" : "warn";
            needle = Get(d, "match", ""); mode = Get(d, "mode", "sub");
            int.TryParse(Get(d, "cooldown", "0"), out cooldown);
            if (needle.Length > 0 && mode == "re") { try { rx = new Regex(needle, RegexOptions.IgnoreCase); } catch {} }
            this.d = d;
        }
        readonly Dictionary<string, string> d;
        static string Get(Dictionary<string, string> d, string k, string def) { return d.ContainsKey(k) && d[k] != null ? d[k] : def; }

        bool TextOk(string text) {
            if (needle.Length == 0) return true;
            if (rx != null) return rx.IsMatch(text ?? "");
            return (text ?? "").ToLowerInvariant().Contains(needle.ToLowerInvariant());
        }

        void Fire(string title, string detail) {
            title = (title ?? name).Trim(); if (title.Length == 0) title = name;
            if (title.Length > 300) title = title.Substring(0, 300);
            DateTime t;
            if (cooldown > 0 && last.TryGetValue(title, out t) && (DateTime.UtcNow - t).TotalSeconds < cooldown) return;
            last[title] = DateTime.UtcNow;
            if (last.Count > 500) last.Clear();
            string full = title == name ? title : name + ": " + title;
            if (detail != null && detail.Length > 4000) detail = detail.Substring(0, 4000);
            try {
                Channel.Send("{\"t\":\"event\",\"check_id\":" + cid + ",\"severity\":" + Channel.J(sev)
                    + ",\"title\":" + Channel.J(full) + ",\"detail\":" + (detail == null ? "null" : Channel.J(detail))
                    + ",\"source\":" + Channel.J(src) + "}");
            } catch {}
        }

        public void StartWatch() {
            if (src == "winevent") StartWinEvent();
            else if (src == "logfile") { fileThread = new Thread(RunLogfile) { IsBackground = true }; fileThread.Start(); }
        }

        void StartWinEvent() {
            string channel = Get(d, "channel", "System");
            var q = new EventLogQuery(channel, PathType.LogName, BuildXPath());
            elw = new EventLogWatcher(q);  // without a bookmark: only events written from now on
            elw.EventRecordWritten += OnEvent;
            elw.Enabled = true;
        }

        string BuildXPath() {
            var preds = new List<string>();
            string ids = Get(d, "ids", ""), provs = Get(d, "providers", ""), levels = Get(d, "levels", "");
            preds.Add(OrClause("EventID", ids, false));
            preds.Add(OrClause("Level", levels, false));
            preds.Add(OrClause("@Name", provs, true));
            var real = preds.FindAll(delegate (string p) { return p != null; });
            if (real.Count == 0) return "*";
            return "*[System[" + string.Join(" and ", real.ToArray()) + "]]";
        }

        // numbers: EventID=1 or EventID=2 ; providers: Provider[@Name='a' or @Name='b']
        string OrClause(string field, string csv, bool provider) {
            if (string.IsNullOrEmpty(csv)) return null;
            var parts = new List<string>();
            foreach (var raw in csv.Split(',')) {
                string v = raw.Trim(); if (v.Length == 0) continue;
                if (provider) parts.Add("@Name='" + v.Replace("'", "") + "'");
                else { int n; if (int.TryParse(v, out n)) parts.Add(field + "=" + n); }
            }
            if (parts.Count == 0) return null;
            string inner = "(" + string.Join(" or ", parts.ToArray()) + ")";
            return provider ? "Provider[" + inner + "]" : inner;
        }

        void OnEvent(object sender, EventRecordWrittenEventArgs e) {
            try {
                if (e.EventRecord == null) return;
                string msg = null;
                try { msg = e.EventRecord.FormatDescription(); } catch {}
                if (msg == null) msg = "";
                if (!TextOk(msg)) return;
                string prov = ""; try { prov = e.EventRecord.ProviderName; } catch {}
                int eid = 0; try { eid = e.EventRecord.Id; } catch {}
                string title = msg.Length > 0 ? FirstLine(msg) : (prov + " Ereignis " + eid);
                string detail = "Protokoll: " + Get(d, "channel", "System") + "\r\nQuelle: " + prov + "\r\nEreignis-ID: " + eid
                              + (msg.Length > 0 ? "\r\n\r\n" + msg : "");
                Fire(title, detail);
            } catch {}
        }

        static string FirstLine(string s) {
            int i = s.IndexOfAny(new[] { '\r', '\n' });
            string line = i < 0 ? s : s.Substring(0, i);
            return line.Length > 200 ? line.Substring(0, 200) : line;
        }

        void RunLogfile() {
            string path = Get(d, "path", "");
            if (path.Length == 0) return;
            long pos = -1; string key = null;
            while (!stop) {
                try {
                    var fi = new FileInfo(path);
                    if (fi.Exists) {
                        string sig = fi.LastWriteTimeUtc.Ticks + ":" + fi.Length;
                        if (key != null && fi.Length < pos) pos = 0;  // truncated/rotated
                        using (var fs = new FileStream(path, FileMode.Open, FileAccess.Read, FileShare.ReadWrite | FileShare.Delete))
                        using (var sr = new StreamReader(fs, Encoding.UTF8, true)) {
                            if (pos < 0) { fs.Seek(0, SeekOrigin.End); pos = fs.Position; }  // first run: only new lines
                            else fs.Seek(pos, SeekOrigin.Begin);
                            string line;
                            while ((line = sr.ReadLine()) != null) {
                                pos = fs.Position;
                                line = line.TrimEnd('\r', '\n');
                                if (line.Length > 0 && TextOk(line)) Fire(line.Length > 200 ? line.Substring(0, 200) : line, line);
                            }
                            key = sig;
                        }
                    } else { pos = -1; key = null; }
                } catch (Exception ex) { Channel.LastError = "Trigger " + cid + " (Datei): " + ex.Message; }
                for (int i = 0; i < 3 && !stop; i++) Thread.Sleep(500);
            }
        }

        public void Stop() {
            stop = true;
            if (elw != null) { try { elw.Enabled = false; } catch {} try { elw.Dispose(); } catch {} elw = null; }
        }
    }
}
}
