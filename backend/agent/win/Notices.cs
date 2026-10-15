// User notices: the server pushes a message (t="notice"); we show it to the logged-in user as a dialog that must be
// acknowledged, then report back (t="notice_ack"). The service runs in session 0, so we use WTSSendMessage to pop the
// dialog in the user's own session and WTSSendMessage(bWait=true) blocks until the user clicks OK = acknowledgement.
// If nobody is logged in yet, the notice waits in the queue until a session appears (or it expires server-side and is
// simply not re-pushed on the next reconnect).
using System;
using System.Collections.Generic;
using System.Runtime.InteropServices;
using System.Text;
using System.Threading;

namespace ItmAgent {

public static class Notices {
    class Item { public long Id; public string Title, Body, Sev; }

    static readonly object gate = new object();
    static readonly Queue<Item> queue = new Queue<Item>();
    static readonly HashSet<long> seen = new HashSet<long>();   // queued or shown – ignore re-pushes
    static readonly HashSet<long> done = new HashSet<long>();   // acknowledged
    static bool running;

    public static void Handle(Channel.Json m) {
        long id; if (!long.TryParse(m.Get("id") ?? "", out id)) return;
        var it = new Item { Id = id, Title = m.Get("title"), Body = m.Get("body"), Sev = m.Get("severity") };
        lock (gate) {
            if (done.Contains(id) || seen.Contains(id)) return;
            seen.Add(id); queue.Enqueue(it);
            if (!running) { running = true; var th = new Thread(Worker); th.IsBackground = true; th.Start(); }
        }
    }

    static void Worker() {
        while (true) {
            Item it;
            lock (gate) { if (queue.Count == 0) { running = false; return; } it = queue.Dequeue(); }
            try { Deliver(it); } catch {}
        }
    }

    static void Deliver(Item it) {
        int style = MB_OK | MB_SETFOREGROUND | MB_TOPMOST | MB_SYSTEMMODAL;
        if (it.Sev == "crit") style |= MB_ICONERROR; else if (it.Sev == "warn") style |= MB_ICONWARNING; else style |= MB_ICONINFO;
        string title = string.IsNullOrEmpty(it.Title) ? "Mitteilung" : it.Title;
        string body = it.Body ?? "";
        // wait (up to ~24 h) for an interactive user, then show the dialog and block until it is acknowledged
        for (int tries = 0; tries < 17280; tries++) {
            int sid; string user;
            if (ActiveSession(out sid, out user)) {
                Ack(it.Id, "shown", user);
                int resp = 0;
                bool ok = WTSSendMessage(IntPtr.Zero, sid, title, title.Length * 2, body, body.Length * 2,
                                         style, 0, out resp, true);
                if (ok) { lock (gate) { done.Add(it.Id); } Ack(it.Id, "acked", user); return; }
                // the session may have gone away mid-call – fall through and retry
            }
            Thread.Sleep(5000);
        }
    }

    static void Ack(long id, string state, string user) {
        try { Channel.Send("{\"t\":\"notice_ack\",\"id\":" + id + ",\"state\":" + Channel.J(state) + ",\"user\":" + Channel.J(user) + "}"); } catch {}
    }

    // first active session with a logged-in user (console preferred); out: session id and "domain\user"
    static bool ActiveSession(out int sid, out string user) {
        sid = -1; user = null;
        IntPtr pInfo; int count;
        if (!WTSEnumerateSessions(IntPtr.Zero, 0, 1, out pInfo, out count)) return false;
        try {
            int size = Marshal.SizeOf(typeof(WTS_SESSION_INFO));
            long best = -1; int console = -1;
            try { console = (int)WTSGetActiveConsoleSessionId(); } catch {}
            for (int i = 0; i < count; i++) {
                var si = (WTS_SESSION_INFO)Marshal.PtrToStructure((IntPtr)(pInfo.ToInt64() + i * size), typeof(WTS_SESSION_INFO));
                if (si.State != WTSActive) continue;                 // 0 = WTSActive
                if (si.SessionID == 0) continue;                     // services session, never a user desktop
                string u = QueryName(si.SessionID);
                if (string.IsNullOrEmpty(u)) continue;
                if (si.SessionID == console) { sid = si.SessionID; user = u; return true; }  // the physical console wins
                if (best < 0) { best = si.SessionID; sid = si.SessionID; user = u; }          // otherwise first active RDP user
            }
            return best >= 0;
        } finally { WTSFreeMemory(pInfo); }
    }

    static string QueryName(int sid) {
        string u = Query(sid, 5), d = Query(sid, 7);   // WTSUserName, WTSDomainName
        if (string.IsNullOrEmpty(u)) return null;
        return string.IsNullOrEmpty(d) ? u : d + "\\" + u;
    }

    static string Query(int sid, int info) {
        IntPtr buf; int bytes;
        if (!WTSQuerySessionInformation(IntPtr.Zero, sid, info, out buf, out bytes)) return null;
        try { return Marshal.PtrToStringAnsi(buf); } finally { WTSFreeMemory(buf); }
    }

    const int MB_OK = 0x0, MB_ICONERROR = 0x10, MB_ICONWARNING = 0x30, MB_ICONINFO = 0x40;
    const int MB_SYSTEMMODAL = 0x1000, MB_SETFOREGROUND = 0x10000, MB_TOPMOST = 0x40000;
    const int WTSActive = 0;

    [StructLayout(LayoutKind.Sequential)]
    struct WTS_SESSION_INFO { public int SessionID; [MarshalAs(UnmanagedType.LPStr)] public string pWinStationName; public int State; }

    [DllImport("wtsapi32.dll", SetLastError = true, CharSet = CharSet.Unicode)]
    static extern bool WTSSendMessage(IntPtr hServer, int SessionId, string pTitle, int TitleLength,
        string pMessage, int MessageLength, int Style, int Timeout, out int pResponse, bool bWait);
    [DllImport("wtsapi32.dll", SetLastError = true)]
    static extern bool WTSEnumerateSessions(IntPtr hServer, int Reserved, int Version, out IntPtr ppSessionInfo, out int pCount);
    [DllImport("wtsapi32.dll")]
    static extern void WTSFreeMemory(IntPtr pMemory);
    [DllImport("wtsapi32.dll", SetLastError = true, CharSet = CharSet.Ansi)]
    static extern bool WTSQuerySessionInformation(IntPtr hServer, int SessionId, int WTSInfoClass, out IntPtr ppBuffer, out int pBytesReturned);
    [DllImport("kernel32.dll")]
    static extern uint WTSGetActiveConsoleSessionId();
}
}
