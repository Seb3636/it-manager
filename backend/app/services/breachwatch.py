"""Data-breach exposure monitoring – read-only lookups against public breach databases.

Two kinds of signal, no attacks and nothing intrusive:
  * free, no key:  the public Have I Been Pwned breach catalogue (and, for a watched domain, which of those
                   breaches name that domain) and the Pwned Passwords range API (k-anonymity: only the first 5
                   characters of a password's SHA-1 hash ever leave this server; the password itself never does).
  * with a HIBP API key (configured under Einstellungen): per-account and per-domain breaches, pastes and
                   infostealer "stealer log" entries. Domain lookups require the domain to be verified at HIBP.

Passwords are never stored or logged. HIBP requests are serialised and rate-limited to stay within the API terms.
"""
import asyncio
import hashlib
import logging
import re
from datetime import datetime, timezone

import httpx

from ..crypto import decrypt
from ..db import session
from ..models import BreachWatch
from ..security import get_setting
from ..ws import hub

log = logging.getLogger("itm.breachwatch")

HIBP = "https://haveibeenpwned.com/api/v3"
PWNED_PW = "https://api.pwnedpasswords.com/range"
UA = "IT-Manager-Cockpit-BreachMonitor"
TIMEOUT = 20
SETTING_KEY = "hibp_api_key"

STATUS_LABEL = {"ok": "unauffällig", "exposed": "betroffen", "error": "Fehler",
                "pending": "noch nicht geprüft", "nokey": "kein API-Schlüssel"}
SEV_LABEL = {"critical": "Kritisch", "high": "Hoch", "medium": "Mittel", "low": "Niedrig", "info": "Info"}
SEV_RANK = {"critical": 4, "high": 3, "medium": 2, "low": 1, "info": 0}

# one HIBP key app-wide; serialise + throttle authed calls to respect the rate limit / terms
_hibp_lock = asyncio.Lock()
_catalog: dict = {"at": 0.0, "data": []}


def api_key() -> str | None:
    """The configured HIBP key (stored encrypted), or None."""
    return decrypt(get_setting(SETTING_KEY)) or None


def _finding(sev, title, detail="", rec="", source="", when=None) -> dict:
    return {"severity": sev, "title": title, "detail": detail, "recommendation": rec, "source": source, "when": when}


# --------------------------------------------------------------------------- Pwned Passwords (free, no key)
async def check_password(password: str) -> dict:
    """How often this password appears in known breaches, via the k-anonymity range API.
    Only the first 5 hex chars of the SHA-1 hash are sent; the password never leaves this server."""
    if not password:
        return {"count": 0}
    sha1 = hashlib.sha1(password.encode("utf-8")).hexdigest().upper()  # noqa: S324 – required by the HIBP range API
    prefix, suffix = sha1[:5], sha1[5:]
    async with httpx.AsyncClient(timeout=TIMEOUT, headers={"user-agent": UA, "Add-Padding": "true"}) as c:
        r = await c.get(f"{PWNED_PW}/{prefix}")
        r.raise_for_status()
        for line in r.text.splitlines():
            suf, _, cnt = line.partition(":")
            if suf.strip().upper() == suffix:
                n = int(cnt.strip() or 0)
                return {"count": n}
    return {"count": 0}


# --------------------------------------------------------------------------- public breach catalogue (free)
async def catalog(force: bool = False) -> list[dict]:
    """All breaches known to HIBP (public, no key). Cached for an hour."""
    import time
    if not force and _catalog["data"] and time.time() - _catalog["at"] < 3600:
        return _catalog["data"]
    try:
        async with httpx.AsyncClient(timeout=TIMEOUT, headers={"user-agent": UA}) as c:
            r = await c.get(f"{HIBP}/breaches")
            r.raise_for_status()
            _catalog.update(at=time.time(), data=r.json())
    except Exception:  # noqa: BLE001
        log.exception("Breach-Katalog konnte nicht geladen werden")
    return _catalog["data"]


async def catalog_stats() -> dict:
    data = await catalog()
    return {"count": len(data), "pwned_accounts": sum(b.get("PwnCount") or 0 for b in data)}


# --------------------------------------------------------------------------- HIBP authed calls
async def _hibp(path: str) -> tuple[int, object]:
    """One authed HIBP GET. Returns (status_code, parsed_json_or_None). Serialised + throttled."""
    key = api_key()
    if not key:
        return 0, None
    headers = {"user-agent": UA, "hibp-api-key": key}
    async with _hibp_lock:
        async with httpx.AsyncClient(timeout=TIMEOUT, headers=headers) as c:
            for _ in range(2):
                r = await c.get(f"{HIBP}{path}")
                if r.status_code == 429:  # rate limited – wait the advised time, then retry once
                    await asyncio.sleep(min(float(r.headers.get("retry-after", 2)) + 0.5, 10))
                    continue
                await asyncio.sleep(1.6)  # stay well under the per-key rate limit
                if r.status_code == 404:
                    return 404, None
                if r.status_code == 200:
                    try:
                        return 200, r.json()
                    except Exception:  # noqa: BLE001
                        return 200, None
                return r.status_code, None
    return 429, None


def _breach_severity(dataclasses: list) -> str:
    dc = {str(x).lower() for x in (dataclasses or [])}
    if dc & {"passwords", "password hints", "security questions and answers", "auth tokens",
             "bank account numbers", "credit cards", "partial credit card data"}:
        return "high"
    return "medium"


# --------------------------------------------------------------------------- per-entry check
async def check_value(kind: str, value: str) -> dict:
    """Look up one e-mail address or domain. Returns {status, error, findings, summary}."""
    kind = "domain" if kind == "domain" else "email"
    value = (value or "").strip().lower()
    findings: list[dict] = []
    counts = {"breaches": 0, "pastes": 0, "stealer_logs": 0, "catalog": 0}
    has_key = bool(api_key())
    try:
        # free signal: the public catalogue naming this domain
        if kind == "domain":
            for b in await catalog():
                if (b.get("Domain") or "").lower() == value:
                    counts["catalog"] += 1
                    findings.append(_finding(
                        "info", f"Bekannter Breach: {b.get('Title') or b.get('Name')}",
                        f"{b.get('PwnCount') or '?'} Konten betroffen"
                        + ("" if has_key else " – mit HIBP-Schlüssel siehst du, welche Postfächer dieser Domain betroffen sind."),
                        source="HIBP-Katalog", when=b.get("BreachDate")))

        if not has_key:
            status = "exposed" if any(SEV_RANK[f["severity"]] >= 2 for f in findings) else ("ok" if kind == "domain" else "nokey")
            return {"status": status, "error": None, "findings": findings, "summary": counts}

        enc = value.replace("/", "%2F")
        if kind == "email":
            code, data = await _hibp(f"/breachedaccount/{enc}?truncateResponse=false&includeUnverified=true")
            for b in data or []:
                counts["breaches"] += 1
                findings.append(_finding(
                    _breach_severity(b.get("DataClasses")), f"In Leak gefunden: {b.get('Title') or b.get('Name')}",
                    "Betroffene Daten: " + (", ".join(b.get("DataClasses") or []) or "unbekannt"),
                    "Passwörter dieses Kontos überall ändern, wo sie wiederverwendet wurden; 2FA aktivieren.",
                    source="HIBP", when=b.get("BreachDate")))
            code, data = await _hibp(f"/pasteaccount/{enc}")
            for p in data or []:
                counts["pastes"] += 1
                findings.append(_finding(
                    "medium", f"In Paste veröffentlicht: {p.get('Source')}",
                    f"{p.get('Title') or p.get('Id')} ({p.get('EmailCount') or '?'} Adressen)",
                    "Prüfen, welche Daten dort stehen; betroffene Zugangsdaten ändern.",
                    source=f"Paste/{p.get('Source')}", when=p.get("Date")))
            code, data = await _hibp(f"/stealerlogsbyemail/{enc}")
            for dom in data or []:
                counts["stealer_logs"] += 1
                findings.append(_finding(
                    "critical", f"In Stealer-Log: Zugangsdaten für {dom}",
                    "Diese Adresse wurde samt eingegebenem Passwort von Schadsoftware (Infostealer) auf einem Gerät abgegriffen.",
                    "Dringend: betroffenes Gerät auf Schadsoftware prüfen, alle dort genutzten Passwörter ändern, Sitzungen abmelden.",
                    source="HIBP Stealer-Log", when=None))
        else:  # domain
            code, data = await _hibp(f"/breacheddomain/{enc}")
            if code == 403:
                return {"status": "error", "error": "Domain ist bei HIBP nicht verifiziert – Domain-Abfrage nicht erlaubt.",
                        "findings": findings, "summary": counts}
            total = sum(len(v) for v in (data or {}).values()) if isinstance(data, dict) else 0
            for alias, breaches in (data or {}).items():
                counts["breaches"] += 1
                findings.append(_finding(
                    "high", f"Betroffenes Postfach: {alias}@{value}",
                    "Gefunden in: " + (", ".join(breaches) or "unbekannt"),
                    "Passwort dieses Postfachs ändern; 2FA aktivieren.", source="HIBP", when=None))
            code, data = await _hibp(f"/stealerlogsbyemaildomain/{enc}")
            if isinstance(data, dict):
                for alias, domains in data.items():
                    counts["stealer_logs"] += 1
                    findings.append(_finding(
                        "critical", f"Stealer-Log: {alias}@{value}",
                        "Zugangsdaten für: " + (", ".join(domains[:8]) or "?"),
                        "Dringend: Gerät des Nutzers auf Infostealer prüfen, Passwörter ändern, Sitzungen abmelden.",
                        source="HIBP Stealer-Log", when=None))

        findings.sort(key=lambda f: -SEV_RANK[f["severity"]])
        status = "exposed" if any(SEV_RANK[f["severity"]] >= 2 for f in findings) else "ok"
        return {"status": status, "error": None, "findings": findings, "summary": counts}
    except Exception as e:  # noqa: BLE001
        log.exception("Breach-Abfrage %s %s", kind, value)
        return {"status": "error", "error": str(e)[:400], "findings": findings, "summary": counts}


def _finding_id(f: dict) -> str:
    return f"{f.get('source')}|{f.get('title')}"


# --------------------------------------------------------------------------- persistence / scheduling
def dict_of(t: BreachWatch, customer_name: str | None = None) -> dict:
    return {"id": t.id, "kind": t.kind, "value": t.value, "label": t.label, "customer_id": t.customer_id,
            "customer_name": customer_name, "interval_hours": t.interval_hours, "alert": t.alert, "enabled": t.enabled,
            "created": t.created, "last_checked": t.last_checked, "last_status": t.last_status,
            "status_label": STATUS_LABEL.get(t.last_status or ""), "last_summary": t.last_summary or {},
            "last_error": t.last_error}


async def check_target(target_id: int) -> dict | None:
    with session() as db:
        t = db.get(BreachWatch, target_id)
        if not t:
            return None
        kind, value = t.kind, t.value
    res = await check_value(kind, value)
    now = datetime.now(timezone.utc)
    with session() as db:
        t = db.get(BreachWatch, target_id)
        if not t:
            return None
        prev_seen = set(t.seen or [])
        current = {_finding_id(f): f for f in res["findings"]}
        new_bad = [f for fid, f in current.items() if fid not in prev_seen and SEV_RANK[f["severity"]] >= 3]
        t.last_checked, t.last_status, t.last_error = now, res["status"], res["error"]
        t.last_summary, t.last_findings = res["summary"], res["findings"]
        t.seen = sorted(current.keys())
        db.commit()
        label, do_alert = (t.label or t.value), (t.enabled and t.alert)
        result = dict_of(t)
        result["findings"] = res["findings"]
        result["new_count"] = len(new_bad)
    hub.publish("breachwatch", {"id": target_id, "status": res["status"], "new": len(new_bad)})
    if do_alert and res["status"] != "error":
        bad = [f for f in res["findings"] if SEV_RANK[f["severity"]] >= 3]
        from .alerts import evaluate_breach
        detail = "; ".join(f["title"] for f in bad[:3]) if bad else ""
        await evaluate_breach(target_id, label, bool(bad), detail)
    return result


async def check_due() -> None:
    now = datetime.now(timezone.utc)
    with session() as db:
        ids = []
        for t in db.query(BreachWatch).filter(BreachWatch.enabled.is_(True), BreachWatch.interval_hours > 0).all():
            if not t.last_checked:
                ids.append(t.id)
                continue
            last = t.last_checked
            if last.tzinfo is None:
                last = last.replace(tzinfo=timezone.utc)
            if (now - last).total_seconds() >= t.interval_hours * 3600:
                ids.append(t.id)
    for tid in ids:
        try:
            await check_target(tid)
        except Exception:  # noqa: BLE001
            log.exception("Breach-Check %s", tid)
