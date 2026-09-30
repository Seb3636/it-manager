"""Firmware update check for Sophos Firewall: compares the installed SFOS build with Sophos' public release notes."""
import html
import logging
import re
import time
from datetime import datetime

import httpx

log = logging.getLogger("itm.sophos.updates")
NOTES_URL = "https://docs.sophos.com/releasenotes/output/en-us/nsg/sf_{code}_rn.html"
CACHE_SECONDS = 6 * 3600
_cache: dict[str, tuple[float, list[dict]]] = {}


def parse_installed(firmware: str | None) -> dict | None:
    """'22.0.1 MR-1-Build490' / 'SFOS 21.5.0 GA-Build171' → {major, minor, label, build}."""
    if not firmware:
        return None
    m = re.search(r"(\d+)\.(\d+)(?:\.\d+)?\s*(GA|MR[- ]?\d+)?.*?Build[- ]?(\d+)", firmware, re.I)
    if not m:
        return None
    label = (m.group(3) or "").upper().replace("-", "").replace(" ", "")
    return {"major": int(m.group(1)), "minor": int(m.group(2)), "label": label, "build": int(m.group(4)),
            "version": f"{m.group(1)}.{m.group(2)} {label}".strip()}


async def _releases(client: httpx.AsyncClient, code: str) -> list[dict]:
    hit = _cache.get(code)
    if hit and time.time() - hit[0] < CACHE_SECONDS:
        return hit[1]
    url = NOTES_URL.format(code=code)
    r = await client.get(url)
    releases = []
    if r.status_code == 200:
        text = re.sub(r"\s+", " ", html.unescape(re.sub(r"<[^>]+>", " ", r.text)))
        for m in re.finditer(r"Version (\d+)\.(\d+) (GA|MR\s?\d+) Build (\d+)\s*Released on ([A-Z][a-z]+ \d{1,2}, \d{4})", text):
            try:
                released = datetime.strptime(m.group(5), "%B %d, %Y").date().isoformat()
            except ValueError:
                released = None
            releases.append({"version": f"{m.group(1)}.{m.group(2)} {m.group(3).replace(' ', '')}", "major": int(m.group(1)),
                             "minor": int(m.group(2)), "build": int(m.group(4)), "released": released, "notes": url})
    _cache[code] = (time.time(), releases)
    return releases


def _codes(major: int, minor: int) -> list[str]:
    """Release-note pages to look at: current line, the .5 line and the next major."""
    cands = [(major, minor), (major, 5), (major + 1, 0), (major + 1, 5)]
    # page codes: 22.0 → "220", 21.5 → "215"
    return [f"{a}{b}" for a, b in dict.fromkeys(c for c in cands if c >= (major, minor))]


async def check(firmware: str | None) -> dict | None:
    inst = parse_installed(firmware)
    if not inst:
        return None
    found: list[dict] = []
    async with httpx.AsyncClient(timeout=20, follow_redirects=True, headers={"User-Agent": "IT-Manager update check"}) as c:
        for code in _codes(inst["major"], inst["minor"]):
            try:
                found += await _releases(c, code)
            except httpx.HTTPError as e:
                log.info("Release notes %s nicht abrufbar: %s", code, e)
    same_line = [r for r in found if (r["major"], r["minor"]) == (inst["major"], inst["minor"])]
    newer = [r for r in found if (r["major"], r["minor"], r["build"]) > (inst["major"], inst["minor"], inst["build"])]
    latest_line = max(same_line, key=lambda r: r["build"], default=None)
    latest = max(newer, key=lambda r: (r["major"], r["minor"], r["build"]), default=None)
    return {
        "installed": inst["version"], "installed_build": inst["build"],
        "update_available": bool(latest and latest["build"] > inst["build"]),
        "latest_in_line": latest_line, "newest": latest,
        "new_major": bool(latest and (latest["major"], latest["minor"]) != (inst["major"], inst["minor"])),
        "checked": time.time(), "source_ok": bool(found),
    }
