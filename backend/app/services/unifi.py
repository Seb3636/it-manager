"""UniFi Network: official Integration API (API key) – sites, devices, statistics, clients."""
import asyncio
import logging
import time

import httpx

log = logging.getLogger("itm.unifi")
# UniFi OS consoles (UDM, UCG, Cloud Key Gen2+) proxy the Network app; self-hosted Network apps serve it directly
PREFIXES = ("/proxy/network/integration", "/integration")


class UnifiError(Exception):
    pass


class Api:
    def __init__(self, url: str, api_key: str, site: str | None = None, verify_tls: bool = False):
        self.url = url.rstrip("/")
        self.headers = {"X-API-KEY": api_key, "Accept": "application/json"}
        self.site = site or ""
        self.verify = verify_tls
        self.prefix: str | None = None

    def client(self) -> httpx.AsyncClient:
        return httpx.AsyncClient(headers=self.headers, verify=self.verify, timeout=25)

    async def _get(self, c: httpx.AsyncClient, path: str, **params):
        if self.prefix is None:
            await self.detect(c)
        r = await c.get(f"{self.url}{self.prefix}{path}", params=params or None)
        if r.status_code == 401:
            raise UnifiError("API-Key ungültig (401)")
        r.raise_for_status()
        return r.json()

    async def detect(self, c: httpx.AsyncClient) -> dict:
        last = None
        for p in PREFIXES:
            try:
                r = await c.get(f"{self.url}{p}/v1/info")
            except httpx.HTTPError as e:
                raise UnifiError(f"Keine Verbindung zu {self.url}: {e}") from e
            if r.status_code == 401:
                raise UnifiError("API-Key ungültig (401) – unter UniFi Network → Einstellungen → Integrationen erzeugen")
            if r.status_code == 200 and "json" in r.headers.get("content-type", ""):
                self.prefix = p
                return r.json()
            last = r.status_code
        raise UnifiError(f"Keine UniFi-Integration-API gefunden (HTTP {last}) – Network-Version ≥ 9 nötig")

    async def paged(self, c, path: str) -> list:
        out, offset = [], 0
        while True:
            page = await self._get(c, path, offset=offset, limit=200)
            data = page.get("data", []) if isinstance(page, dict) else page
            out += data
            total = page.get("totalCount", len(out)) if isinstance(page, dict) else len(out)
            offset += len(data)
            if not data or offset >= total:
                return out

    async def sites(self) -> list[dict]:
        async with self.client() as c:
            info = await self.detect(c)
            sites = await self.paged(c, "/v1/sites")
        return [{"id": s.get("id"), "name": s.get("name"), "ref": s.get("internalReference"),
                 "version": info.get("applicationVersion")} for s in sites]


async def collect(api: Api) -> dict:
    async with api.client() as c:
        info = await api.detect(c)
        sites = await api.paged(c, "/v1/sites")
        if not sites:
            raise UnifiError("Keine Site gefunden")
        site = next((s for s in sites if api.site in (s.get("id"), s.get("internalReference"), s.get("name"))), None) \
            if api.site else sites[0]
        if not site:
            raise UnifiError(f"Site '{api.site}' nicht gefunden (verfügbar: {', '.join(s.get('name', '?') for s in sites)})")
        sid = site["id"]
        devices = await api.paged(c, f"/v1/sites/{sid}/devices")
        clients = await api.paged(c, f"/v1/sites/{sid}/clients")
        sem = asyncio.Semaphore(4)

        async def details(d):
            async with sem:
                det, stats = await asyncio.gather(
                    api._get(c, f"/v1/sites/{sid}/devices/{d['id']}"),
                    api._get(c, f"/v1/sites/{sid}/devices/{d['id']}/statistics/latest"), return_exceptions=True)
            det = det if isinstance(det, dict) else {}
            stats = stats if isinstance(stats, dict) else {}
            ifaces = det.get("interfaces") or {}
            ports = ifaces.get("ports") or [] if isinstance(ifaces, dict) else []
            radios = ifaces.get("radios") or [] if isinstance(ifaces, dict) else []
            uplink = stats.get("uplink") or {}
            feats = d.get("features") or det.get("features") or []
            if isinstance(feats, dict):
                feats = list(feats)
            return {
                "id": d.get("id"), "name": d.get("name") or d.get("macAddress"), "model": d.get("model"),
                "mac": d.get("macAddress"), "ip": d.get("ipAddress"), "state": d.get("state"),
                "online": (d.get("state") or "").upper() == "ONLINE", "features": feats,
                "firmware": det.get("firmwareVersion"), "firmware_updatable": bool(det.get("firmwareUpdatable")),
                "uplink_device": (det.get("uplink") or {}).get("deviceId"),
                "uptime": stats.get("uptimeSec"), "cpu": stats.get("cpuUtilizationPct"), "mem": stats.get("memoryUtilizationPct"),
                "load": stats.get("loadAverage1Min"), "last_heartbeat": stats.get("lastHeartbeatAt"),
                "tx_bps": uplink.get("txRateBps"), "rx_bps": uplink.get("rxRateBps"),
                "ports_total": len(ports), "ports_up": sum(1 for p in ports if (p.get("state") or "").upper() == "UP"),
                "ports": [{"idx": p.get("idx"), "state": p.get("state"), "speed": p.get("speedMbps"), "max_speed": p.get("maxSpeedMbps"),
                           "connector": p.get("connector"), "poe": (p.get("poe") or {}).get("state")} for p in ports],
                "radios": [{"band": r.get("frequencyGHz"), "standard": r.get("wlanStandard"), "channel": r.get("channel"),
                            "width": r.get("channelWidthMHz")} for r in radios],
            }
        devs = await asyncio.gather(*(details(d) for d in devices))

    by_dev: dict[str, int] = {}
    for cl in clients:
        up = cl.get("uplinkDeviceId")
        if up:
            by_dev[up] = by_dev.get(up, 0) + 1
    for d in devs:
        d["clients"] = by_dev.get(d["id"], 0)
    types: dict[str, int] = {}
    for cl in clients:
        t = (cl.get("type") or "?").upper()
        types[t] = types.get(t, 0) + 1
    return {
        "ts": time.time(), "version": info.get("applicationVersion"),
        "site": {"id": site.get("id"), "name": site.get("name"), "ref": site.get("internalReference")},
        "sites": [{"id": s.get("id"), "name": s.get("name")} for s in sites],
        "devices": sorted(devs, key=lambda d: (not d["online"], d["name"] or "")),
        "clients_total": len(clients), "clients_by_type": types,
        "clients": [{"name": cl.get("name") or cl.get("macAddress"), "ip": cl.get("ipAddress"), "mac": cl.get("macAddress"),
                     "type": cl.get("type"), "since": cl.get("connectedAt"), "uplink": cl.get("uplinkDeviceId")}
                    for cl in clients][:1000],
    }
