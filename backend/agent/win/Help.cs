// IT-Manager agent – "Hilfe" problem reports from the user.
//
// The "Hilfe" shortcut runs a small form AS THE USER that only drops a JSON file into help\outbox – the user never
// gets the agent token. The service (SYSTEM) picks the file up here and delivers it with the token, then writes an
// <id>.ok (ticket number) or <id>.err (rejection) next to it so the form's confirmation window can show the result.
//
// The PowerShell agent did this over its WebSocket channel; the compiled service forwards over HTTP POST
// /api/agent/help instead – that is independent of the socket and hands us the ticket id synchronously. The outbox
// path is C:\ProgramData\ITManager\help\outbox, identical to the PowerShell agent, so reports that were dropped
// before this version (e.g. while the host still ran only the channel-less service) are delivered on the first pass.
using System;
using System.Collections.Generic;
using System.IO;
using System.Net;
using System.Security.AccessControl;
using System.Security.Principal;
using System.Text;

namespace ItmAgent {

public static class Help {
    static readonly string Base = Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.CommonApplicationData), "ITManager");
    static readonly string Outbox = Path.Combine(Base, "help", "outbox");
    static readonly Dictionary<string, DateTime> _tried = new Dictionary<string, DateTime>();  // throttle retries while offline
    static DateTime _cleaned = DateTime.MinValue;

    public static void ForwardOutbox(string url, string token) {
        if (!Directory.Exists(Outbox)) return;
        string[] files;
        try { files = Directory.GetFiles(Outbox, "*.json"); } catch { return; }
        int done = 0;
        foreach (var f in files) {
            if (done >= 5) break;
            string id = Path.GetFileNameWithoutExtension(f);
            if (!IsGuid(id)) { TryDelete(f); continue; }
            DateTime last;
            if (_tried.TryGetValue(id, out last) && (DateTime.Now - last).TotalSeconds < 60) continue;  // retry at most once/min
            done++;
            try {
                if (new FileInfo(f).Length > 65536) { Finish(id, f, true, "Meldung zu groß"); continue; }
                string body = BuildBody(f);
                if (body == null) { TryDelete(f); continue; }  // unreadable – drop
                string png = Path.Combine(Outbox, id + ".png");  // optionaler Screenshot vom Hilfe-Formular
                if (File.Exists(png)) { try { if (new FileInfo(png).Length > 12 * 1024 * 1024) { TryDelete(png); png = null; } } catch { png = null; } }
                else png = null;
                _tried[id] = DateTime.Now;
                string resp = (png != null)
                    ? PostMultipart(url.TrimEnd('/') + "/api/agent/help", body, png, token)
                    : Post(url.TrimEnd('/') + "/api/agent/help", body, token);
                string ticket = Channel.Json.Parse(resp).Get("ticket");
                Finish(id, f, false, ticket ?? "");
            } catch (WebException we) {
                var http = we.Response as HttpWebResponse;
                if (http != null && (int)http.StatusCode >= 400 && (int)http.StatusCode < 500)
                    Finish(id, f, true, ReadError(we));  // server rejected it (e.g. rate limit) – don't keep retrying
                // 5xx / network error: leave the file, retry after the throttle window
            } catch { /* leave the file, retry later */ }
        }
        CleanupMarkers();
    }

    // the form wrote a JSON object (name/contact/scope/short/details/priority/computer); add the reporting Windows
    // account from the file owner (Windows sets it to the user who created the file) so the server shows who reported.
    static string BuildBody(string file) {
        string raw;
        try { raw = File.ReadAllText(file, Encoding.UTF8).Trim(); } catch { return null; }
        if (!raw.StartsWith("{")) return raw.Length > 0 ? raw : null;
        string owner = null;
        try { owner = File.GetAccessControl(file).GetOwner(typeof(NTAccount)).ToString(); } catch {}
        return owner == null ? raw : "{\"user\":" + Channel.J(owner) + "," + raw.Substring(1);
    }

    static void Finish(string id, string jsonFile, bool error, string payload) {
        try { File.WriteAllText(Path.Combine(Outbox, id + (error ? ".err" : ".ok")), payload ?? "", new UTF8Encoding(false)); } catch {}
        TryDelete(jsonFile);
        TryDelete(Path.Combine(Outbox, id + ".png"));
        _tried.Remove(id);
    }

    static void CleanupMarkers() {
        if ((DateTime.Now - _cleaned).TotalHours < 6) return;
        _cleaned = DateTime.Now;
        foreach (var pat in new[] { "*.ok", "*.err", "*.sent" }) {
            string[] fs; try { fs = Directory.GetFiles(Outbox, pat); } catch { continue; }
            foreach (var f in fs) try { if ((DateTime.Now - new FileInfo(f).LastWriteTime).TotalDays > 1) File.Delete(f); } catch {}
        }
    }

    static string Post(string url, string body, string token) {
        var req = (HttpWebRequest)WebRequest.Create(url);
        req.Method = "POST"; req.Timeout = 30000; req.ContentType = "application/json";
        req.Headers["Authorization"] = "Bearer " + token;
        var data = Encoding.UTF8.GetBytes(body);
        req.ContentLength = data.Length;
        using (var s = req.GetRequestStream()) s.Write(data, 0, data.Length);
        using (var resp = req.GetResponse()) using (var rs = new StreamReader(resp.GetResponseStream())) return rs.ReadToEnd();
    }

    // Meldung (JSON-Teil "data") samt Screenshot (Teil "image") als multipart/form-data
    static string PostMultipart(string url, string jsonBody, string imagePath, string token) {
        string boundary = "----itm" + Guid.NewGuid().ToString("N");
        byte[] img = File.ReadAllBytes(imagePath);
        string imgName = Path.GetFileName(imagePath);
        var pre = new StringBuilder();
        pre.Append("--").Append(boundary).Append("\r\n");
        pre.Append("Content-Disposition: form-data; name=\"data\"\r\n");
        pre.Append("Content-Type: application/json; charset=utf-8\r\n\r\n");
        pre.Append(jsonBody).Append("\r\n");
        pre.Append("--").Append(boundary).Append("\r\n");
        pre.Append("Content-Disposition: form-data; name=\"image\"; filename=\"").Append(imgName).Append("\"\r\n");
        pre.Append("Content-Type: image/png\r\n\r\n");
        byte[] preB = Encoding.UTF8.GetBytes(pre.ToString());
        byte[] postB = Encoding.UTF8.GetBytes("\r\n--" + boundary + "--\r\n");
        var req = (HttpWebRequest)WebRequest.Create(url);
        req.Method = "POST"; req.Timeout = 60000; req.ContentType = "multipart/form-data; boundary=" + boundary;
        req.Headers["Authorization"] = "Bearer " + token;
        req.ContentLength = preB.Length + img.Length + postB.Length;
        using (var s = req.GetRequestStream()) { s.Write(preB, 0, preB.Length); s.Write(img, 0, img.Length); s.Write(postB, 0, postB.Length); }
        using (var resp = req.GetResponse()) using (var rs = new StreamReader(resp.GetResponseStream())) return rs.ReadToEnd();
    }

    static string ReadError(WebException we) {
        try { using (var r = new StreamReader(we.Response.GetResponseStream())) { var t = r.ReadToEnd(); return Channel.Json.Parse(t).Get("detail") ?? "abgelehnt"; } }
        catch { return "abgelehnt"; }
    }

    static bool IsGuid(string s) {
        if (s == null || s.Length != 36) return false;
        foreach (char c in s) if (c != '-' && !Uri.IsHexDigit(c)) return false;
        return true;
    }
    static void TryDelete(string f) { try { File.Delete(f); } catch {} }
}
}
