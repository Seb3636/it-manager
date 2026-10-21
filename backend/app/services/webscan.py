"""Passive, non-intrusive security check for websites run by us or our customers.

Everything here is read-only and safe: we fetch the page, inspect the TLS certificate, the response
headers and cookies, fingerprint the server software/version against a small list of known advisories
(e.g. the PHP CGI argument-injection flaw CVE-2024-4577), and make a few plain GET requests for files
that must never be public (.env, .git, backups, phpinfo). We never send exploit payloads, never fuzz,
never brute-force and never try to change anything on the target – this is a hygiene/early-warning
check, not a penetration test. Scan only sites you are authorised to test (yours and your customers').
"""
import asyncio
import logging
import re
import socket
import ssl
from datetime import datetime, timezone
from urllib.parse import urljoin, urlparse

import httpx

from ..db import session
from ..models import Host, WebScanTarget  # noqa: F401  (Host kept for parity / future per-host scans)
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
     r"(?im)^\s*(APP_KEY|APP_SECRET|DB_PASSWORD|DB_USERNAME|SECRET|API_KEY|MAIL_PASSWORD|AWS_SECRET)\s*="),
    ("/.git/config", "Git-Verzeichnis (.git) öffentlich erreichbar", "critical", r"\[core\]|\[remote "),
    ("/.git/HEAD", "Git-Verzeichnis (.git) öffentlich erreichbar", "critical", r"ref:\s*refs/"),
    ("/server-status", "Apache server-status öffentlich erreichbar", "medium", r"Apache Server Status|Server uptime"),
    ("/phpinfo.php", "phpinfo() öffentlich erreichbar", "high", r"phpinfo\(\)|<title>PHP ?[0-9].*phpinfo"),
    ("/info.php", "phpinfo() öffentlich erreichbar", "high", r"phpinfo\(\)|<title>PHP ?[0-9].*phpinfo"),
    ("/wp-config.php.bak", "Backup der WordPress-Konfiguration erreichbar", "critical", r"DB_PASSWORD|DB_NAME"),
    ("/config.php.bak", "Backup einer PHP-Konfiguration erreichbar", "critical", r"password|passwd|db_|define\("),
    ("/.env.bak", "Backup der Umgebungsdatei erreichbar", "critical", r"(?im)(PASSWORD|SECRET|KEY)\s*="),
    ("/.DS_Store", "macOS-Metadatei .DS_Store erreichbar (gibt Dateinamen preis)", "low", r"\x00\x00\x00|Bud1"),
    ("/.well-known/security.txt", None, None, None),  # presence is GOOD – handled separately below
]

# Known software advisories matched purely by banner version (no exploitation). "safe" = first fixed/supported line.
# Keep this list short and current; tune as new issues appear.
ADVISORIES = [
    {"sw": "php", "below": [(8, 1, 29), (8, 2, 20), (8, 3, 8)], "sev": "high",
     "cve": "CVE-2024-4577",
     "text": "PHP-Version ist für die CGI-Argument-Injection CVE-2024-4577 (und weitere Fixes) anfällig.",
     "rec": "PHP auf mindestens 8.1.29 / 8.2.20 / 8.3.8 aktualisieren. Betrifft v. a. PHP-CGI unter Windows."},
    {"sw": "php", "below": [(8, 1, 0)], "sev": "high", "cve": None,
     "text": "PHP-Zweig wird nicht mehr mit Sicherheitsupdates versorgt (End of Life).",
     "rec": "Auf eine unterstützte PHP-Version (8.2 oder neuer) umstellen."},
    {"sw": "openssl", "below": [(3, 0, 0)], "sev": "medium", "cve": None,
     "text": "Alte OpenSSL-Version im Server-Banner – häufig ungepatcht.",
     "rec": "OpenSSL und das Webserver-Paket über die Distribution aktualisieren."},
    {"sw": "apache", "below": [(2, 4, 58)], "sev": "medium", "cve": None,
     "text": "Apache httpd ist nicht auf aktuellem Stand.",
     "rec": "Apache auf die aktuelle 2.4.x-Version aktualisieren."},
    {"sw": "nginx", "below": [(1, 24, 0)], "sev": "medium", "cve": None,
     "text": "nginx ist nicht auf aktuellem Stand.",
     "rec": "nginx auf eine aktuelle stabile Version aktualisieren."},
]
# how a banner names the software -> canonical key
SW_ALIASES = {"php": "php", "openssl": "openssl", "apache": "apache", "nginx": "nginx"}


def dict_of(t: WebScanTarget, customer_name: str | None = None) -> dict:
    return {"id": t.id, "name": t.name, "url": t.url, "customer_id": t.customer_id, "customer_name": customer_name,
            "interval_hours": t.interval_hours, "alert": t.alert, "enabled": t.enabled, "created": t.created,
            "last_scanned": t.last_scanned, "last_status": t.last_status, "status_label": STATUS_LABEL.get(t.last_status or ""),
            "last_grade": t.last_grade, "last_score": t.last_score, "last_summary": t.last_summary or {},
            "last_error": t.last_error}


def _finding(sev: str, title: str, detail: str = "", rec: str = "", cve: str | None = None) -> dict:
    return {"severity": sev, "title": title, "detail": detail, "recommendation": rec, "cve": cve}


def _parse_version(text: str) -> tuple[int, ...] | None:
    m = re.search(r"(\d+)\.(\d+)(?:\.(\d+))?", text or "")
    if not m:
        return None
    return tuple(int(x) for x in m.groups(default="0"))


def _below(ver: tuple[int, ...], thresholds: list[tuple]) -> bool:
    """True if ver is below the fixed line of its own major.minor branch (or below the lowest threshold)."""
    for t in thresholds:
        if ver[:2] == tuple(t[:2]):
            return ver < tuple(t)
    return ver < min(thresholds)


def _grade(score: int) -> str:
    return "A" if score >= 90 else "B" if score >= 75 else "C" if score >= 55 else "D" if score >= 35 else "F"


# ---------------------------------------------------------------- individual checks
async def _tls_info(host: str, port: int) -> dict:
    """Fetch the leaf certificate and judge validity. Runs in a thread (blocking ssl)."""
    def _get():
        ctx = ssl.create_default_context()
        with socket.create_connection((host, port), timeout=TIMEOUT) as sock:
            with ctx.wrap_socket(sock, server_hostname=host) as ss:
                return ss.getpeercert(), ss.version()
    try:
        cert, proto = await asyncio.to_thread(_get)
    except ssl.SSLCertVerificationError as e:
        return {"valid": False, "error": str(e.verify_message or e)}
    except Exception as e:  # noqa: BLE001
        return {"valid": False, "error": f"{e.__class__.__name__}: {e}"}
    not_after = cert.get("notAfter")
    days = None
    if not_after:
        try:
            exp = datetime.strptime(not_after, "%b %d %H:%M:%S %Y %Z").replace(tzinfo=timezone.utc)
            days = (exp - datetime.now(timezone.utc)).days
        except ValueError:
            pass
    return {"valid": True, "protocol": proto, "days_left": days}


def _header_findings(resp: httpx.Response, is_https: bool) -> list[dict]:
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
    # information disclosure
    for hdr, label in (("server", "Server"), ("x-powered-by", "X-Powered-By")):
        val = h.get(hdr)
        if val and re.search(r"\d", val):
            out.append(_finding("low", f"Server verrät Softwareversion ({label})",
                                 f"{label}: {val}", f"Versionsangabe im Header „{label}“ unterdrücken (Banner/Tokens abschalten)."))
    # cookies
    for sc in resp.headers.get_list("set-cookie"):
        low = sc.lower()
        cname = sc.split("=", 1)[0].strip()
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


def _banner_findings(resp: httpx.Response) -> list[dict]:
    out = []
    banner = " ".join(filter(None, [resp.headers.get("server", ""), resp.headers.get("x-powered-by", "")]))
    low = banner.lower()
    for key, canon in SW_ALIASES.items():
        if key not in low:
            continue
        m = re.search(rf"{key}[/ ]?(\d+\.\d+(?:\.\d+)?)", low)
        if not m:
            continue
        ver = _parse_version(m.group(1))
        if not ver:
            continue
        for adv in ADVISORIES:
            if adv["sw"] != canon:
                continue
            if _below(ver, adv["below"]):
                title = f"{key.upper()} {m.group(1)}: {adv['cve'] or 'veraltet'}"
                out.append(_finding(adv["sev"], title, adv["text"], adv["rec"], adv.get("cve")))
    return out


async def _probe_paths(client: httpx.AsyncClient, base: str) -> list[dict]:
    sem = asyncio.Semaphore(5)
    out, has_securitytxt = [], False

    async def one(path, title, sev, sig):
        nonlocal has_securitytxt
        async with sem:
            try:
                r = await client.get(urljoin(base, path))
            except Exception:  # noqa: BLE001
                return
        if path == "/.well-known/security.txt":
            has_securitytxt = r.status_code == 200
            return
        if r.status_code != 200:
            return
        body = r.text[:4000] if "text" in r.headers.get("content-type", "") or path.endswith((".env", "HEAD", "config")) else r.text[:4000]
        try:
            hit = bool(re.search(sig, body)) if sig else True
        except re.error:
            hit = True
        if hit:
            out.append(_finding(sev, title, f"{path} liefert Status 200 mit verräterischem Inhalt.",
                                 "Datei entfernen bzw. Zugriff per Webserver sperren."))

    await asyncio.gather(*(one(*p) for p in SENSITIVE_PATHS))
    if not has_securitytxt:
        out.append(_finding("info", "Keine security.txt hinterlegt",
                             "Unter /.well-known/security.txt kann eine Kontaktadresse für Sicherheitsmeldungen stehen.",
                             "Optional: security.txt mit Kontakt/Policy bereitstellen."))
    return out


# ---------------------------------------------------------------- orchestration
async def scan_url(url: str) -> dict:
    """Run the full passive scan against one URL. Returns a result dict (findings/score/grade). Does not persist."""
    if not re.match(r"^https?://", url, re.I):
        url = "https://" + url
    parsed = urlparse(url)
    scheme, host = parsed.scheme.lower(), parsed.hostname or ""
    if not host:
        return {"status": "error", "error": "Ungültige URL", "findings": [], "summary": {}, "score": None, "grade": None, "url": url}
    is_https = scheme == "https"
    port = parsed.port or (443 if is_https else 80)
    findings: list[dict] = []

    async with httpx.AsyncClient(verify=False, follow_redirects=True, timeout=TIMEOUT,
                                 headers={"User-Agent": UA}, max_redirects=5) as client:
        try:
            resp = await client.get(url)
        except Exception as e:  # noqa: BLE001
            return {"status": "error", "error": f"{e.__class__.__name__}: {e}"[:300], "findings": [],
                    "summary": {}, "score": None, "grade": None, "url": url}

        # TLS / certificate
        if is_https:
            tls = await _tls_info(host, port)
            if not tls["valid"]:
                findings.append(_finding("high", "TLS-Zertifikat ungültig",
                                         tls.get("error", "")[:300], "Gültiges Zertifikat (z. B. Let’s Encrypt) einrichten."))
            else:
                d = tls.get("days_left")
                if d is not None and d < 0:
                    findings.append(_finding("critical", "TLS-Zertifikat abgelaufen",
                                             f"vor {abs(d)} Tagen abgelaufen", "Zertifikat sofort erneuern."))
                elif d is not None and d < 14:
                    findings.append(_finding("high", "TLS-Zertifikat läuft bald ab",
                                             f"noch {d} Tage gültig", "Zertifikat erneuern."))
                elif d is not None and d < 30:
                    findings.append(_finding("low", "TLS-Zertifikat läuft in Kürze ab",
                                             f"noch {d} Tage gültig", "Erneuerung einplanen."))
                proto = (tls.get("protocol") or "")
                if proto and ("1.0" in proto or "1.1" in proto):
                    findings.append(_finding("medium", f"Veraltetes TLS-Protokoll ({proto})",
                                             "TLS 1.0/1.1 gelten als unsicher.", "Nur TLS 1.2+ erlauben."))
        else:
            findings.append(_finding("medium", "Keine HTTPS-Verschlüsselung",
                                     "Die Seite wurde über unverschlüsseltes HTTP aufgerufen.",
                                     "TLS einrichten und HTTP dauerhaft auf HTTPS umleiten."))

        # http -> https redirect
        if is_https:
            try:
                plain = await client.get(f"http://{host}{parsed.path or '/'}", follow_redirects=False)
                if plain.status_code not in (301, 302, 307, 308) or \
                        not (plain.headers.get("location", "").lower().startswith("https")):
                    findings.append(_finding("medium", "HTTP wird nicht auf HTTPS umgeleitet",
                                             f"http:// antwortet mit Status {plain.status_code}.",
                                             "Dauerhafte Weiterleitung von HTTP auf HTTPS einrichten."))
            except Exception:  # noqa: BLE001
                pass

        findings += _header_findings(resp, is_https)
        findings += _banner_findings(resp)

        body = resp.text[:200000]
        if re.search(r"<title>\s*Index of /|<h1>\s*Index of /", body):
            findings.append(_finding("medium", "Verzeichnisauflistung aktiv",
                                     "Der Server listet Verzeichnisinhalte auf.", "Directory-Listing/Autoindex abschalten."))
        if is_https and re.search(r"""(?:src|href)\s*=\s*["']http://""", body):
            findings.append(_finding("low", "Gemischte Inhalte (Mixed Content)",
                                     "HTTPS-Seite lädt Ressourcen über http://.", "Alle Ressourcen über https:// einbinden."))

        findings += await _probe_paths(client, f"{scheme}://{host}:{port}" if parsed.port else f"{scheme}://{host}")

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
        url, alert, enabled = t.url, t.alert, t.enabled
    res = await scan_url(url)
    now = datetime.now(timezone.utc)
    with session() as db:
        t = db.get(WebScanTarget, target_id)
        if not t:
            return None
        t.last_scanned = now
        t.last_status = res["status"]
        t.last_error = res["error"]
        t.last_grade = res["grade"]
        t.last_score = res["score"]
        t.last_summary = res["summary"]
        t.last_findings = res["findings"]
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
        for t in db.query(WebScanTarget).filter(WebScanTarget.enabled.is_(True),
                                                 WebScanTarget.interval_hours > 0).all():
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
