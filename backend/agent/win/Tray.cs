// Tray icon for the service agent. The tray UI itself is the proven PowerShell script (runs in the user's session –
// only the agent itself had to stop being a script). The service writes tray\status.json and launches the tray in
// each interactive session; "Agent neu starten" runs the \ITManager\AgentRestart task (restarts the service).
using System;
using System.Collections.Generic;
using System.Diagnostics;
using System.IO;
using System.Text;
using Microsoft.Win32;

namespace ItmAgent {
public static class Tray {
    static readonly string Base = Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.CommonApplicationData), "ITManager");
    static readonly string Dir = Path.Combine(Base, "tray");
    const string TrayB64 = "QWRkLVR5cGUgLUFzc2VtYmx5TmFtZSBTeXN0ZW0uV2luZG93cy5Gb3JtcywgU3lzdGVtLkRyYXdpbmcKJGxvY2sgPSBOZXctT2JqZWN0IFRocmVhZGluZy5NdXRleCgkZmFsc2UsICdMb2NhbFxJVE1hbmFnZXJUcmF5JykKdHJ5IHsgaWYgKC1ub3QgJGxvY2suV2FpdE9uZSgwKSkgeyBleGl0IH0gfSBjYXRjaCBbVGhyZWFkaW5nLkFiYW5kb25lZE11dGV4RXhjZXB0aW9uXSB7IH0KW1dpbmRvd3MuRm9ybXMuQXBwbGljYXRpb25dOjpFbmFibGVWaXN1YWxTdHlsZXMoKQokZGlyID0gU3BsaXQtUGF0aCAtUGFyZW50ICRNeUludm9jYXRpb24uTXlDb21tYW5kLlBhdGgKJGJhc2UgPSBTcGxpdC1QYXRoIC1QYXJlbnQgJGRpcgokc2VsZiA9ICRNeUludm9jYXRpb24uTXlDb21tYW5kLlBhdGgKJHNlbGZTdGFtcCA9IChHZXQtSXRlbSAkc2VsZikuTGFzdFdyaXRlVGltZVV0Ywokc3RhdHVzRmlsZSA9IEpvaW4tUGF0aCAkZGlyICdzdGF0dXMuanNvbicKJGxvZ0ZpbGUgPSBKb2luLVBhdGggJGJhc2UgJ2xvZ1xhZ2VudC5sb2cnCiRoZWxwVmJzID0gSm9pbi1QYXRoICRiYXNlICdoZWxwXEhpbGZlLnZicycKCmZ1bmN0aW9uIFJlYWQtU3RhdHVzIHsgdHJ5IHsgR2V0LUNvbnRlbnQgJHN0YXR1c0ZpbGUgLVJhdyAtRW5jb2RpbmcgVVRGOCB8IENvbnZlcnRGcm9tLUpzb24gfSBjYXRjaCB7ICRudWxsIH0gfQpmdW5jdGlvbiBHZXQtTm93IHsgW0RhdGVUaW1lT2Zmc2V0XTo6VXRjTm93LlRvVW5peFRpbWVTZWNvbmRzKCkgfQpmdW5jdGlvbiBGb3JtYXQtVHMoJHRzKSB7IGlmICgkdHMpIHsgW0RhdGVUaW1lT2Zmc2V0XTo6RnJvbVVuaXhUaW1lU2Vjb25kcyhbaW50NjRdJHRzKS5Mb2NhbERhdGVUaW1lLlRvU3RyaW5nKCdkZC5NTS55eXl5IEhIOm1tOnNzJykgfSBlbHNlIHsgJ+KAkycgfSB9CmZ1bmN0aW9uIEdldC1TdGF0ZSgkcykgewogIGlmICgtbm90ICRzKSB7IHJldHVybiBAKCdyZWQnLCAnQWdlbnQgbMOkdWZ0IG5pY2h0JykgfQogIGlmICgoR2V0LU5vdykgLSBbaW50NjRdJHMudHMgLWd0IDEyMCkgeyByZXR1cm4gQCgncmVkJywgJ0FnZW50IHJlYWdpZXJ0IG5pY2h0JykgfQogIGlmICgkcy5jb25uZWN0ZWQgLW9yICgkcy5sYXN0X3JlcG9ydCAtYW5kIChHZXQtTm93KSAtIFtpbnQ2NF0kcy5sYXN0X3JlcG9ydCAtbHQgNjApKSB7IHJldHVybiBAKCdncmVlbicsICdWZXJidW5kZW4nKSB9CiAgcmV0dXJuIEAoJ3llbGxvdycsICdLZWluZSBWZXJiaW5kdW5nIHp1bSBTZXJ2ZXInKQp9CgojIG9uZSBpY29uIHBlciBzdGF0ZTogdGhlIGJyYW5kIGljb24gKGlmIGFueSkgd2l0aCBhIGNvbG91cmVkIGRvdCwgb3RoZXJ3aXNlIGp1c3QgdGhlIGRvdAokYnJhbmQgPSAkbnVsbAp0cnkgeyAkYnJhbmQgPSBOZXctT2JqZWN0IERyYXdpbmcuQml0bWFwIChOZXctT2JqZWN0IElPLk1lbW9yeVN0cmVhbSAoLCBbSU8uRmlsZV06OlJlYWRBbGxCeXRlcygoSm9pbi1QYXRoICRiYXNlICdoZWxwXGljb24ucG5nJykpKSkgfSBjYXRjaCB7IH0KJGNvbG9ycyA9IEB7IGdyZWVuID0gW0RyYXdpbmcuQ29sb3JdOjpGcm9tQXJnYigzNCwgMTk3LCA5NCk7IHllbGxvdyA9IFtEcmF3aW5nLkNvbG9yXTo6RnJvbUFyZ2IoMjM0LCAxNzksIDgpOyByZWQgPSBbRHJhd2luZy5Db2xvcl06OkZyb21BcmdiKDIzOSwgNjgsIDY4KSB9CiRpY29ucyA9IEB7fQpmb3JlYWNoICgkayBpbiAkY29sb3JzLktleXMpIHsKICAkc3ogPSBbV2luZG93cy5Gb3Jtcy5TeXN0ZW1JbmZvcm1hdGlvbl06OlNtYWxsSWNvblNpemUuV2lkdGgKICAkYm1wID0gTmV3LU9iamVjdCBEcmF3aW5nLkJpdG1hcCAkc3osICRzegogICRnID0gW0RyYXdpbmcuR3JhcGhpY3NdOjpGcm9tSW1hZ2UoJGJtcCk7ICRnLlNtb290aGluZ01vZGUgPSAnQW50aUFsaWFzJzsgJGcuSW50ZXJwb2xhdGlvbk1vZGUgPSAnSGlnaFF1YWxpdHlCaWN1YmljJwogIGlmICgkYnJhbmQpIHsKICAgICRnLkRyYXdJbWFnZSgkYnJhbmQsIDAsIDAsICRzeiwgJHN6KQogICAgJGQgPSBbaW50XVtNYXRoXTo6Um91bmQoJHN6ICogMC41Nik7ICRvID0gJHN6IC0gJGQKICAgICRnLkZpbGxFbGxpcHNlKChOZXctT2JqZWN0IERyYXdpbmcuU29saWRCcnVzaCAoW0RyYXdpbmcuQ29sb3JdOjpXaGl0ZSkpLCAkbyAtIDEsICRvIC0gMSwgJGQgKyAxLCAkZCArIDEpCiAgICAkZy5GaWxsRWxsaXBzZSgoTmV3LU9iamVjdCBEcmF3aW5nLlNvbGlkQnJ1c2ggJGNvbG9yc1ska10pLCAkbywgJG8sICRkIC0gMSwgJGQgLSAxKQogIH0gZWxzZSB7CiAgICAkZy5GaWxsRWxsaXBzZSgoTmV3LU9iamVjdCBEcmF3aW5nLlNvbGlkQnJ1c2ggJGNvbG9yc1ska10pLCAxLCAxLCAkc3ogLSAzLCAkc3ogLSAzKQogICAgJGcuRHJhd0VsbGlwc2UoKE5ldy1PYmplY3QgRHJhd2luZy5QZW4gKFtEcmF3aW5nLkNvbG9yXTo6RnJvbUFyZ2IoNjAsIDAsIDAsIDApKSksIDEsIDEsICRzeiAtIDMsICRzeiAtIDMpCiAgfQogICRnLkRpc3Bvc2UoKQogICRpY29uc1ska10gPSBbRHJhd2luZy5JY29uXTo6RnJvbUhhbmRsZSgkYm1wLkdldEhpY29uKCkpCn0KCiRuaSA9IE5ldy1PYmplY3QgV2luZG93cy5Gb3Jtcy5Ob3RpZnlJY29uCiRtZW51ID0gTmV3LU9iamVjdCBXaW5kb3dzLkZvcm1zLkNvbnRleHRNZW51U3RyaXAKZnVuY3Rpb24gQWRkLUl0ZW0oJHRleHQsICRhY3Rpb24sIFtib29sXSRib2xkID0gJGZhbHNlKSB7CiAgJGkgPSBOZXctT2JqZWN0IFdpbmRvd3MuRm9ybXMuVG9vbFN0cmlwTWVudUl0ZW0gJHRleHQKICBpZiAoJGFjdGlvbikgeyAkaS5BZGRfQ2xpY2soJGFjdGlvbikgfSBlbHNlIHsgJGkuRW5hYmxlZCA9ICRmYWxzZSB9CiAgaWYgKCRib2xkKSB7ICRpLkZvbnQgPSBOZXctT2JqZWN0IERyYXdpbmcuRm9udCgkaS5Gb250LCBbRHJhd2luZy5Gb250U3R5bGVdOjpCb2xkKSB9CiAgW3ZvaWRdJG1lbnUuSXRlbXMuQWRkKCRpKTsgJGkKfQokbWlUaXRsZSA9IEFkZC1JdGVtICdJVC1NYW5hZ2VyLUFnZW50JyAkbnVsbCAkdHJ1ZQokbWlTdGF0ZSA9IEFkZC1JdGVtICcnICRudWxsCiRtaVNlZW4gPSBBZGQtSXRlbSAnJyAkbnVsbApbdm9pZF0kbWVudS5JdGVtcy5BZGQoKE5ldy1PYmplY3QgV2luZG93cy5Gb3Jtcy5Ub29sU3RyaXBTZXBhcmF0b3IpKQokc2hvd1N0YXR1cyA9IHsKICAkcyA9IFJlYWQtU3RhdHVzOyAkc3QgPSBHZXQtU3RhdGUgJHMKICAkbGluZXMgPSBAKCJTdGF0dXM6ICQoJHN0WzFdKSIpCiAgaWYgKCRzKSB7CiAgICAkbGluZXMgKz0gIkNvbXB1dGVyOiAkKCRzLmNvbXB1dGVyKSIsICJTZXJ2ZXI6ICQoJHMuc2VydmVyKSIsICJBZ2VudC1WZXJzaW9uOiAkKCRzLnZlcnNpb24pIiwgIkzDpHVmdCBzZWl0OiAkKEZvcm1hdC1UcyAkcy5zdGFydGVkKSIsCiAgICAgICJMZXR6dGUgTWVsZHVuZyBhbiBkZW4gU2VydmVyOiAkKEZvcm1hdC1UcyAkcy5sYXN0X3JlcG9ydCkiCiAgICBpZiAoJHMubGFzdF9lcnJvcikgeyAkbGluZXMgKz0gJycsICJMZXR6dGVyIEZlaGxlciAoJChGb3JtYXQtVHMgJHMubGFzdF9lcnJvci50cykpOiIsICRzLmxhc3RfZXJyb3IubXNnIH0KICB9CiAgW3ZvaWRdW1dpbmRvd3MuRm9ybXMuTWVzc2FnZUJveF06OlNob3coKCRsaW5lcyAtam9pbiAiYHJgbiIpLCAkbWlUaXRsZS5UZXh0LCAnT0snLCAkKGlmICgkc3RbMF0gLWVxICdncmVlbicpIHsgJ0luZm9ybWF0aW9uJyB9IGVsc2UgeyAnV2FybmluZycgfSkpCn0KJG1pU3RhdHVzID0gQWRkLUl0ZW0gJ1N0YXR1cyBhbnplaWdlbiDigKYnICRzaG93U3RhdHVzCiRtaVN0YXR1cy5Gb250ID0gTmV3LU9iamVjdCBEcmF3aW5nLkZvbnQoJG1pU3RhdHVzLkZvbnQsIFtEcmF3aW5nLkZvbnRTdHlsZV06OkJvbGQpClt2b2lkXShBZGQtSXRlbSAnQWdlbnQgbmV1IHN0YXJ0ZW4nIHsKICB0cnkgewogICAgJHN2YyA9IE5ldy1PYmplY3QgLUNvbU9iamVjdCBTY2hlZHVsZS5TZXJ2aWNlOyAkc3ZjLkNvbm5lY3QoKQogICAgW3ZvaWRdJHN2Yy5HZXRGb2xkZXIoJ1xJVE1hbmFnZXInKS5HZXRUYXNrKCdBZ2VudFJlc3RhcnQnKS5SdW4oJG51bGwpCiAgICAkbmkuU2hvd0JhbGxvb25UaXAoNDAwMCwgJG1pVGl0bGUuVGV4dCwgJ0RlciBBZ2VudCB3aXJkIG5ldSBnZXN0YXJ0ZXQuIERhcyBkYXVlcnQgZXR3YSBlaW5lIGhhbGJlIE1pbnV0ZS4nLCAnSW5mbycpCiAgfSBjYXRjaCB7CiAgICBbdm9pZF1bV2luZG93cy5Gb3Jtcy5NZXNzYWdlQm94XTo6U2hvdygiRGVyIEFnZW50IGtvbm50ZSBuaWNodCBuZXUgZ2VzdGFydGV0IHdlcmRlbjpgcmBuJCgkXy5FeGNlcHRpb24uTWVzc2FnZSkiLCAkbWlUaXRsZS5UZXh0LCAnT0snLCAnRXJyb3InKQogIH0KfSkKW3ZvaWRdKEFkZC1JdGVtICdGZWhsZXJwcm90b2tvbGwgYW56ZWlnZW4nIHsKICBpZiAoVGVzdC1QYXRoICRsb2dGaWxlKSB7IFN0YXJ0LVByb2Nlc3Mgbm90ZXBhZC5leGUgLUFyZ3VtZW50TGlzdCAoJyInICsgJGxvZ0ZpbGUgKyAnIicpIH0KICBlbHNlIHsgW3ZvaWRdW1dpbmRvd3MuRm9ybXMuTWVzc2FnZUJveF06OlNob3coJ0VzIGdpYnQgbm9jaCBrZWluIFByb3Rva29sbC4nLCAkbWlUaXRsZS5UZXh0LCAnT0snLCAnSW5mb3JtYXRpb24nKSB9Cn0pCiRtaUhlbHAgPSBBZGQtSXRlbSAnUHJvYmxlbSBtZWxkZW4g4oCmJyB7IFN0YXJ0LVByb2Nlc3Mgd3NjcmlwdC5leGUgLUFyZ3VtZW50TGlzdCAoJyInICsgJGhlbHBWYnMgKyAnIicpIH0KJG5pLkNvbnRleHRNZW51U3RyaXAgPSAkbWVudQokbmkuQWRkX01vdXNlRG91YmxlQ2xpY2soJHNob3dTdGF0dXMpCgpmdW5jdGlvbiBVcGRhdGUtVHJheSB7CiAgJHMgPSBSZWFkLVN0YXR1czsgJHN0ID0gR2V0LVN0YXRlICRzCiAgJHRpdGxlID0gaWYgKCRzLmNvbXBhbnkpIHsgIiQoJHMuY29tcGFueSkg4oCTIEFnZW50IiB9IGVsc2UgeyAnSVQtTWFuYWdlci1BZ2VudCcgfQogICRtaVRpdGxlLlRleHQgPSAkdGl0bGUKICAkbWlTdGF0ZS5UZXh0ID0gIlN0YXR1czogJCgkc3RbMV0pIgogICRtaVNlZW4uVGV4dCA9IGlmICgkcy5sYXN0X3JlcG9ydCkgeyAiTGV0enRlIE1lbGR1bmc6ICQoRm9ybWF0LVRzICRzLmxhc3RfcmVwb3J0KSIgfSBlbHNlIHsgJ0xldHp0ZSBNZWxkdW5nOiDigJMnIH0KICAkbWlIZWxwLlZpc2libGUgPSBUZXN0LVBhdGggJGhlbHBWYnMKICAkdGlwID0gIiR0aXRsZWBuJCgkc3RbMV0pIgogICRuaS5UZXh0ID0gaWYgKCR0aXAuTGVuZ3RoIC1ndCA2MykgeyAkdGlwLlN1YnN0cmluZygwLCA2MykgfSBlbHNlIHsgJHRpcCB9CiAgJG5pLkljb24gPSAkaWNvbnNbJHN0WzBdXQp9ClVwZGF0ZS1UcmF5CiRuaS5WaXNpYmxlID0gJHRydWUKCiR0aW1lciA9IE5ldy1PYmplY3QgV2luZG93cy5Gb3Jtcy5UaW1lcgokdGltZXIuSW50ZXJ2YWwgPSA1MDAwCiR0aW1lci5BZGRfVGljayh7CiAgIyB0aGUgYWdlbnQgcmVwbGFjZWQgdGhpcyBzY3JpcHQgKG5ldyB2ZXJzaW9uKTogc3RhcnQgdGhlIG5ldyBvbmUgYW5kIGxlYXZlCiAgJG5vdyA9IChHZXQtSXRlbSAkc2VsZiAtRXJyb3JBY3Rpb24gU2lsZW50bHlDb250aW51ZSkuTGFzdFdyaXRlVGltZVV0YwogIGlmICgkbm93IC1hbmQgJG5vdyAtbmUgJHNlbGZTdGFtcCkgewogICAgJHRpbWVyLlN0b3AoKTsgJG5pLlZpc2libGUgPSAkZmFsc2U7ICRuaS5EaXNwb3NlKCkKICAgIHRyeSB7ICRsb2NrLlJlbGVhc2VNdXRleCgpIH0gY2F0Y2ggeyB9CiAgICBTdGFydC1Qcm9jZXNzIHdzY3JpcHQuZXhlIC1Bcmd1bWVudExpc3QgKCciJyArIChKb2luLVBhdGggJGRpciAnVHJheS52YnMnKSArICciJykKICAgIFtXaW5kb3dzLkZvcm1zLkFwcGxpY2F0aW9uXTo6RXhpdCgpOyByZXR1cm4KICB9CiAgVXBkYXRlLVRyYXkKfSkKJHRpbWVyLlN0YXJ0KCkKW1dpbmRvd3MuRm9ybXMuQXBwbGljYXRpb25dOjpSdW4oKQ==";

    public static void Install() {
        try {
            Directory.CreateDirectory(Dir);
            Run("icacls", "\"" + Dir + "\" /inheritance:r /grant:r \"*S-1-5-18:(OI)(CI)F\" \"*S-1-5-32-544:(OI)(CI)F\" \"*S-1-5-32-545:(OI)(CI)RX\"");
            byte[] ps1 = WithBom(Convert.FromBase64String(TrayB64));
            string ps1Path = Path.Combine(Dir, "Tray.ps1");
            if (!File.Exists(ps1Path) || !BytesEqual(File.ReadAllBytes(ps1Path), ps1)) File.WriteAllBytes(ps1Path, ps1);
            string sys = Environment.GetFolderPath(Environment.SpecialFolder.System);
            string pwsh = Path.Combine(sys, @"WindowsPowerShell\v1.0\powershell.exe");
            string vbs = "CreateObject(\"WScript.Shell\").Run \"\"\"" + pwsh + "\"\" -NoProfile -ExecutionPolicy Bypass -STA -WindowStyle Hidden -File \"\"" + ps1Path + "\"\"\", 0, False";
            File.WriteAllText(Path.Combine(Dir, "Tray.vbs"), vbs, new ASCIIEncoding());
            string run = "\"" + Path.Combine(sys, "wscript.exe") + "\" \"" + Path.Combine(Dir, "Tray.vbs") + "\"";
            using (var k = Registry.LocalMachine.OpenSubKey(@"SOFTWARE\Microsoft\Windows\CurrentVersion\Run", true)) if (k != null) k.SetValue("ITManagerTray", run);
            // AgentRestart task (the tray calls it): restart the service
            Run("schtasks", "/delete /tn \"\\ITManager\\AgentRestart\" /f");
            Run("schtasks", "/create /ru SYSTEM /rl HIGHEST /sc ONCE /st 00:00 /tn \"\\ITManager\\AgentRestart\" /tr \"cmd /c net stop ITManagerAgent & net start ITManagerAgent\" /f");
        } catch {}
    }

    // start the tray in every interactive session that does not have one yet (the service runs in session 0)
    public static void StartSessions() {
        try {
            string vbs = Path.Combine(Dir, "Tray.vbs");
            if (!File.Exists(vbs)) return;
            var have = new HashSet<string>();
            foreach (var p in WmiProcesses("powershell.exe")) if ((p.Item3 ?? "").IndexOf(@"\tray\Tray.ps1", StringComparison.OrdinalIgnoreCase) >= 0) have.Add(p.Item2);
            foreach (var p in WmiProcesses("explorer.exe")) {
                string sid = p.Item2; if (have.Contains(sid)) continue;
                string owner = p.Item4; if (string.IsNullOrEmpty(owner)) continue;
                string tn = "\\ITManager\\Tray-" + sid;
                Run("schtasks", "/create /ru \"" + owner + "\" /it /rl LIMITED /sc ONCE /st 00:00 /tn \"" + tn + "\" /tr \"wscript.exe \\\"" + vbs + "\\\"\" /f");
                Run("schtasks", "/run /tn \"" + tn + "\"");
                System.Threading.Thread.Sleep(2500);
                Run("schtasks", "/delete /tn \"" + tn + "\" /f");
                have.Add(sid);
            }
        } catch {}
    }

    // (ProcessId, SessionId, CommandLine, Owner "domain\user")
    static List<Tuple<string, string, string, string>> WmiProcesses(string name) {
        var list = new List<Tuple<string, string, string, string>>();
        try {
            var s = new System.Management.ManagementObjectSearcher("SELECT * FROM Win32_Process WHERE Name='" + name + "'");
            foreach (System.Management.ManagementObject o in s.Get()) {
                string sid = Convert.ToString(o["SessionId"]); string cmd = o["CommandLine"] as string; string owner = null;
                try { var r = o.InvokeMethod("GetOwner", null, null); if (Convert.ToUInt32(r["ReturnValue"]) == 0) { var u = r["User"] as string; var d = r["Domain"] as string; if (!string.IsNullOrEmpty(u)) owner = (string.IsNullOrEmpty(d) ? "" : d + "\\") + u; } } catch {}
                list.Add(Tuple.Create(Convert.ToString(o["ProcessId"]), sid, cmd, owner));
            }
        } catch {}
        return list;
    }

    static byte[] WithBom(byte[] b) { if (b.Length >= 3 && b[0] == 0xEF && b[1] == 0xBB && b[2] == 0xBF) return b; var r = new byte[b.Length + 3]; r[0] = 0xEF; r[1] = 0xBB; r[2] = 0xBF; Array.Copy(b, 0, r, 3, b.Length); return r; }
    static bool BytesEqual(byte[] a, byte[] b) { if (a.Length != b.Length) return false; for (int i = 0; i < a.Length; i++) if (a[i] != b[i]) return false; return true; }
    static void Run(string f, string a) { try { var p = Process.Start(new ProcessStartInfo(f, a) { UseShellExecute = false, CreateNoWindow = true, RedirectStandardOutput = true, RedirectStandardError = true }); p.StandardOutput.ReadToEnd(); p.StandardError.ReadToEnd(); p.WaitForExit(20000); } catch {} }
}
}
