"""Passive, non-intrusive security check for websites run by us or our customers.

Everything here is read-only and safe: we fetch the page, inspect the TLS certificate, the response
headers and cookies, fingerprint the server software / CMS / framework and its version against a list
of known advisories (e.g. the PHP CGI argument-injection flaw CVE-2024-4577), probe an error page for a
leaked debug stack trace, and make a bounded set of plain GET requests for files that must never be
public (.env, .git, backups, phpinfo). We never send exploit payloads, never fuzz, never brute-force and
never try to change anything on the target – this is a hygiene / early-warning check, not a penetration
test. Scan only sites you are authorised to test (yours and your customers').
"""
import asyncio
import logging
import re
import secrets
import socket
import ssl
from datetime import datetime, timezone
from urllib.parse import urljoin, urlparse

import httpx

from ..db import session
from ..models import WebScanTarget
from ..ws import hub

log = logging.getLogger("itm.webscan")

UA = "IT-Manager Sicherheits-Scan (schonend, nur lesend)"
TIMEOUT = 10
STATUS_LABEL = {"ok": "Keine Auffälligkeiten", "findings": "Auffälligkeiten", "error": "Nicht erreichbar",
                "pending": "ausstehend"}
SEV_LABEL = {"critical": "Kritisch", "high": "Hoch", "medium": "Mittel", "low": "Niedrig", "info": "Info"}
SEV_WEIGHT = {"critical": 40, "high": 25, "medium": 12, "low": 5, "info": 0}
SEV_RANK = {"critical": 4, "high": 3, "medium": 2, "low": 1, "info": 0}

# security response headers we expect on a modern site; value = (severity if missing, short name)
WANTED_HEADERS = [
    ("strict-transport-security", "medium", "HSTS (Strict-Transport-Security)"),
    ("content-security-policy", "medium", "Content-Security-Policy (CSP)"),
    ("x-content-type-options", "low", "X-Content-Type-Options: nosniff"),
    ("x-frame-options", "low", "X-Frame-Options / CSP frame-ancestors"),
    ("referrer-policy", "low", "Referrer-Policy"),
    ("permissions-policy", "info", "Permissions-Policy"),
]

# files that should never be reachable. (path, title, severity, signature-regex the body must match to count)
SENSITIVE_PATHS = [
    ("/.env", "Umgebungsdatei .env öffentlich erreichbar", "critical",
     r"(?im)^\s*(APP_KEY|APP_SECRET|APP_ENV|DB_PASSWORD|DB_USERNAME|DB_HOST|SECRET|API_KEY|MAIL_PASSWORD|AWS_SECRET)\s*="),
    ("/.env.local", "Umgebungsdatei .env.local öffentlich erreichbar", "critical", r"(?im)^\s*(APP_|DB_|SECRET|KEY|PASSWORD)"),
    ("/.env.bak", "Backup der Umgebungsdatei erreichbar", "critical", r"(?im)(PASSWORD|SECRET|KEY)\s*="),
    ("/.git/config", "Git-Verzeichnis (.git) öffentlich erreichbar", "critical", r"\[core\]|\[remote "),
    ("/.git/HEAD", "Git-Verzeichnis (.git) öffentlich erreichbar", "critical", r"ref:\s*refs/"),
    ("/.svn/entries", "Subversion-Verzeichnis (.svn) öffentlich erreichbar", "high", r"^\d+\s*$|svn://|dir"),
    ("/.hg/requires", "Mercurial-Verzeichnis (.hg) öffentlich erreichbar", "high", r"revlog|dotencode|store"),
    ("/.DS_Store", "macOS-Metadatei .DS_Store erreichbar (gibt Dateinamen preis)", "low", r"Bud1|\x00\x00\x00"),
    ("/server-status", "Apache server-status öffentlich erreichbar", "medium", r"Apache Server Status|Server uptime"),
    ("/phpinfo.php", "phpinfo() öffentlich erreichbar", "high", r"phpinfo\(\)|<title>PHP ?[0-9].*phpinfo|PHP Version"),
    ("/info.php", "phpinfo() öffentlich erreichbar", "high", r"phpinfo\(\)|PHP Version"),
    ("/.htaccess", ".htaccess öffentlich lesbar", "medium", r"Rewrite|<IfModule|Options |AuthType"),
    ("/web.config", "web.config öffentlich lesbar", "medium", r"<configuration|<system\.web"),
    ("/composer.json", "composer.json öffentlich (verrät Pakete/Versionen)", "low", r'"require"|"name"\s*:'),
    ("/composer.lock", "composer.lock öffentlich (verrät exakte Paketversionen)", "low", r'"packages"|"version"'),
    ("/package.json", "package.json öffentlich (verrät Pakete/Versionen)", "low", r'"dependencies"|"version"\s*:'),
    ("/wp-config.php.bak", "Backup der WordPress-Konfiguration erreichbar", "critical", r"DB_PASSWORD|DB_NAME"),
    ("/wp-config.php~", "Backup der WordPress-Konfiguration erreichbar", "critical", r"DB_PASSWORD|DB_NAME"),
    ("/config.php.bak", "Backup einer PHP-Konfiguration erreichbar", "critical", r"password|passwd|db_|define\("),
    ("/backup.sql", "SQL-Datenbankabzug öffentlich erreichbar", "critical", r"INSERT INTO|CREATE TABLE|DROP TABLE"),
    ("/dump.sql", "SQL-Datenbankabzug öffentlich erreichbar", "critical", r"INSERT INTO|CREATE TABLE|DROP TABLE"),
    ("/database.sql", "SQL-Datenbankabzug öffentlich erreichbar", "critical", r"INSERT INTO|CREATE TABLE"),
    ("/backup.zip", "Backup-Archiv öffentlich erreichbar", "high", r"PK\x03\x04"),
]

# Known software advisories matched purely by banner/fingerprint version (no exploitation).
ADVISORIES = [
    {"sw": "php", "below": [(8, 1, 29), (8, 2, 20), (8, 3, 8)], "sev": "high", "cve": "CVE-2024-4577",
     "text": "PHP-Version ist für die CGI-Argument-Injection CVE-2024-4577 (und weitere Fixes) anfällig.",
     "rec": "PHP auf mindestens 8.1.29 / 8.2.20 / 8.3.8 aktualisieren. Kritisch v. a. bei PHP-CGI unter Windows."},
    {"sw": "php", "below": [(8, 1, 0)], "sev": "high", "cve": None,
     "text": "PHP-Zweig wird nicht mehr mit Sicherheitsupdates versorgt (End of Life).",
     "rec": "Auf eine unterstützte PHP-Version (8.3 oder neuer) umstellen."},
    {"sw": "openssl", "below": [(3, 0, 0)], "sev": "medium", "cve": None,
     "text": "Alte OpenSSL-Version im Server-Banner – häufig ungepatcht.",
     "rec": "OpenSSL und das Webserver-Paket über die Distribution aktualisieren."},
    {"sw": "apache", "below": [(2, 4, 58)], "sev": "medium", "cve": None,
     "text": "Apache httpd ist nicht auf aktuellem Stand (mehrere behobene Lücken).",
     "rec": "Apache auf die aktuelle 2.4.x-Version aktualisieren."},
    {"sw": "nginx", "below": [(1, 24, 0)], "sev": "medium", "cve": None,
     "text": "nginx ist nicht auf aktuellem Stand.",
     "rec": "nginx auf eine aktuelle stabile Version aktualisieren."},
]
SW_ALIASES = {"php": "php", "openssl": "openssl", "apache": "apache", "nginx": "nginx"}

# CMS detection: canonical -> list of (regex to find in headers+body, where). Version via generator meta.
CMS_FLOOR = {  # below this version = outdated (medium); exact version always reported as info
    "wordpress": (6, 0, 0), "joomla": (4, 0, 0), "drupal": (10, 0, 0), "typo3": (11, 0, 0),
}
CMS_LABEL = {"wordpress": "WordPress", "joomla": "Joomla", "drupal": "Drupal", "typo3": "TYPO3"}

# signatures in an error/debug page that mean internal detail is leaking
DEBUG_SIGNS = [
    (r"(?i)Whoops\\?, looks like something went wrong", "Laravel/Symfony-Debugmodus"),
    (r"(?i)Stack trace:|Call Stack", "Stacktrace"),
    (r"(?i)Fatal error:.*in .*\.php on line \d+", "PHP-Fehler mit Dateipfad"),
    (r"(?i)Warning:.*in .*\.php on line \d+", "PHP-Warnung mit Dateipfad"),
    (r"(?i)Notice:.*in .*\.php on line \d+", "PHP-Notice mit Dateipfad"),
    (r"Traceback \(most recent call last\)", "Python-Traceback"),
    (r"(?i)Django.*DEBUG = True|You're seeing this error because you have <code>DEBUG", "Django-Debugmodus"),
    (r"(?i)Server Error in '.*' Application", "ASP.NET-Fehlerseite mit Pfad"),
    (r"(?i)Exception Details:|\.cs:line \d+", "ASP.NET-Stacktrace"),
    (r"(?i)Microsoft OLE DB|ODBC Driver|SQLSTATE\[", "Datenbank-Fehlermeldung"),
]


def dict_of(t: WebScanTarget, customer_name: str | None = None) -> dict:
    return {"id": t.id, "name": t.name, "url": t.url, "customer_id": t.customer_id, "customer_name": customer_name,
            "interval_hours": t.interval_hours, "alert": t.alert, "enabled": t.enabled, "created": t.created,
            "last_scanned": t.last_scanned, "last_status": t.last_status, "status_label": STATUS_LABEL.get(t.last_status or ""),
            "last_grade": t.last_grade, "last_score": t.last_score, "last_summary": t.last_summary or {},
            "last_error": t.last_error}


def _finding(sev, title, detail="", rec="", cve=None, confidence="sicher") -> dict:
    return {"severity": sev, "title": title, "detail": detail, "recommendation": rec, "cve": cve, "confidence": confidence}


def _parse_version(text):
    m = re.search(r"(\d+)\.(\d+)(?:\.(\d+))?", text or "")
    return tuple(int(x) for x in m.groups(default="0")) if m else None


def _below(ver, thresholds):
    for t in thresholds:
        if ver[:2] == tuple(t[:2]):
            return ver < tuple(t)
    return ver < min(thresholds)


def _grade(score):
    return "A" if score >= 90 else "B" if score >= 75 else "C" if score >= 55 else "D" if score >= 35 else "F"


# ---------------------------------------------------------------- TLS
async def _tls_info(host, port):
    def _get():
        ctx = ssl.create_default_context()
        with socket.create_connection((host, port), timeout=TIMEOUT) as sock:
            with ctx.wrap_socket(sock, server_hostname=host) as ss:
                return ss.getpeercert(), ss.version()
    try:
        cert, proto = await asyncio.to_thread(_get)
    except ssl.SSLCertVerificationError as e:
        return {"valid": False, "error": str(getattr(e, "verify_message", None) or e)}
    except Exception as e:  # noqa: BLE001
        return {"valid": False, "error": f"{e.__class__.__name__}: {e}"}
    not_after, days = cert.get("notAfter"), None
    issuer = dict(x[0] for x in cert.get("issuer", ()))
    if not_after:
        try:
            exp = datetime.strptime(not_after, "%b %d %H:%M:%S %Y %Z").replace(tzinfo=timezone.utc)
            days = (exp - datetime.now(timezone.utc)).days
        except ValueError:
            pass
    return {"valid": True, "protocol": proto, "days_left": days, "issuer": issuer.get("organizationName", "")}


# ---------------------------------------------------------------- headers / cookies
def _header_findings(resp, is_https):
    out, h = [], {k.lower(): v for k, v in resp.headers.items()}
    for name, sev, label in WANTED_HEADERS:
        if name == "strict-transport-security" and not is_https:
            continue
        present = name in h
        if name == "x-frame-options" and not present:
            present = "frame-ancestors" in (h.get("content-security-policy") or "").lower()
        if not present:
            out.append(_finding(sev, f"Sicherheits-Header fehlt: {label}",
                                 "Der Server sendet diesen Schutz-Header nicht.",
                                 f"„{label}“ in der Webserver-/App-Konfiguration setzen."))
    # header quality (present but weak)
    hsts = h.get("strict-transport-security", "")
    if hsts:
        m = re.search(r"max-age\s*=\s*(\d+)", hsts, re.I)
        if m and int(m.group(1)) < 15552000:
            out.append(_finding("low", "HSTS-Gültigkeit zu kurz", f"max-age={m.group(1)} (empfohlen ≥ 15552000 = 180 Tage)",
                                "max-age erhöhen und includeSubDomains/preload erwägen."))
    csp = h.get("content-security-policy", "")
    if csp and re.search(r"unsafe-inline|unsafe-eval", csp, re.I):
        out.append(_finding("low", "CSP durch unsafe-inline/unsafe-eval geschwächt",
                             "Die Content-Security-Policy erlaubt Inline-/eval-Skripte – schützt kaum vor XSS.",
                             "unsafe-inline/unsafe-eval entfernen, auf Nonces/Hashes umstellen."))
    aco = h.get("access-control-allow-origin", "")
    if aco.strip() == "*":
        creds = (h.get("access-control-allow-credentials", "").lower() == "true")
        out.append(_finding("medium" if creds else "low", "CORS für alle Ursprünge geöffnet",
                            f"Access-Control-Allow-Origin: *{' mit Credentials' if creds else ''}.",
                            "CORS auf konkrete, vertrauenswürdige Ursprünge beschränken."))
    # information disclosure
    for hdr, label in (("server", "Server"), ("x-powered-by", "X-Powered-By"), ("x-aspnet-version", "X-AspNet-Version")):
        val = h.get(hdr)
        if val and re.search(r"\d", val):
            out.append(_finding("low", f"Server verrät Softwareversion ({label})", f"{label}: {val}",
                                f"Versionsangabe im Header „{label}“ unterdrücken (Server-Tokens abschalten)."))
    # cookies
    for sc in resp.headers.get_list("set-cookie"):
        low, cname = sc.lower(), sc.split("=", 1)[0].strip()
        if is_https and "secure" not in low:
            out.append(_finding("medium", f"Cookie ohne Secure-Flag ({cname})",
                                "Cookie kann unverschlüsselt übertragen werden.", "Flag „Secure“ setzen."))
        if "httponly" not in low:
            out.append(_finding("low", f"Cookie ohne HttpOnly-Flag ({cname})",
                                "Cookie ist aus JavaScript lesbar (XSS-Risiko).", "Flag „HttpOnly“ setzen."))
        if "samesite" not in low:
            out.append(_finding("low", f"Cookie ohne SameSite-Attribut ({cname})",
                                "Begünstigt CSRF.", "„SameSite=Lax“ oder „Strict“ setzen."))
    return out


# ---------------------------------------------------------------- fingerprint (banner + HTML)
def _collect_fingerprint(resp):
    """Return dict with detected software versions and CMS from headers + HTML (no extra requests)."""
    h = {k.lower(): v for k, v in resp.headers.items()}
    banner = " ".join(filter(None, [h.get("server", ""), h.get("x-powered-by", ""), h.get("x-generator", "")]))
    body = resp.text[:300000]
    fp = {"banner": banner, "sw": {}, "cms": None, "cms_version": None}
    low = banner.lower()
    for key, canon in SW_ALIASES.items():
        m = re.search(rf"{key}[/ ]?(\d+\.\d+(?:\.\d+)?)", low)
        if m:
            fp["sw"][canon] = m.group(1)
    # generator meta tag: "WordPress 6.2.1", "Joomla! 4.3", "Drupal 10 (...)", "TYPO3 CMS"
    gen = re.search(r'<meta[^>]+name=["\']generator["\'][^>]+content=["\']([^"\']+)', body, re.I)
    gen_txt = gen.group(1) if gen else ""
    hay = f"{banner} {gen_txt} {body[:50000]}"
    cms_sig = {
        "wordpress": r"(?i)WordPress|/wp-content/|/wp-includes/",
        "joomla": r"(?i)Joomla|/media/jui/|option=com_",
        "drupal": r"(?i)Drupal|/sites/default/files|Drupal\.settings",
        "typo3": r"(?i)TYPO3|/typo3conf/|/typo3temp/",
    }
    for cms, sig in cms_sig.items():
        if re.search(sig, hay):
            fp["cms"] = cms
            vm = re.search(rf"(?i){cms}[!]?\s*(?:cms\s*)?v?(\d+\.\d+(?:\.\d+)?)", gen_txt or hay)
            if vm:
                fp["cms_version"] = vm.group(1)
            break
    return fp


def _fingerprint_findings(fp):
    out = []
    for canon, verstr in fp["sw"].items():
        ver = _parse_version(verstr)
        if not ver:
            continue
        for adv in ADVISORIES:
            if adv["sw"] == canon and _below(ver, adv["below"]):
                out.append(_finding(adv["sev"], f"{canon.upper()} {verstr}: {adv['cve'] or 'veraltet'}",
                                    adv["text"] + f" (erkannt: {canon.upper()} {verstr})", adv["rec"], adv.get("cve")))
    if fp["cms"]:
        label, ver = CMS_LABEL[fp["cms"]], _parse_version(fp["cms_version"] or "")
        shown = fp["cms_version"] or "Version unbekannt"
        if ver and _below(ver, [CMS_FLOOR[fp["cms"]]]):
            out.append(_finding("medium", f"{label} veraltet ({shown})",
                                f"Erkanntes CMS {label} {shown} liegt unter einer aktuell unterstützten Version – "
                                "ältere Stände haben häufig bekannte Lücken (auch in Plugins/Erweiterungen).",
                                f"{label} samt Erweiterungen auf den aktuellen Stand bringen.", confidence="wahrscheinlich"))
        else:
            out.append(_finding("info", f"{label} erkannt ({shown})",
                                f"Content-Management-System {label} {shown} erkannt.",
                                f"{label} und Erweiterungen aktuell halten; Version möglichst nicht öffentlich zeigen.",
                                confidence="wahrscheinlich"))
    return out


# ---------------------------------------------------------------- probes (safe GETs)
async def _probe_paths(client, base):
    sem, out = asyncio.Semaphore(6), []

    async def one(path, title, sev, sig):
        async with sem:
            try:
                r = await client.get(urljoin(base, path))
            except Exception:  # noqa: BLE001
                return
        if r.status_code != 200:
            return
        body = r.text[:6000]
        try:
            if not sig or re.search(sig, body):
                out.append(_finding(sev, title, f"{path} liefert Status 200 mit verräterischem Inhalt.",
                                    "Datei entfernen bzw. Zugriff per Webserver sperren.", confidence="sicher"))
        except re.error:
            pass

    await asyncio.gather(*(one(*p) for p in SENSITIVE_PATHS))
    # security.txt presence (good practice) – a GET, judged separately
    try:
        r = await client.get(urljoin(base, "/.well-known/security.txt"))
        if r.status_code != 200:
            out.append(_finding("info", "Keine security.txt hinterlegt",
                                "Unter /.well-known/security.txt kann eine Kontaktadresse für Sicherheitsmeldungen stehen.",
                                "Optional: security.txt mit Kontakt/Policy bereitstellen."))
    except Exception:  # noqa: BLE001
        pass
    return out


async def _error_page_finding(client, base):
    """Request a random non-existent path and look for a leaked debug/stack-trace page."""
    try:
        r = await client.get(urljoin(base, f"/itm-scan-{secrets.token_hex(6)}-404"))
    except Exception:  # noqa: BLE001
        return []
    body = r.text[:40000]
    for rx, what in DEBUG_SIGNS:
        m = re.search(rx, body)
        if m:
            snippet = re.sub(r"\s+", " ", m.group(0))[:160]
            return [_finding("high", f"Debug-/Fehlerseite verrät interne Details ({what})",
                            f"Eine nicht existierende Seite lieferte interne Fehlerausgaben: „{snippet}“. "
                            "Solche Seiten geben Dateipfade, Framework und Code preis.",
                            "Debug-Modus in Produktion abschalten und eine generische Fehlerseite ausliefern.")]
    return []


# ---------------------------------------------------------------- orchestration
async def scan_url(url: str) -> dict:
    if not re.match(r"^https?://", url, re.I):
        url = "https://" + url
    parsed = urlparse(url)
    scheme, host = parsed.scheme.lower(), parsed.hostname or ""
    if not host:
        return {"status": "error", "error": "Ungültige URL", "findings": [], "summary": {}, "score": None, "grade": None, "url": url}
    is_https = scheme == "https"
    port = parsed.port or (443 if is_https else 80)
    base = f"{scheme}://{host}:{port}" if parsed.port else f"{scheme}://{host}"
    findings = []

    async with httpx.AsyncClient(verify=False, follow_redirects=True, timeout=TIMEOUT,
                                 headers={"User-Agent": UA}, max_redirects=5) as client:
        try:
            resp = await client.get(url)
        except Exception as e:  # noqa: BLE001
            return {"status": "error", "error": f"{e.__class__.__name__}: {e}"[:300], "findings": [],
                    "summary": {}, "score": None, "grade": None, "url": url}

        if is_https:
            tls = await _tls_info(host, port)
            if not tls["valid"]:
                findings.append(_finding("high", "TLS-Zertifikat ungültig", tls.get("error", "")[:300],
                                        "Gültiges Zertifikat (z. B. Let’s Encrypt) einrichten."))
            else:
                d = tls.get("days_left")
                if d is not None and d < 0:
                    findings.append(_finding("critical", "TLS-Zertifikat abgelaufen", f"vor {abs(d)} Tagen abgelaufen",
                                            "Zertifikat sofort erneuern."))
                elif d is not None and d < 14:
                    findings.append(_finding("high", "TLS-Zertifikat läuft bald ab", f"noch {d} Tage gültig", "Zertifikat erneuern."))
                elif d is not None and d < 30:
                    findings.append(_finding("low", "TLS-Zertifikat läuft in Kürze ab", f"noch {d} Tage gültig", "Erneuerung einplanen."))
                proto = tls.get("protocol") or ""
                if "1.0" in proto or "1.1" in proto:
                    findings.append(_finding("medium", f"Veraltetes TLS-Protokoll ({proto})",
                                            "TLS 1.0/1.1 gelten als unsicher.", "Nur TLS 1.2+ erlauben."))
        else:
            findings.append(_finding("medium", "Keine HTTPS-Verschlüsselung",
                                    "Die Seite wurde über unverschlüsseltes HTTP aufgerufen.",
                                    "TLS einrichten und HTTP dauerhaft auf HTTPS umleiten."))

        if is_https:
            try:
                plain = await client.get(f"http://{host}{parsed.path or '/'}", follow_redirects=False)
                if plain.status_code not in (301, 302, 307, 308) or not plain.headers.get("location", "").lower().startswith("https"):
                    findings.append(_finding("medium", "HTTP wird nicht auf HTTPS umgeleitet",
                                            f"http:// antwortet mit Status {plain.status_code}.",
                                            "Dauerhafte Weiterleitung von HTTP auf HTTPS einrichten."))
            except Exception:  # noqa: BLE001
                pass

        findings += _header_findings(resp, is_https)
        findings += _fingerprint_findings(_collect_fingerprint(resp))

        body = resp.text[:300000]
        if re.search(r"<title>\s*Index of /|<h1>\s*Index of /", body):
            findings.append(_finding("medium", "Verzeichnisauflistung aktiv",
                                    "Der Server listet Verzeichnisinhalte auf (Dateien werden offengelegt).",
                                    "Directory-Listing/Autoindex abschalten."))
        if is_https and re.search(r"""(?:src|href)\s*=\s*["']http://""", body):
            findings.append(_finding("low", "Gemischte Inhalte (Mixed Content)",
                                    "HTTPS-Seite lädt Ressourcen über http://.", "Alle Ressourcen über https:// einbinden."))

        probe_results = await asyncio.gather(_probe_paths(client, base), _error_page_finding(client, base))
        for r in probe_results:
            findings += r

    summary = {s: sum(1 for f in findings if f["severity"] == s) for s in SEV_WEIGHT}
    score = max(0, 100 - sum(SEV_WEIGHT[f["severity"]] for f in findings))
    real = [f for f in findings if f["severity"] != "info"]
    findings.sort(key=lambda f: -SEV_RANK[f["severity"]])
    return {"status": "findings" if real else "ok", "error": None, "findings": findings,
            "summary": summary, "score": score, "grade": _grade(score), "url": str(resp.url)}


async def scan_target(target_id: int) -> dict | None:
    with session() as db:
        t = db.get(WebScanTarget, target_id)
        if not t:
            return None
        url = t.url
    res = await scan_url(url)
    now = datetime.now(timezone.utc)
    with session() as db:
        t = db.get(WebScanTarget, target_id)
        if not t:
            return None
        t.last_scanned, t.last_status, t.last_error = now, res["status"], res["error"]
        t.last_grade, t.last_score, t.last_summary, t.last_findings = res["grade"], res["score"], res["summary"], res["findings"]
        db.commit()
        name, do_alert = t.name, (t.enabled and t.alert)
        result = dict_of(t)
        result["findings"] = res["findings"]
    hub.publish("webscan", {"id": target_id, "status": res["status"], "grade": res["grade"]})
    if do_alert and res["status"] != "error":
        bad = [f for f in res["findings"] if f["severity"] in ("critical", "high")]
        from .alerts import evaluate_web_scan
        detail = "; ".join(f["title"] for f in bad[:3]) if bad else ""
        await evaluate_web_scan(target_id, name, bool(bad), detail)
    return result


async def scan_due() -> None:
    now = datetime.now(timezone.utc)
    with session() as db:
        ids = []
        for t in db.query(WebScanTarget).filter(WebScanTarget.enabled.is_(True), WebScanTarget.interval_hours > 0).all():
            if not t.last_scanned:
                ids.append(t.id)
            else:
                last = t.last_scanned
                if last.tzinfo is None:
                    last = last.replace(tzinfo=timezone.utc)
                if (now - last).total_seconds() >= t.interval_hours * 3600:
                    ids.append(t.id)
    for tid in ids:
        try:
            await scan_target(tid)
        except Exception:  # noqa: BLE001
            log.exception("Web-Scan %s", tid)
