// IT-Manager agent – Bereitstellung des "Problem melden"-Formulars durch den Dienst-Agenten.
//
// Der alte PowerShell-Agent schrieb das Hilfe-Formular (Hilfe.ps1/Hilfe.vbs + Desktop-Verknüpfung) über Update-Help.
// Der kompilierte Dienst übernahm bisher nur das Weiterleiten der Outbox (Help.cs), nicht das Anlegen des Formulars –
// ein neuer Formular-Stand (z. B. der "Bildschirm aufnehmen"-Button) erreichte die Clients also nie. Diese Klasse
// schließt die Lücke analog zu Tray.cs: das Formular-Skript ist als Base64 eingebettet und wird – gesteuert über die
// help_config vom Server – auf die Platte geschrieben; Verknüpfung/Icon/Logo werden wie beim PowerShell-Agenten gepflegt.
using System;
using System.Diagnostics;
using System.IO;
using System.Net;
using System.Text;

namespace ItmAgent {

public static class HelpForm {
    static readonly string Base = Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.CommonApplicationData), "ITManager");
    static readonly string HelpDir = Path.Combine(Base, "help");
    static readonly string Outbox = Path.Combine(HelpDir, "outbox");
    static string _state;
    static DateTime _synced = DateTime.MinValue;

    // Base64 von $HelpUi aus itm-agent.ps1 (identischer Formular-Code wie beim PowerShell-Agenten, inkl. Screenshot-Button)
    const string FormB64 = "QWRkLVR5cGUgLUFzc2VtYmx5TmFtZSBTeXN0ZW0uV2luZG93cy5Gb3JtcywgU3lzdGVtLkRyYXdpbmcKW1N5c3RlbS5XaW5kb3dzLkZvcm1zLkFwcGxpY2F0aW9uXTo6RW5hYmxlVmlzdWFsU3R5bGVzKCkKJGRpciA9IFNwbGl0LVBhdGggLVBhcmVudCAkTXlJbnZvY2F0aW9uLk15Q29tbWFuZC5QYXRoCiRvdXQgPSBKb2luLVBhdGggJGRpciAnb3V0Ym94JwokY2ZnID0gTmV3LU9iamVjdCBQU09iamVjdCAtUHJvcGVydHkgQHsgY29tcGFueSA9ICdJVC1TdXBwb3J0JyB9CnRyeSB7ICRjZmcgPSBHZXQtQ29udGVudCAoSm9pbi1QYXRoICRkaXIgJ2hlbHAuanNvbicpIC1SYXcgLUVuY29kaW5nIFVURjggfCBDb252ZXJ0RnJvbS1Kc29uIH0gY2F0Y2ggeyB9CiRmdWxsTmFtZSA9ICRlbnY6VVNFUk5BTUUKdHJ5IHsgJGZuID0gKFthZHNpXSJXaW5OVDovLyRlbnY6VVNFUkRPTUFJTi8kZW52OlVTRVJOQU1FLHVzZXIiKS5GdWxsTmFtZTsgaWYgKCRmbikgeyAkZnVsbE5hbWUgPSBbc3RyaW5nXSRmbiB9IH0gY2F0Y2ggeyB9CgokZiA9IE5ldy1PYmplY3QgV2luZG93cy5Gb3Jtcy5Gb3JtCiRmLlRleHQgPSAiJCgkY2ZnLmNvbXBhbnkpIC0gUHJvYmxlbSBtZWxkZW4iCiRmLkZvbnQgPSBOZXctT2JqZWN0IERyYXdpbmcuRm9udCgnU2Vnb2UgVUknLCAxMCkKJGYuQ2xpZW50U2l6ZSA9IE5ldy1PYmplY3QgRHJhd2luZy5TaXplKDUyMCwgNjAwKQokZi5TdGFydFBvc2l0aW9uID0gJ0NlbnRlclNjcmVlbic7ICRmLkZvcm1Cb3JkZXJTdHlsZSA9ICdGaXhlZERpYWxvZyc7ICRmLk1heGltaXplQm94ID0gJGZhbHNlOyAkZi5NaW5pbWl6ZUJveCA9ICRmYWxzZTsgJGYuVG9wTW9zdCA9ICR0cnVlCiRhcHBJY29uID0gJG51bGwKZnVuY3Rpb24gUmVhZC1JbWFnZSgkcCkgeyBOZXctT2JqZWN0IERyYXdpbmcuQml0bWFwIChOZXctT2JqZWN0IElPLk1lbW9yeVN0cmVhbSAoLCBbSU8uRmlsZV06OlJlYWRBbGxCeXRlcygkcCkpKSB9ICAjIG5vIGZpbGUgbG9jayAodGhlIGFnZW50IHJlcGxhY2VzIHRoZW0pCnRyeSB7ICRhcHBJY29uID0gW0RyYXdpbmcuSWNvbl06OkZyb21IYW5kbGUoKFJlYWQtSW1hZ2UgKEpvaW4tUGF0aCAkZGlyICdpY29uLnBuZycpKS5HZXRIaWNvbigpKTsgJGYuSWNvbiA9ICRhcHBJY29uIH0gY2F0Y2ggeyB9CiR5ID0gMTQKJGxvZ29GaWxlID0gSm9pbi1QYXRoICRkaXIgJ2xvZ28ucG5nJwppZiAoVGVzdC1QYXRoICRsb2dvRmlsZSkgewogIHRyeSB7CiAgICAkcGljID0gTmV3LU9iamVjdCBXaW5kb3dzLkZvcm1zLlBpY3R1cmVCb3g7ICRwaWMuSW1hZ2UgPSBSZWFkLUltYWdlICRsb2dvRmlsZTsgJHBpYy5TaXplTW9kZSA9ICdab29tJwogICAgJHBpYy5Mb2NhdGlvbiA9IE5ldy1PYmplY3QgRHJhd2luZy5Qb2ludCgxNiwgJHkpOyAkcGljLlNpemUgPSBOZXctT2JqZWN0IERyYXdpbmcuU2l6ZSg0ODgsIDY0KTsgJGYuQ29udHJvbHMuQWRkKCRwaWMpOyAkeSArPSA3NgogIH0gY2F0Y2ggeyB9Cn0KZnVuY3Rpb24gQWRkLUxhYmVsKCR0ZXh0LCAkYm9sZCkgewogICRsID0gTmV3LU9iamVjdCBXaW5kb3dzLkZvcm1zLkxhYmVsOyAkbC5UZXh0ID0gJHRleHQ7ICRsLkxvY2F0aW9uID0gTmV3LU9iamVjdCBEcmF3aW5nLlBvaW50KDE2LCAkc2NyaXB0OnkpOyAkbC5BdXRvU2l6ZSA9ICR0cnVlCiAgaWYgKCRib2xkKSB7ICRsLkZvbnQgPSBOZXctT2JqZWN0IERyYXdpbmcuRm9udCgnU2Vnb2UgVUknLCAxMCwgW0RyYXdpbmcuRm9udFN0eWxlXTo6Qm9sZCkgfQogICRmLkNvbnRyb2xzLkFkZCgkbCk7ICRzY3JpcHQ6eSArPSAyNAp9CmZ1bmN0aW9uIEFkZC1Cb3goJHRleHQsICRoZWlnaHQpIHsKICAkYiA9IE5ldy1PYmplY3QgV2luZG93cy5Gb3Jtcy5UZXh0Qm94OyAkYi5Mb2NhdGlvbiA9IE5ldy1PYmplY3QgRHJhd2luZy5Qb2ludCgxNiwgJHNjcmlwdDp5KTsgJGIuV2lkdGggPSA0ODg7ICRiLlRleHQgPSAkdGV4dAogIGlmICgkaGVpZ2h0KSB7ICRiLk11bHRpbGluZSA9ICR0cnVlOyAkYi5IZWlnaHQgPSAkaGVpZ2h0OyAkYi5TY3JvbGxCYXJzID0gJ1ZlcnRpY2FsJyB9CiAgJGYuQ29udHJvbHMuQWRkKCRiKTsgJHNjcmlwdDp5ICs9ICRiLkhlaWdodCArIDEyOyByZXR1cm4gJGIKfQpmdW5jdGlvbiBBZGQtQ2hvaWNlKCRvcHRpb25zLCAkZGVmYXVsdCkgewogICRwID0gTmV3LU9iamVjdCBXaW5kb3dzLkZvcm1zLkZsb3dMYXlvdXRQYW5lbDsgJHAuTG9jYXRpb24gPSBOZXctT2JqZWN0IERyYXdpbmcuUG9pbnQoMTIsICRzY3JpcHQ6eSk7ICRwLlNpemUgPSBOZXctT2JqZWN0IERyYXdpbmcuU2l6ZSg0OTYsIDMwKQogICRyYWRpb3MgPSBAe30KICBmb3JlYWNoICgkbyBpbiAkb3B0aW9ucykgeyAkciA9IE5ldy1PYmplY3QgV2luZG93cy5Gb3Jtcy5SYWRpb0J1dHRvbjsgJHIuVGV4dCA9ICRvWzFdOyAkci5BdXRvU2l6ZSA9ICR0cnVlOyAkci5UYWcgPSAkb1swXTsgJHIuQ2hlY2tlZCA9ICgkb1swXSAtZXEgJGRlZmF1bHQpOyAkcC5Db250cm9scy5BZGQoJHIpOyAkcmFkaW9zWyRvWzBdXSA9ICRyIH0KICAkZi5Db250cm9scy5BZGQoJHApOyAkc2NyaXB0OnkgKz0gMzg7IHJldHVybiAkcmFkaW9zCn0KJGludHJvID0gTmV3LU9iamVjdCBXaW5kb3dzLkZvcm1zLkxhYmVsCiRpbnRyby5UZXh0ID0gIkJlc2NocmVpYmVuIFNpZSBJaHIgUHJvYmxlbSAtIGRpZSBNZWxkdW5nIGdlaHQgZGlyZWt0IGFuICQoJGNmZy5jb21wYW55KS4iCiRpbnRyby5Mb2NhdGlvbiA9IE5ldy1PYmplY3QgRHJhd2luZy5Qb2ludCgxNiwgJHkpOyAkaW50cm8uU2l6ZSA9IE5ldy1PYmplY3QgRHJhd2luZy5TaXplKDQ4OCwgNDApOyAkZi5Db250cm9scy5BZGQoJGludHJvKTsgJHkgKz0gNDYKQWRkLUxhYmVsICdJaHIgTmFtZScgJHRydWU7ICRuYW1lID0gQWRkLUJveCAkZnVsbE5hbWUgMApBZGQtTGFiZWwgJ1LDvGNrcnVmIHVudGVyIChUZWxlZm9uIG9kZXIgRS1NYWlsLCBvcHRpb25hbCknICR0cnVlOyAkY29udGFjdCA9IEFkZC1Cb3ggJycgMApBZGQtTGFiZWwgJ1dlciBoYXQgZGFzIFByb2JsZW0/JyAkdHJ1ZQokc2NvcGUgPSBBZGQtQ2hvaWNlIEAoQCgndXNlcicsICdOdXIgaWNoJyksIEAoJ2RlcGFydG1lbnQnLCAnTWVpbmUgQWJ0ZWlsdW5nJyksIEAoJ2NvbXBhbnknLCAnRGFzIGdhbnplIFVudGVybmVobWVuJykpICd1c2VyJwpBZGQtTGFiZWwgJ0t1cnpiZXNjaHJlaWJ1bmcnICR0cnVlOyAkc2hvcnQgPSBBZGQtQm94ICcnIDA7ICRzaG9ydC5NYXhMZW5ndGggPSAxNTAKQWRkLUxhYmVsICdEZXRhaWxzJyAkdHJ1ZTsgJGRldGFpbHMgPSBBZGQtQm94ICcnIDExMDsgJGRldGFpbHMuTWF4TGVuZ3RoID0gNjAwMApBZGQtTGFiZWwgJ1dpY2h0aWdrZWl0JyAkdHJ1ZQokcHJpbyA9IEFkZC1DaG9pY2UgQChAKCdoaWdoJywgJ1NlaHIgd2ljaHRpZycpLCBAKCdub3JtYWwnLCAnV2ljaHRpZycpLCBAKCdsb3cnLCAnTmljaHQgd2ljaHRpZycpKSAnbm9ybWFsJwojIFNjcmVlbnNob3QgKG9wdGlvbmFsKTogZGVyIGdhbnplIEJpbGRzY2hpcm0gd2lyZCBhdWZnZW5vbW1lbiB1bmQgYWxzIFBORyBtaXRnZXNjaGlja3QKQWRkLUxhYmVsICdTY3JlZW5zaG90IChvcHRpb25hbCknICR0cnVlCiRzY3JpcHQ6c2hvdEJ5dGVzID0gJG51bGwKJHNob3RQYW5lbCA9IE5ldy1PYmplY3QgV2luZG93cy5Gb3Jtcy5GbG93TGF5b3V0UGFuZWw7ICRzaG90UGFuZWwuTG9jYXRpb24gPSBOZXctT2JqZWN0IERyYXdpbmcuUG9pbnQoMTMsICRzY3JpcHQ6eSk7ICRzaG90UGFuZWwuU2l6ZSA9IE5ldy1PYmplY3QgRHJhd2luZy5TaXplKDQ5NCwgMzQpOyAkc2hvdFBhbmVsLldyYXBDb250ZW50cyA9ICRmYWxzZQokYnRuU2hvdCA9IE5ldy1PYmplY3QgV2luZG93cy5Gb3Jtcy5CdXR0b247ICRidG5TaG90LlRleHQgPSAnQmlsZHNjaGlybSBhdWZuZWhtZW4nOyAkYnRuU2hvdC5BdXRvU2l6ZSA9ICR0cnVlOyAkYnRuU2hvdC5IZWlnaHQgPSAyOAokYnRuU2hvdERlbCA9IE5ldy1PYmplY3QgV2luZG93cy5Gb3Jtcy5CdXR0b247ICRidG5TaG90RGVsLlRleHQgPSAnRW50ZmVybmVuJzsgJGJ0blNob3REZWwuQXV0b1NpemUgPSAkdHJ1ZTsgJGJ0blNob3REZWwuSGVpZ2h0ID0gMjg7ICRidG5TaG90RGVsLlZpc2libGUgPSAkZmFsc2UKJHNob3RQYW5lbC5Db250cm9scy5BZGQoJGJ0blNob3QpOyAkc2hvdFBhbmVsLkNvbnRyb2xzLkFkZCgkYnRuU2hvdERlbCk7ICRmLkNvbnRyb2xzLkFkZCgkc2hvdFBhbmVsKTsgJHNjcmlwdDp5ICs9IDQwCiRzaG90UGljID0gTmV3LU9iamVjdCBXaW5kb3dzLkZvcm1zLlBpY3R1cmVCb3g7ICRzaG90UGljLkxvY2F0aW9uID0gTmV3LU9iamVjdCBEcmF3aW5nLlBvaW50KDE2LCAkc2NyaXB0OnkpOyAkc2hvdFBpYy5TaXplID0gTmV3LU9iamVjdCBEcmF3aW5nLlNpemUoMjQ4LCAxNDApCiRzaG90UGljLlNpemVNb2RlID0gJ1pvb20nOyAkc2hvdFBpYy5Cb3JkZXJTdHlsZSA9ICdGaXhlZFNpbmdsZSc7ICRzaG90UGljLlZpc2libGUgPSAkZmFsc2U7ICRmLkNvbnRyb2xzLkFkZCgkc2hvdFBpYyk7ICRzY3JpcHQ6eSArPSAxNTAKJGJ0blNob3QuQWRkX0NsaWNrKHsKICAkZi5XaW5kb3dTdGF0ZSA9ICdNaW5pbWl6ZWQnOyBTdGFydC1TbGVlcCAtTWlsbGlzZWNvbmRzIDM1MDsgW1dpbmRvd3MuRm9ybXMuQXBwbGljYXRpb25dOjpEb0V2ZW50cygpCiAgdHJ5IHsKICAgICR2cyA9IFtXaW5kb3dzLkZvcm1zLlN5c3RlbUluZm9ybWF0aW9uXTo6VmlydHVhbFNjcmVlbgogICAgJGJtcCA9IE5ldy1PYmplY3QgRHJhd2luZy5CaXRtYXAgJHZzLldpZHRoLCAkdnMuSGVpZ2h0CiAgICAkZyA9IFtEcmF3aW5nLkdyYXBoaWNzXTo6RnJvbUltYWdlKCRibXApOyAkZy5Db3B5RnJvbVNjcmVlbigkdnMuTG9jYXRpb24sIFtEcmF3aW5nLlBvaW50XTo6RW1wdHksICR2cy5TaXplKTsgJGcuRGlzcG9zZSgpCiAgICAkc3JjID0gJGJtcAogICAgaWYgKCRibXAuV2lkdGggLWd0IDI1NjApIHsKICAgICAgJG5oID0gW2ludF0oJGJtcC5IZWlnaHQgKiAyNTYwIC8gJGJtcC5XaWR0aCk7ICRzY2FsZWQgPSBOZXctT2JqZWN0IERyYXdpbmcuQml0bWFwIDI1NjAsICRuaAogICAgICAkZzIgPSBbRHJhd2luZy5HcmFwaGljc106OkZyb21JbWFnZSgkc2NhbGVkKTsgJGcyLkludGVycG9sYXRpb25Nb2RlID0gJ0hpZ2hRdWFsaXR5QmljdWJpYyc7ICRnMi5EcmF3SW1hZ2UoJGJtcCwgMCwgMCwgMjU2MCwgJG5oKTsgJGcyLkRpc3Bvc2UoKTsgJHNyYyA9ICRzY2FsZWQKICAgIH0KICAgICRtcyA9IE5ldy1PYmplY3QgSU8uTWVtb3J5U3RyZWFtOyAkc3JjLlNhdmUoJG1zLCBbRHJhd2luZy5JbWFnaW5nLkltYWdlRm9ybWF0XTo6UG5nKTsgJHNjcmlwdDpzaG90Qnl0ZXMgPSAkbXMuVG9BcnJheSgpOyAkbXMuRGlzcG9zZSgpCiAgICBpZiAoJHNob3RQaWMuSW1hZ2UpIHsgJHNob3RQaWMuSW1hZ2UuRGlzcG9zZSgpIH0KICAgICRzaG90UGljLkltYWdlID0gTmV3LU9iamVjdCBEcmF3aW5nLkJpdG1hcCAoTmV3LU9iamVjdCBJTy5NZW1vcnlTdHJlYW0gKCwgJHNjcmlwdDpzaG90Qnl0ZXMpKQogICAgJHNob3RQaWMuVmlzaWJsZSA9ICR0cnVlOyAkYnRuU2hvdERlbC5WaXNpYmxlID0gJHRydWUKICAgIGlmICgkc3JjIC1uZSAkYm1wKSB7ICRzcmMuRGlzcG9zZSgpIH07ICRibXAuRGlzcG9zZSgpCiAgfSBjYXRjaCB7IFtXaW5kb3dzLkZvcm1zLk1lc3NhZ2VCb3hdOjpTaG93KCJEZXIgU2NyZWVuc2hvdCBrb25udGUgbmljaHQgZXJzdGVsbHQgd2VyZGVuOiAkXyIsICdQcm9ibGVtIG1lbGRlbicpIHwgT3V0LU51bGwgfQogICRmLldpbmRvd1N0YXRlID0gJ05vcm1hbCc7ICRmLkFjdGl2YXRlKCkKfSkKJGJ0blNob3REZWwuQWRkX0NsaWNrKHsgJHNjcmlwdDpzaG90Qnl0ZXMgPSAkbnVsbDsgaWYgKCRzaG90UGljLkltYWdlKSB7ICRzaG90UGljLkltYWdlLkRpc3Bvc2UoKTsgJHNob3RQaWMuSW1hZ2UgPSAkbnVsbCB9OyAkc2hvdFBpYy5WaXNpYmxlID0gJGZhbHNlOyAkYnRuU2hvdERlbC5WaXNpYmxlID0gJGZhbHNlIH0pCiRzZW5kID0gTmV3LU9iamVjdCBXaW5kb3dzLkZvcm1zLkJ1dHRvbjsgJHNlbmQuVGV4dCA9ICdTZW5kZW4nOyAkc2VuZC5Mb2NhdGlvbiA9IE5ldy1PYmplY3QgRHJhd2luZy5Qb2ludCgzMTgsICgkeSArIDYpKTsgJHNlbmQuU2l6ZSA9IE5ldy1PYmplY3QgRHJhd2luZy5TaXplKDkwLCAzMikKJGNhbmNlbCA9IE5ldy1PYmplY3QgV2luZG93cy5Gb3Jtcy5CdXR0b247ICRjYW5jZWwuVGV4dCA9ICdBYmJyZWNoZW4nOyAkY2FuY2VsLkxvY2F0aW9uID0gTmV3LU9iamVjdCBEcmF3aW5nLlBvaW50KDQxNCwgKCR5ICsgNikpOyAkY2FuY2VsLlNpemUgPSBOZXctT2JqZWN0IERyYXdpbmcuU2l6ZSg5MCwgMzIpCiRjYW5jZWwuQWRkX0NsaWNrKHsgJGYuQ2xvc2UoKSB9KTsgJGYuQWNjZXB0QnV0dG9uID0gJHNlbmQ7ICRmLkNhbmNlbEJ1dHRvbiA9ICRjYW5jZWwKJGYuQ29udHJvbHMuQWRkKCRzZW5kKTsgJGYuQ29udHJvbHMuQWRkKCRjYW5jZWwpCiRmLkNsaWVudFNpemUgPSBOZXctT2JqZWN0IERyYXdpbmcuU2l6ZSg1MjAsICgkeSArIDUyKSkKZnVuY3Rpb24gR2V0LUNob2ljZSgkcmFkaW9zKSB7IGZvcmVhY2ggKCRrIGluICRyYWRpb3MuS2V5cykgeyBpZiAoJHJhZGlvc1ska10uQ2hlY2tlZCkgeyByZXR1cm4gJGsgfSB9OyByZXR1cm4gJG51bGwgfQokc2VuZC5BZGRfQ2xpY2soewogIGlmICgtbm90ICRzaG9ydC5UZXh0LlRyaW0oKSkgeyBbV2luZG93cy5Gb3Jtcy5NZXNzYWdlQm94XTo6U2hvdygnQml0dGUgZ2ViZW4gU2llIGVpbmUgS3VyemJlc2NocmVpYnVuZyBlaW4uJywgJ1Byb2JsZW0gbWVsZGVuJykgfCBPdXQtTnVsbDsgJHNob3J0LkZvY3VzKCk7IHJldHVybiB9CiAgJGlkID0gW2d1aWRdOjpOZXdHdWlkKCkuVG9TdHJpbmcoKQogICRkYXRhID0gQHsgbmFtZSA9ICRuYW1lLlRleHQuVHJpbSgpOyBjb250YWN0ID0gJGNvbnRhY3QuVGV4dC5UcmltKCk7IHNjb3BlID0gKEdldC1DaG9pY2UgJHNjb3BlKTsgc2hvcnQgPSAkc2hvcnQuVGV4dC5UcmltKCk7CiAgICAgICAgICAgICBkZXRhaWxzID0gJGRldGFpbHMuVGV4dC5UcmltKCk7IHByaW9yaXR5ID0gKEdldC1DaG9pY2UgJHByaW8pOyBjb21wdXRlciA9ICRlbnY6Q09NUFVURVJOQU1FIH0gfCBDb252ZXJ0VG8tSnNvbiAtQ29tcHJlc3MKICB0cnkgewogICAgaWYgKCRzY3JpcHQ6c2hvdEJ5dGVzKSB7IFtJTy5GaWxlXTo6V3JpdGVBbGxCeXRlcygoSm9pbi1QYXRoICRvdXQgIiRpZC5wbmciKSwgJHNjcmlwdDpzaG90Qnl0ZXMpIH0gICMgdm9yIGRlciBKU09OIOKAkyBkaWUgSlNPTiBpc3QgZGVyIEF1c2zDtnNlcgogICAgW0lPLkZpbGVdOjpXcml0ZUFsbFRleHQoKEpvaW4tUGF0aCAkb3V0ICIkaWQudG1wIiksICRkYXRhLCAoTmV3LU9iamVjdCBUZXh0LlVURjhFbmNvZGluZyAkZmFsc2UpKQogICAgUmVuYW1lLUl0ZW0gKEpvaW4tUGF0aCAkb3V0ICIkaWQudG1wIikgIiRpZC5qc29uIgogIH0gY2F0Y2ggeyBbV2luZG93cy5Gb3Jtcy5NZXNzYWdlQm94XTo6U2hvdygiRGllIE1lbGR1bmcga29ubnRlIG5pY2h0IGdlc3BlaWNoZXJ0IHdlcmRlbjogJF8iLCAnUHJvYmxlbSBtZWxkZW4nLCAnT0snLCAnRXJyb3InKSB8IE91dC1OdWxsOyByZXR1cm4gfQogICRzY3JpcHQ6c2VudElkID0gJGlkCiAgJGYuQ2xvc2UoKQp9KQpbdm9pZF0kZi5TaG93RGlhbG9nKCkKaWYgKC1ub3QgJHNjcmlwdDpzZW50SWQpIHsgcmV0dXJuIH0KCiMgc21hbGwgY29uZmlybWF0aW9uOyB0aGUgdGlja2V0IG51bWJlciAob3IgYSByZWplY3Rpb24pIGlzIGZpbGxlZCBpbiBhcyBzb29uIGFzIHRoZSBhZ2VudCBoYXMgZGVsaXZlcmVkIHRoZSByZXBvcnQKJGMgPSBOZXctT2JqZWN0IFdpbmRvd3MuRm9ybXMuRm9ybQokYy5UZXh0ID0gIiQoJGNmZy5jb21wYW55KSAtIFByb2JsZW0gbWVsZGVuIjsgJGMuU3RhcnRQb3NpdGlvbiA9ICdDZW50ZXJTY3JlZW4nOyAkYy5Gb3JtQm9yZGVyU3R5bGUgPSAnRml4ZWREaWFsb2cnOyAkYy5NYXhpbWl6ZUJveCA9ICRmYWxzZTsgJGMuTWluaW1pemVCb3ggPSAkZmFsc2UKJGMuVG9wTW9zdCA9ICR0cnVlOyAkYy5TaG93SW5UYXNrYmFyID0gJHRydWU7IGlmICgkYXBwSWNvbikgeyAkYy5JY29uID0gJGFwcEljb24gfTsgJGMuQ2xpZW50U2l6ZSA9IE5ldy1PYmplY3QgRHJhd2luZy5TaXplKDM4MCwgMTMwKTsgJGMuRm9udCA9ICRmLkZvbnQKJGljbyA9IE5ldy1PYmplY3QgV2luZG93cy5Gb3Jtcy5QaWN0dXJlQm94OyAkaWNvLkltYWdlID0gW0RyYXdpbmcuU3lzdGVtSWNvbnNdOjpJbmZvcm1hdGlvbi5Ub0JpdG1hcCgpOyAkaWNvLkxvY2F0aW9uID0gTmV3LU9iamVjdCBEcmF3aW5nLlBvaW50KDE4LCAyMCk7ICRpY28uU2l6ZSA9IE5ldy1PYmplY3QgRHJhd2luZy5TaXplKDMyLCAzMikKJG1zZyA9IE5ldy1PYmplY3QgV2luZG93cy5Gb3Jtcy5MYWJlbDsgJG1zZy5Mb2NhdGlvbiA9IE5ldy1PYmplY3QgRHJhd2luZy5Qb2ludCg2NCwgMTgpOyAkbXNnLlNpemUgPSBOZXctT2JqZWN0IERyYXdpbmcuU2l6ZSgzMDAsIDY0KQokbXNnLlRleHQgPSAiVmllbGVuIERhbmshIElocmUgTWVsZHVuZyB3aXJkIGdlc2VuZGV0IC4uLiIKJG9rQnRuID0gTmV3LU9iamVjdCBXaW5kb3dzLkZvcm1zLkJ1dHRvbjsgJG9rQnRuLlRleHQgPSAnT0snOyAkb2tCdG4uU2l6ZSA9IE5ldy1PYmplY3QgRHJhd2luZy5TaXplKDkwLCAyOCk7ICRva0J0bi5Mb2NhdGlvbiA9IE5ldy1PYmplY3QgRHJhd2luZy5Qb2ludCgyNzIsIDkwKQokb2tCdG4uQWRkX0NsaWNrKHsgJGMuQ2xvc2UoKSB9KTsgJGMuQWNjZXB0QnV0dG9uID0gJG9rQnRuOyAkYy5DYW5jZWxCdXR0b24gPSAkb2tCdG4KJGMuQ29udHJvbHMuQWRkUmFuZ2UoQCgkaWNvLCAkbXNnLCAkb2tCdG4pKQokc2NyaXB0OnRpY2tzID0gMAokdGltZXIgPSBOZXctT2JqZWN0IFdpbmRvd3MuRm9ybXMuVGltZXI7ICR0aW1lci5JbnRlcnZhbCA9IDUwMAokdGltZXIuQWRkX1RpY2soewogICRzY3JpcHQ6dGlja3MrKwogICRva0YgPSBKb2luLVBhdGggJG91dCAiJCgkc2NyaXB0OnNlbnRJZCkub2siOyAkZXJyRiA9IEpvaW4tUGF0aCAkb3V0ICIkKCRzY3JpcHQ6c2VudElkKS5lcnIiCiAgaWYgKFRlc3QtUGF0aCAkb2tGKSB7ICR0aW1lci5TdG9wKCk7ICRtc2cuVGV4dCA9ICJWaWVsZW4gRGFuayEgSWhyZSBNZWxkdW5nIGlzdCBlaW5nZWdhbmdlbiAoTnIuICQoKEdldC1Db250ZW50ICRva0YgLVJhdykuVHJpbSgpKSkuYHJgbldpciBrw7xtbWVybiB1bnMgZGFydW0uIiB9CiAgZWxzZWlmIChUZXN0LVBhdGggJGVyckYpIHsgJHRpbWVyLlN0b3AoKTsgJGljby5JbWFnZSA9IFtEcmF3aW5nLlN5c3RlbUljb25zXTo6V2FybmluZy5Ub0JpdG1hcCgpOyAkbXNnLlRleHQgPSAiRGllIE1lbGR1bmcgd3VyZGUgYWJnZWxlaG50OiAkKChHZXQtQ29udGVudCAkZXJyRiAtUmF3IC1FbmNvZGluZyBVVEY4KS5UcmltKCkpIiB9CiAgZWxzZWlmICgkc2NyaXB0OnRpY2tzIC1nZSA2MCkgeyAkdGltZXIuU3RvcCgpOyAkbXNnLlRleHQgPSAiVmllbGVuIERhbmshIElocmUgTWVsZHVuZyB3dXJkZSBnZXNwZWljaGVydCB1bmQgd2lyZCBnZXNlbmRldCwgc29iYWxkIGVpbmUgVmVyYmluZHVuZyBiZXN0ZWh0LiIgfQp9KQokYy5BZGRfU2hvd24oeyAkdGltZXIuU3RhcnQoKTsgJG9rQnRuLkZvY3VzKCkgfSkKJGMuQWRkX0Zvcm1DbG9zZWQoeyAkdGltZXIuU3RvcCgpIH0pClt2b2lkXSRjLlNob3dEaWFsb2coKQo=";

    static string Q(string s) { return "'" + (s ?? "").Replace("'", "''") + "'"; }

    public static void Provision(string url, string token, string cfgJson) {
        if (string.IsNullOrEmpty(cfgJson)) return;
        var cfg = Channel.Json.Parse(cfgJson);
        bool enabled = cfg.Get("enabled") == "true";
        string name = cfg.Get("name"); if (string.IsNullOrEmpty(name)) name = "Hilfe";
        string company = cfg.Get("company"); if (string.IsNullOrEmpty(company)) company = "IT-Support";
        string icon = cfg.Get("icon") ?? "", logo = cfg.Get("logo") ?? "";
        string state = enabled + "|" + name + "|" + company + "|" + icon + "|" + logo + "|" + Ver.V;
        if (state == _state && (DateTime.Now - _synced).TotalMinutes < 60) return;
        _state = state; _synced = DateTime.Now;

        if (!enabled) { Shortcut(name, company, false, ""); return; }
        try {
            Directory.CreateDirectory(Outbox);
            File.WriteAllText(Path.Combine(HelpDir, "Hilfe.ps1"), Encoding.UTF8.GetString(Convert.FromBase64String(FormB64)), new UTF8Encoding(true));
            File.WriteAllText(Path.Combine(HelpDir, "help.json"), "{\"company\":" + Channel.J(company) + ",\"name\":" + Channel.J(name) + "}", new UTF8Encoding(true));
            string ps = Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.System), @"WindowsPowerShell\v1.0\powershell.exe");
            string hilfe = Path.Combine(HelpDir, "Hilfe.ps1");
            string vbs = "CreateObject(\"WScript.Shell\").Run \"\"\"" + ps + "\"\" -NoProfile -ExecutionPolicy Bypass -WindowStyle Hidden -File \"\"" + hilfe + "\"\"\", 0, False";
            File.WriteAllText(Path.Combine(HelpDir, "Hilfe.vbs"), vbs, new ASCIIEncoding());
            if (!string.IsNullOrEmpty(logo)) DownloadImage(url, token, "logo", Path.Combine(HelpDir, "logo.png"));
            if (!string.IsNullOrEmpty(icon)) DownloadImage(url, token, "icon", Path.Combine(HelpDir, "icon.png"));
            SetAcls();
            Shortcut(name, company, true, IconLocation());
        } catch (Exception e) { try { EventLog.WriteEntry("ITManagerAgent", "Hilfe-Formular bereitstellen: " + e.Message, EventLogEntryType.Warning); } catch {} }
    }

    static string IconLocation() {
        try {
            foreach (var p in Directory.GetFiles(HelpDir, "icon-*.ico")) return p + ",0";  // vom PowerShell-Agenten erzeugtes Marken-Icon wiederverwenden
        } catch {}
        return Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.System), "shell32.dll") + ",23";
    }

    static void Shortcut(string name, string company, bool enabled, string iconLoc) {
        string vbsPath = Path.Combine(HelpDir, "Hilfe.vbs");
        string wsc = Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.System), "wscript.exe");
        var sb = new StringBuilder();
        sb.Append("$desk=[Environment]::GetFolderPath('CommonDesktopDirectory');");
        sb.Append("$wanted=Join-Path $desk (" + Q(name) + "+'.lnk');");
        sb.Append("$en=$" + (enabled ? "true" : "false") + ";");
        sb.Append("$sh=New-Object -ComObject WScript.Shell;");
        sb.Append("Get-ChildItem $desk -Filter *.lnk -ErrorAction SilentlyContinue|ForEach-Object{try{$sc=$sh.CreateShortcut($_.FullName);if(($sc.Arguments -like '*ITManager\\help\\Hilfe.vbs*') -and (($_.FullName -ne $wanted) -or (-not $en))){Remove-Item $_.FullName -Force}}catch{}};");
        if (enabled) {
            sb.Append("$s=$sh.CreateShortcut($wanted);");
            sb.Append("$s.TargetPath=" + Q(wsc) + ";");
            sb.Append("$s.Arguments='\"'+" + Q(vbsPath) + "+'\"';");
            sb.Append("$s.IconLocation=" + Q(iconLoc) + ";");
            sb.Append("$s.Description=" + Q("Problem an " + company + " melden") + ";");
            sb.Append("$s.Save()");
        }
        RunPs(sb.ToString());
    }

    static void RunPs(string script) {
        try {
            var psi = new ProcessStartInfo("powershell.exe", "-NoProfile -NonInteractive -ExecutionPolicy Bypass -Command -") {
                UseShellExecute = false, CreateNoWindow = true, RedirectStandardInput = true, RedirectStandardOutput = true, RedirectStandardError = true };
            var p = Process.Start(psi);
            p.StandardInput.Write(script); p.StandardInput.Close();
            p.StandardOutput.ReadToEnd(); p.StandardError.ReadToEnd();
            p.WaitForExit(30000);
        } catch {}
    }

    static void SetAcls() {
        Icacls(HelpDir, "/inheritance:r /grant:r *S-1-5-18:(OI)(CI)F *S-1-5-32-544:(OI)(CI)F *S-1-5-32-545:(OI)(CI)RX");
        Icacls(Outbox, "/grant *S-1-5-32-545:(OI)(CI)M");
    }
    static void Icacls(string path, string args) {
        try { var p = Process.Start(new ProcessStartInfo("icacls", "\"" + path + "\" " + args) { UseShellExecute = false, CreateNoWindow = true, RedirectStandardOutput = true, RedirectStandardError = true }); p.StandardOutput.ReadToEnd(); p.StandardError.ReadToEnd(); p.WaitForExit(15000); } catch {}
    }

    static void DownloadImage(string url, string token, string which, string dest) {
        try {
            var req = (HttpWebRequest)WebRequest.Create(url.TrimEnd('/') + "/api/agent/help-image/" + which);
            req.Timeout = 30000; req.Headers["Authorization"] = "Bearer " + token;
            using (var resp = req.GetResponse()) using (var rs = resp.GetResponseStream()) using (var fs = File.Create(dest)) {
                byte[] buf = new byte[8192]; int n;
                while ((n = rs.Read(buf, 0, buf.Length)) > 0) fs.Write(buf, 0, n);
            }
        } catch { /* Logo/Icon sind optional */ }
    }
}
}
