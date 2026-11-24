// System snapshot via WMI / performance counters – same JSON shape as the PowerShell agent's Get-Snapshot.
using System;
using System.Collections.Generic;
using System.Globalization;
using System.IO;
using System.Linq;
using System.Management;
using System.Runtime.InteropServices;
using System.Text;
using Microsoft.Win32;

namespace ItmAgent {

public static class Snapshot {
    static readonly CultureInfo Inv = CultureInfo.InvariantCulture;
    [DllImport("kernel32.dll")] static extern uint WTSGetActiveConsoleSessionId();

    static long _prevRx, _prevTx; static double _prevT = -1;  // net rate state between samples

    // --- JSON building (small, no dependency) -----------------------------------------------------
    class J {
        StringBuilder sb = new StringBuilder("{"); bool first = true;
        void Key(string k) { if (!first) sb.Append(','); first = false; sb.Append(Channel.J(k)).Append(':'); }
        public J S(string k, string v) { Key(k); sb.Append(v == null ? "null" : Channel.J(v)); return this; }
        public J N(string k, double? v) { Key(k); sb.Append(v == null ? "null" : ((double)v).ToString("R", Inv)); return this; }
        public J I(string k, long? v) { Key(k); sb.Append(v == null ? "null" : v.ToString()); return this; }
        public J B(string k, bool v) { Key(k); sb.Append(v ? "true" : "false"); return this; }
        public J Raw(string k, string json) { Key(k); sb.Append(json ?? "null"); return this; }
        public override string ToString() { return sb.Append('}').ToString(); }
    }

    static IEnumerable<ManagementObject> Query(string wql, string scope = "root\\cimv2") {
        try {
            var s = new ManagementObjectSearcher(scope, wql);
            return s.Get().Cast<ManagementObject>().ToList();
        } catch { return new List<ManagementObject>(); }
    }
    static double D(ManagementObject o, string p) { try { var v = o[p]; return v == null ? 0 : Convert.ToDouble(v, Inv); } catch { return 0; } }
    static string Str(ManagementObject o, string p) { try { var v = o[p]; return v == null ? null : v.ToString(); } catch { return null; } }
    static long Epoch(DateTime d) { return (long)(d.ToUniversalTime() - new DateTime(1970, 1, 1, 0, 0, 0, DateTimeKind.Utc)).TotalSeconds; }

    public static string Build(string version) {
        var os = Query("SELECT * FROM Win32_OperatingSystem").FirstOrDefault();
        var cs = Query("SELECT Domain,Manufacturer,Model,UserName FROM Win32_ComputerSystem").FirstOrDefault();
        var cpus = Query("SELECT Name,LoadPercentage,NumberOfLogicalProcessors FROM Win32_Processor").ToList();

        double load = cpus.Count > 0 ? cpus.Average(c => D(c, "LoadPercentage")) : 0;
        int cores = (int)cpus.Sum(c => D(c, "NumberOfLogicalProcessors"));
        string cpuModel = cpus.Count > 0 ? System.Text.RegularExpressions.Regex.Replace(Str(cpus[0], "Name") ?? "", "\\s+", " ").Trim() : "";
        double queue = 0;
        var perfSys = Query("SELECT ProcessorQueueLength FROM Win32_PerfFormattedData_PerfOS_System").FirstOrDefault();
        if (perfSys != null) queue = D(perfSys, "ProcessorQueueLength");

        double totalMem = os != null ? D(os, "TotalVisibleMemorySize") * 1024 : 0;
        double freeMem = os != null ? D(os, "FreePhysicalMemory") * 1024 : 0;
        double swapT = 0, swapU = 0;
        foreach (var pf in Query("SELECT AllocatedBaseSize,CurrentUsage FROM Win32_PageFileUsage")) { swapT += D(pf, "AllocatedBaseSize") * 1048576; swapU += D(pf, "CurrentUsage") * 1048576; }

        var disks = new StringBuilder("[");
        foreach (var d in Query("SELECT DeviceID,VolumeName,FileSystem,Size,FreeSpace FROM Win32_LogicalDisk WHERE DriveType=3")) {
            double size = D(d, "Size"), free = D(d, "FreeSpace"); if (size <= 0) continue;
            double used = size - free;
            if (disks.Length > 1) disks.Append(',');
            disks.Append(new J().S("mount", Str(d, "DeviceID")).S("label", Str(d, "VolumeName")).S("fs", Str(d, "FileSystem"))
                                .N("total", size).N("used", used).N("free", free)
                                .N("percent", Math.Round(used / size * 100, 1)).ToString());
        }
        disks.Append(']');

        // network rate (bytes/s) from raw perf counters
        long rx = 0, tx = 0;
        foreach (var n in Query("SELECT BytesReceivedPersec,BytesSentPersec FROM Win32_PerfRawData_Tcpip_NetworkInterface")) {
            rx += (long)D(n, "BytesReceivedPersec"); tx += (long)D(n, "BytesSentPersec");
        }
        double now = Epoch(DateTime.UtcNow) + DateTime.UtcNow.Millisecond / 1000.0;
        double netRx = 0, netTx = 0;
        if (_prevT > 0) { double dt = Math.Max(now - _prevT, 0.001); netRx = Math.Max(0, (rx - _prevRx) / dt); netTx = Math.Max(0, (tx - _prevTx) / dt); }
        _prevRx = rx; _prevTx = tx; _prevT = now;

        var failed = Query("SELECT Name,State,StartMode,ExitCode FROM Win32_Service WHERE StartMode='Auto' AND State='Stopped'")
            .Where(s => { double ec = D(s, "ExitCode"); return ec != 0 && ec != 1077; }).Select(s => Str(s, "Name")).Where(x => x != null).ToList();

        double uptime = 0;
        if (os != null) { try { var boot = ManagementDateTimeConverter.ToDateTime(Str(os, "LastBootUpTime")); uptime = (DateTime.Now - boot).TotalSeconds; } catch {} }
        string osName = (Str(os, "Caption") + " (" + Str(os, "Version") + ")").Replace("Microsoft ", "");

        var j = new J();
        j.S("agent_version", version); j.S("agent", "service"); j.S("platform", "windows"); j.S("hostname", Environment.MachineName);
        j.S("os", osName); j.S("kernel", "Build " + Str(os, "BuildNumber")); j.S("arch", Str(os, "OSArchitecture"));
        j.S("cpu_model", cpuModel); j.I("cpu_count", cores);
        j.N("uptime", uptime); j.N("cpu", Math.Round(load, 1));
        j.Raw("load", "[" + queue.ToString(Inv) + "," + queue.ToString(Inv) + "," + queue.ToString(Inv) + "]");
        j.Raw("mem", new J().N("total", totalMem).N("used", totalMem - freeMem).N("available", freeMem)
                            .N("percent", totalMem > 0 ? Math.Round((totalMem - freeMem) / totalMem * 100, 1) : (double?)null)
                            .N("swap_total", swapT).N("swap_used", swapU).ToString());
        j.Raw("disks", disks.ToString());
        j.Raw("net", new J().N("rx", netRx).N("tx", netTx).ToString());
        j.S("temp", null);
        j.Raw("docker", "{\"containers\":[]}");
        j.Raw("failed_units", "[" + string.Join(",", failed.Select(Channel.J)) + "]");
        j.Raw("updates", ReadUpdateCache());
        var users = Users();
        j.Raw("users", "[" + string.Join(",", users.Item1) + "]");
        j.Raw("last_user", users.Item2);
        j.Raw("gpus", "[" + string.Join(",", Gpus()) + "]");
        j.S("domain", Str(cs, "Domain")); j.S("manufacturer", Str(cs, "Manufacturer")); j.S("model", Str(cs, "Model"));
        j.Raw("nics", "[" + string.Join(",", Nics()) + "]");
        j.Raw("pdisks", "[" + string.Join(",", Pdisks()) + "]");
        j.Raw("netdrives", "[" + string.Join(",", NetDrives()) + "]");
        j.Raw("shares", "[" + string.Join(",", Shares()) + "]");
        j.Raw("licenses", Licenses());
        var id = Identity();
        j.S("serial", id[0]); j.S("board", id[1]); j.S("bios", id[2]); j.S("tz", id[3]);
        j.I("ts", Epoch(DateTime.UtcNow));
        return j.ToString();
    }

    // static hardware identity – queried once and cached (these never change at runtime)
    static string[] _identity;
    static string[] Identity() {
        if (_identity != null) return _identity;
        string serial = null, board = null, bios = null, tz = null;
        try { var b = Query("SELECT SerialNumber,SMBIOSBIOSVersion,ReleaseDate FROM Win32_BIOS").FirstOrDefault();
              if (b != null) { serial = Clean(Str(b, "SerialNumber")); bios = Clean(Str(b, "SMBIOSBIOSVersion")); } } catch {}
        try { var bb = Query("SELECT Product,Manufacturer FROM Win32_BaseBoard").FirstOrDefault();
              if (bb != null) board = Clean((Str(bb, "Manufacturer") + " " + Str(bb, "Product")).Trim()); } catch {}
        try { var t = Query("SELECT Caption FROM Win32_TimeZone").FirstOrDefault(); if (t != null) tz = Str(t, "Caption"); } catch {}
        _identity = new[] { serial, board, bios, tz };
        return _identity;
    }
    static string Clean(string s) {
        if (string.IsNullOrEmpty(s)) return null;
        s = s.Trim();
        return (s.Length == 0 || s == "To be filled by O.E.M." || s == "Default string" || s == "None" || s == "System Serial Number") ? null : s;
    }

    // physical network adapters with their assigned IPs (for switch-port correlation on the server)
    static List<string> Nics() {
        var outl = new List<string>();
        try {
            var cfg = new Dictionary<uint, ManagementObject>();
            foreach (var c in Query("SELECT Index,IPAddress,DefaultIPGateway,DHCPEnabled FROM Win32_NetworkAdapterConfiguration")) {
                try { cfg[Convert.ToUInt32(c["Index"])] = c; } catch {}
            }
            foreach (var a in Query("SELECT Index,NetConnectionID,Name,Description,MACAddress,Speed,NetConnectionStatus,PNPDeviceID FROM Win32_NetworkAdapter WHERE PhysicalAdapter=true")) {
                string mac = Str(a, "MACAddress");
                if (string.IsNullOrEmpty(mac)) continue;
                string pnp = Str(a, "PNPDeviceID") ?? "", desc = Str(a, "Description") ?? "";
                if (pnp.StartsWith("ROOT\\") || desc.IndexOf("Loopback", StringComparison.OrdinalIgnoreCase) >= 0) continue;
                uint idx = 0; try { idx = Convert.ToUInt32(a["Index"]); } catch {}
                var ips = new List<string>(); string gw = null; bool dhcp = false;
                ManagementObject c2;
                if (cfg.TryGetValue(idx, out c2)) {
                    var ipArr = c2["IPAddress"] as string[];
                    if (ipArr != null) foreach (var ip in ipArr) if (!string.IsNullOrEmpty(ip)) ips.Add(ip);
                    var gwArr = c2["DefaultIPGateway"] as string[]; if (gwArr != null && gwArr.Length > 0) gw = gwArr[0];
                    try { dhcp = Convert.ToBoolean(c2["DHCPEnabled"]); } catch {}
                }
                long spd = 0; try { spd = Convert.ToInt64(a["Speed"]); } catch {}
                int st = -1; try { st = Convert.ToInt32(a["NetConnectionStatus"]); } catch {}
                var sb = new StringBuilder();
                foreach (var ip in ips) { if (sb.Length > 0) sb.Append(','); sb.Append(Channel.J(ip)); }
                outl.Add(new J().S("name", Str(a, "NetConnectionID") ?? Str(a, "Name")).S("desc", desc).S("mac", mac.ToLowerInvariant())
                    .N("speed", spd > 0 ? (double?)spd : null).B("up", st == 2)
                    .Raw("ips", "[" + sb + "]").S("gateway", gw).B("dhcp", dhcp).ToString());
            }
        } catch {}
        return outl;
    }

    // physical disks: model, serial, size, bus, SSD/HDD, health and the drive letters that live on each one
    static List<string> Pdisks() {
        var outl = new List<string>();
        var media = new Dictionary<string, int>(); var health = new Dictionary<string, int>();
        // MediaType (3=HDD, 4=SSD, 5=SCM) and HealthStatus (0=ok, 1=warn, else bad) – Win8/2012+ Storage namespace
        foreach (var p in Query("SELECT DeviceId,MediaType,HealthStatus FROM MSFT_PhysicalDisk", "root\\Microsoft\\Windows\\Storage")) {
            string did = Str(p, "DeviceId"); if (did == null) continue;
            try { media[did] = Convert.ToInt32(p["MediaType"]); } catch {}
            try { health[did] = Convert.ToInt32(p["HealthStatus"]); } catch {}
        }
        foreach (var d in Query("SELECT Index,DeviceID,Model,SerialNumber,Size,InterfaceType,Partitions,Status FROM Win32_DiskDrive")) {
            string idx = Str(d, "Index");
            var letters = new List<string>();
            try {
                string esc = (Str(d, "DeviceID") ?? "").Replace("\\", "\\\\");
                foreach (var part in Query("ASSOCIATORS OF {Win32_DiskDrive.DeviceID='" + esc + "'} WHERE AssocClass=Win32_DiskDriveToDiskPartition")) {
                    string pesc = (Str(part, "DeviceID") ?? "").Replace("\\", "\\\\");
                    foreach (var ld in Query("ASSOCIATORS OF {Win32_DiskPartition.DeviceID='" + pesc + "'} WHERE AssocClass=Win32_LogicalDiskToPartition")) {
                        string dev = Str(ld, "DeviceID"); if (!string.IsNullOrEmpty(dev)) letters.Add(dev);
                    }
                }
            } catch {}
            string mt = null; if (idx != null && media.ContainsKey(idx)) { int m = media[idx]; mt = m == 4 ? "SSD" : m == 3 ? "HDD" : m == 5 ? "SCM" : null; }
            string hs = null; if (idx != null && health.ContainsKey(idx)) { int h = health[idx]; hs = h == 0 ? "ok" : h == 1 ? "warn" : "crit"; }
            var sb = new StringBuilder(); foreach (var l in letters) { if (sb.Length > 0) sb.Append(','); sb.Append(Channel.J(l)); }
            outl.Add(new J().S("name", Clean(Str(d, "Model"))).S("serial", Clean(Str(d, "SerialNumber")))
                .N("size", D(d, "Size") > 0 ? (double?)D(d, "Size") : null).S("bus", Str(d, "InterfaceType"))
                .S("media", mt).S("health", hs).S("status", Str(d, "Status"))
                .I("partitions", (long)D(d, "Partitions")).Raw("mounts", "[" + sb + "]").ToString());
        }
        return outl;
    }

    // license keys in use on this host: the OEM key embedded in the BIOS (full) plus the installed Windows/Office
    // products with their partial key, channel and activation status (full key is not exposed by Windows for those)
    static string Licenses() {
        string oem = null;
        try { var s = Query("SELECT OA3xOriginalProductKey FROM SoftwareLicensingService").FirstOrDefault();
              if (s != null) oem = Clean(Str(s, "OA3xOriginalProductKey")); } catch {}
        var products = new StringBuilder("[");
        try {
            foreach (var p in Query("SELECT Name,PartialProductKey,LicenseStatus,ProductKeyChannel,ApplicationID FROM SoftwareLicensingProduct WHERE PartialProductKey IS NOT NULL")) {
                string app = Str(p, "ApplicationID") ?? "";
                string kind = app == "55c92734-d682-4d71-983e-d6ec3f16059f" ? "windows"
                            : app == "0ff1ce15-a989-479d-af46-f275c6370663" ? "office" : null;
                if (kind == null) continue;  // only Windows and Office, skip background component SKUs
                int ls = 0; try { ls = Convert.ToInt32(p["LicenseStatus"]); } catch {}
                if (products.Length > 1) products.Append(',');
                products.Append(new J().S("name", Str(p, "Name")).S("kind", kind).S("partial", Str(p, "PartialProductKey"))
                    .S("channel", Str(p, "ProductKeyChannel")).S("status", LicStatus(ls)).ToString());
            }
        } catch {}
        products.Append(']');
        return new J().S("oem_key", oem).Raw("products", products.ToString()).ToString();
    }

    static string LicStatus(int s) {
        switch (s) {
            case 0: return "nicht lizenziert"; case 1: return "aktiviert"; case 2: return "Testzeitraum";
            case 3: return "Testzeitraum abgelaufen"; case 4: return "nicht genuine";
            case 5: return "Benachrichtigung"; case 6: return "verlängerte Frist"; default: return null;
        }
    }

    // mapped network drives – per-user persistent mappings from the loaded user hives (the service is SYSTEM, so the
    // interactive user's live mappings are not visible; persistent ones live under HKU\<SID>\Network\<letter>)
    static List<string> NetDrives() {
        var outl = new List<string>();
        try {
            using (var hku = Registry.Users) {
                foreach (var sid in hku.GetSubKeyNames()) {
                    if (!sid.StartsWith("S-1-5-21")) continue;  // real interactive user accounts
                    string user = ResolveSid(sid);
                    using (var net = hku.OpenSubKey(sid + "\\Network")) {
                        if (net == null) continue;
                        foreach (var letter in net.GetSubKeyNames()) {
                            using (var k = net.OpenSubKey(letter)) {
                                string remote = k == null ? null : k.GetValue("RemotePath") as string;
                                if (string.IsNullOrEmpty(remote)) continue;
                                outl.Add(new J().S("mount", letter.ToUpperInvariant() + ":").S("remote", remote)
                                    .S("user", user).S("fs", "SMB").ToString());
                            }
                        }
                    }
                }
            }
        } catch {}
        return outl;
    }

    static string ResolveSid(string sid) {
        try { return new System.Security.Principal.SecurityIdentifier(sid)
                .Translate(typeof(System.Security.Principal.NTAccount)).Value; } catch { return null; }
    }

    // network shares this host offers (SMB)
    static List<string> Shares() {
        var outl = new List<string>();
        foreach (var s in Query("SELECT Name,Path,Description,Type FROM Win32_Share")) {
            string name = Str(s, "Name") ?? "";
            bool admin = name.EndsWith("$");
            outl.Add(new J().S("name", name).S("path", Str(s, "Path")).S("desc", Str(s, "Description"))
                .B("admin", admin).ToString());
        }
        return outl;
    }

    static string ReadUpdateCache() {
        try {
            string p = Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.CommonApplicationData), "ITManager", "updates.json");
            if (File.Exists(p)) return File.ReadAllText(p, new UTF8Encoding(true)).Trim();
        } catch {}
        return "null";
    }

    // --- logged-on / last user (same logic as the PS agent) -------------------------------------
    static Tuple<List<string>, string> Users() {
        uint console = 0; try { console = WTSGetActiveConsoleSessionId(); } catch {}
        var users = new Dictionary<string, object[]>();  // name -> {since, kind}
        foreach (var p in Query("SELECT * FROM Win32_Process WHERE Name='explorer.exe'")) {
            string domain = null, user = null;
            try { var r = p.InvokeMethod("GetOwner", null, null); if (Convert.ToUInt32(r["ReturnValue"]) == 0) { user = r["User"] as string; domain = r["Domain"] as string; } } catch {}
            if (string.IsNullOrEmpty(user)) continue;
            string name = (!string.IsNullOrEmpty(domain) && domain != Environment.MachineName) ? domain + "\\" + user : user;
            long since = 0; try { since = Epoch(ManagementDateTimeConverter.ToDateTime(Str(p, "CreationDate"))); } catch {}
            uint sid = 0; try { sid = Convert.ToUInt32(p["SessionId"]); } catch {}
            string kind = sid == console ? "console" : "remote";
            object[] prev; if (!users.TryGetValue(name, out prev) || since < (long)prev[0]) users[name] = new object[] { since, kind };
        }
        var list = users.OrderBy(u => (string)u.Value[1] != "console").ThenByDescending(u => (long)u.Value[0])
            .Select(u => new J().S("name", u.Key).I("since", (long)u.Value[0] == 0 ? (long?)null : (long)u.Value[0]).S("kind", (string)u.Value[1]).S("from", null).ToString()).ToList();
        string last = "null";
        if (list.Count == 0) {
            try {
                using (var k = Registry.LocalMachine.OpenSubKey(@"SOFTWARE\Microsoft\Windows\CurrentVersion\Authentication\LogonUI")) {
                    string n = k != null ? k.GetValue("LastLoggedOnSAMUser") as string : null;
                    if (!string.IsNullOrEmpty(n)) {
                        if (n.StartsWith(".\\")) n = n.Substring(2);
                        if (n.StartsWith(Environment.MachineName + "\\", StringComparison.OrdinalIgnoreCase)) n = n.Substring(Environment.MachineName.Length + 1);
                        long? ts = null; string sid = k.GetValue("LastLoggedOnUserSID") as string;
                        if (!string.IsNullOrEmpty(sid)) {
                            using (var pl = Registry.LocalMachine.OpenSubKey(@"SOFTWARE\Microsoft\Windows NT\CurrentVersion\ProfileList\" + sid)) {
                                if (pl != null && pl.GetValue("LocalProfileUnloadTimeHigh") != null) {
                                    long ft = ((long)(uint)(int)pl.GetValue("LocalProfileUnloadTimeHigh") << 32) | (uint)(int)pl.GetValue("LocalProfileUnloadTimeLow");
                                    try { ts = Epoch(DateTime.FromFileTimeUtc(ft)); } catch {}
                                }
                            }
                        }
                        last = new J().S("name", n).I("ts", ts).ToString();
                    }
                }
            } catch {}
        }
        return Tuple.Create(list, last);
    }

    // --- GPUs (same logic as the PS agent: DirectX adapters + GPU perf counters) -----------------
    static readonly Dictionary<int, string> GpuVendors = new Dictionary<int, string> { { 0x10de, "NVIDIA" }, { 0x1002, "AMD" }, { 0x8086, "Intel" } };
    static List<string> Gpus() {
        var util = new Dictionary<string, double>(); var mem = new Dictionary<string, double>(); var shared = new Dictionary<string, double>();
        foreach (var e in Query("SELECT Name,UtilizationPercentage FROM Win32_PerfFormattedData_GPUPerformanceCounters_GPUEngine")) {
            var mm = System.Text.RegularExpressions.Regex.Match(Str(e, "Name") ?? "", "luid_(0x[0-9a-f]+_0x[0-9a-f]+)_phys_\\d+_eng_\\d+_engtype_(.+)$");
            if (!mm.Success) continue; string l = mm.Groups[1].Value.ToLowerInvariant();
            double v = D(e, "UtilizationPercentage"); if (!util.ContainsKey(l) || v > util[l]) util[l] = util.ContainsKey(l) ? Math.Max(util[l], v) : v;
        }
        foreach (var mo in Query("SELECT Name,DedicatedUsage,SharedUsage FROM Win32_PerfFormattedData_GPUPerformanceCounters_GPUAdapterMemory")) {
            var mm = System.Text.RegularExpressions.Regex.Match(Str(mo, "Name") ?? "", "luid_(0x[0-9a-f]+_0x[0-9a-f]+)_phys");
            if (!mm.Success) continue; string l = mm.Groups[1].Value.ToLowerInvariant();
            mem[l] = (mem.ContainsKey(l) ? mem[l] : 0) + D(mo, "DedicatedUsage");
            shared[l] = (shared.ContainsKey(l) ? shared[l] : 0) + D(mo, "SharedUsage");
        }
        // As a SYSTEM service in session 0 the WMI GPU perf classes above return nothing. Fall back to PDH with
        // English counter names (locale-independent, works session-0) to still read utilization/memory.
        if (util.Count == 0 && mem.Count == 0) { try { GpuPdh(util, mem, shared); } catch {} }
        var nv = NvidiaStats();  // NVML via nvidia-smi: authoritative for NVIDIA util/mem/temp (session-independent)
        var outl = new List<string>();
        try {
            using (var dx = Registry.LocalMachine.OpenSubKey(@"SOFTWARE\Microsoft\DirectX")) {
                if (dx != null) foreach (var sub in dx.GetSubKeyNames()) {
                    using (var k = dx.OpenSubKey(sub)) {
                        if (k == null) continue;
                        string desc = k.GetValue("Description") as string; object luidO = k.GetValue("AdapterLuid"); object vid = k.GetValue("VendorId");
                        if (string.IsNullOrEmpty(desc) || luidO == null) continue;
                        int vendor = 0; try { vendor = Convert.ToInt32(vid); } catch {}
                        if (vendor == 0x1414) continue;  // Microsoft (Basic Render / Hyper-V)
                        long luid = Convert.ToInt64(luidO);
                        string key = string.Format("0x{0:x8}_0x{1:x8}", (luid >> 32) & 0xffffffffL, luid & 0xffffffffL);
                        double?[] nvs = null;  // [util, mem_used, mem_total, temp]
                        foreach (var nm in nv.Keys) if (desc.IndexOf(nm, StringComparison.OrdinalIgnoreCase) >= 0 || nm.IndexOf(desc, StringComparison.OrdinalIgnoreCase) >= 0) nvs = nv[nm];
                        if (!util.ContainsKey(key) && !mem.ContainsKey(key) && nvs == null) continue;
                        double? u = util.ContainsKey(key) ? (double?)Math.Round(Math.Min(100, util[key]), 1) : null;
                        double? memUsed = mem.ContainsKey(key) ? (double?)mem[key] : null;
                        double dvm = 0; try { dvm = Convert.ToInt64(k.GetValue("DedicatedVideoMemory") ?? 0L); } catch {}
                        double? memTotal = dvm > 0 ? (double?)dvm : null;
                        double? sh = shared.ContainsKey(key) && shared[key] > 0 ? (double?)shared[key] : null;
                        double? t = null;
                        if (nvs != null) {
                            // util: take the higher of WDDM GPU-Engine (graphics/video, like Task Manager) and
                            // NVML utilization.gpu (compute/CUDA) – neither alone catches every NVIDIA workload.
                            if (nvs[0] != null) u = (u == null) ? Math.Round((double)nvs[0], 1) : Math.Round(Math.Max((double)u, (double)nvs[0]), 1);
                            if (nvs[1] != null) memUsed = nvs[1];      // NVML memory is accurate and session-independent
                            if (nvs[2] != null) memTotal = nvs[2];
                            if (nvs[3] != null) t = nvs[3];
                        }
                        outl.Add(new J().S("name", desc).S("vendor", GpuVendors.ContainsKey(vendor) ? GpuVendors[vendor] : null)
                            .N("util", u).N("mem_used", memUsed).N("mem_total", memTotal).N("shared_used", sh).N("temp", t).ToString());
                    }
                }
            }
        } catch {}
        if (outl.Count == 0) {  // fallback: names only
            foreach (var v in Query("SELECT Name,AdapterCompatibility,PNPDeviceID FROM Win32_VideoController")) {
                string name = Str(v, "Name"), compat = Str(v, "AdapterCompatibility") ?? "", pnp = Str(v, "PNPDeviceID") ?? "";
                if (string.IsNullOrEmpty(name) || compat.IndexOf("Microsoft", StringComparison.OrdinalIgnoreCase) >= 0 || pnp.StartsWith("VMBUS") || pnp.StartsWith("ROOT\\")) continue;
                outl.Add(new J().S("name", name).S("vendor", compat).N("util", null).N("mem_used", null).N("mem_total", null).N("temp", null).ToString());
            }
        }
        return outl;
    }

    static double? ParseN(string s) { double v; return double.TryParse((s ?? "").Trim(), NumberStyles.Any, Inv, out v) ? (double?)v : null; }
    static double? ParseMiB(string s) { var v = ParseN(s); return v == null ? null : (double?)((double)v * 1048576); }

    // name -> [util %, mem_used bytes, mem_total bytes, temp °C] from NVML via nvidia-smi.
    // NVML reports the whole adapter regardless of session; the WDDM GPU-Engine counters only see the querying
    // session, so a SYSTEM service (session 0) reads 0 % for NVIDIA cards used in user sessions.
    static Dictionary<string, double?[]> NvidiaStats() {
        var map = new Dictionary<string, double?[]>();
        try {
            string smi = Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.System), "nvidia-smi.exe");
            if (!File.Exists(smi)) return map;
            var psi = new System.Diagnostics.ProcessStartInfo(smi, "--query-gpu=name,utilization.gpu,memory.used,memory.total,temperature.gpu --format=csv,noheader,nounits") { UseShellExecute = false, RedirectStandardOutput = true, CreateNoWindow = true };
            var p = System.Diagnostics.Process.Start(psi); string outp = p.StandardOutput.ReadToEnd(); p.WaitForExit(5000);
            foreach (var line in outp.Split('\n')) {
                var f = line.Split(',');
                if (f.Length < 5 || string.IsNullOrWhiteSpace(f[0])) continue;
                map[f[0].Trim()] = new double?[] { ParseN(f[1]), ParseMiB(f[2]), ParseMiB(f[3]), ParseN(f[4]) };
            }
        } catch {}
        return map;
    }

    // --- GPU counters via PDH (performance library), locale-independent and valid in session 0 ---------
    // PdhAddEnglishCounter takes the US-English counter path on every Windows UI language, and PDH reads the
    // machine-wide perflib provider (not WMI's hiperfcc adapter, which returns empty for a SYSTEM service).
    [DllImport("pdh.dll", CharSet = CharSet.Unicode)] static extern uint PdhOpenQuery(string szDataSource, IntPtr dwUserData, out IntPtr phQuery);
    [DllImport("pdh.dll", CharSet = CharSet.Unicode)] static extern uint PdhAddEnglishCounter(IntPtr hQuery, string szFullCounterPath, IntPtr dwUserData, out IntPtr phCounter);
    [DllImport("pdh.dll")] static extern uint PdhCollectQueryData(IntPtr hQuery);
    [DllImport("pdh.dll", CharSet = CharSet.Unicode)] static extern uint PdhGetFormattedCounterArray(IntPtr hCounter, uint dwFormat, ref uint lpdwBufferSize, out uint lpdwItemCount, IntPtr ItemBuffer);
    [DllImport("pdh.dll")] static extern uint PdhCloseQuery(IntPtr hQuery);
    const uint PDH_FMT_DOUBLE = 0x00000200, PDH_MORE_DATA = 0x800007D2;

    // Read all instances of one formatted (double) wildcard counter → {instanceName: value}.
    static Dictionary<string, double> PdhRead(IntPtr counter) {
        var map = new Dictionary<string, double>();
        uint size = 0, count = 0;
        if (PdhGetFormattedCounterArray(counter, PDH_FMT_DOUBLE, ref size, out count, IntPtr.Zero) != PDH_MORE_DATA || size == 0) return map;
        IntPtr buf = Marshal.AllocHGlobal((int)size);
        try {
            if (PdhGetFormattedCounterArray(counter, PDH_FMT_DOUBLE, ref size, out count, buf) != 0) return map;
            int ps = IntPtr.Size, valueOff = 2 * ps, itemSize = valueOff + 8;  // {LPWSTR szName; DWORD CStatus; <pad> double}
            for (int i = 0; i < count; i++) {
                IntPtr item = (IntPtr)(buf.ToInt64() + (long)i * itemSize);
                IntPtr namePtr = Marshal.ReadIntPtr(item, 0);
                string name = namePtr == IntPtr.Zero ? null : Marshal.PtrToStringUni(namePtr);
                uint cstatus = (uint)Marshal.ReadInt32(item, ps);
                double val = BitConverter.Int64BitsToDouble(Marshal.ReadInt64(item, valueOff));
                if (name != null && cstatus < 0x80000000) map[name] = val;  // skip error statuses
            }
        } finally { Marshal.FreeHGlobal(buf); }
        return map;
    }

    // Fill util (max engine % per LUID), mem and shared (dedicated/shared bytes per LUID) from PDH.
    static void GpuPdh(Dictionary<string, double> util, Dictionary<string, double> mem, Dictionary<string, double> shared) {
        IntPtr q;
        if (PdhOpenQuery(null, IntPtr.Zero, out q) != 0) return;
        try {
            IntPtr cEng = IntPtr.Zero, cDed = IntPtr.Zero, cShr = IntPtr.Zero;
            bool okEng = PdhAddEnglishCounter(q, "\\GPU Engine(*)\\Utilization Percentage", IntPtr.Zero, out cEng) == 0;
            bool okDed = PdhAddEnglishCounter(q, "\\GPU Adapter Memory(*)\\Dedicated Usage", IntPtr.Zero, out cDed) == 0;
            bool okShr = PdhAddEnglishCounter(q, "\\GPU Adapter Memory(*)\\Shared Usage", IntPtr.Zero, out cShr) == 0;
            if (!okEng && !okDed) return;
            PdhCollectQueryData(q);
            System.Threading.Thread.Sleep(500);  // Utilization Percentage is time-based: needs a second sample
            PdhCollectQueryData(q);
            // Sum each engine type over all processes/sessions, then take the busiest type per adapter – like Task Manager.
            if (okEng) {
                var perType = new Dictionary<string, double>();  // "luid|engtype" -> summed %
                foreach (var kv in PdhRead(cEng)) {
                    var mm = System.Text.RegularExpressions.Regex.Match(kv.Key, "luid_(0x[0-9a-f]+_0x[0-9a-f]+)_phys_\\d+_eng_\\d+_engtype_(.+)$", System.Text.RegularExpressions.RegexOptions.IgnoreCase);
                    if (!mm.Success) continue;
                    string pk = mm.Groups[1].Value.ToLowerInvariant() + "|" + mm.Groups[2].Value;
                    perType[pk] = (perType.ContainsKey(pk) ? perType[pk] : 0) + kv.Value;
                }
                foreach (var kv in perType) {
                    string l = kv.Key.Substring(0, kv.Key.IndexOf('|'));
                    if (!util.ContainsKey(l) || kv.Value > util[l]) util[l] = util.ContainsKey(l) ? Math.Max(util[l], kv.Value) : kv.Value;
                }
            }
            if (okDed) foreach (var kv in PdhRead(cDed)) {
                var mm = System.Text.RegularExpressions.Regex.Match(kv.Key, "luid_(0x[0-9a-f]+_0x[0-9a-f]+)_phys", System.Text.RegularExpressions.RegexOptions.IgnoreCase);
                if (mm.Success) { string l = mm.Groups[1].Value.ToLowerInvariant(); mem[l] = (mem.ContainsKey(l) ? mem[l] : 0) + kv.Value; }
            }
            if (okShr) foreach (var kv in PdhRead(cShr)) {
                var mm = System.Text.RegularExpressions.Regex.Match(kv.Key, "luid_(0x[0-9a-f]+_0x[0-9a-f]+)_phys", System.Text.RegularExpressions.RegexOptions.IgnoreCase);
                if (mm.Success) { string l = mm.Groups[1].Value.ToLowerInvariant(); shared[l] = (shared.ContainsKey(l) ? shared[l] : 0) + kv.Value; }
            }
        } catch {} finally { PdhCloseQuery(q); }
    }
}
}
