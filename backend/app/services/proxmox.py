"""Proxmox VE monitoring & guest power management via the REST API (API token)."""
import asyncio
import logging
import time

import httpx

log = logging.getLogger("itm.proxmox")


class ProxmoxError(Exception):
    pass


class Api:
    def __init__(self, url: str, token_id: str, token_secret: str, verify_tls: bool = False):
        self.base = url.rstrip("/") + "/api2/json"
        self.headers = {"Authorization": f"PVEAPIToken={token_id}={token_secret}"}
        self.verify = verify_tls

    def client(self) -> httpx.AsyncClient:
        return httpx.AsyncClient(base_url=self.base, headers=self.headers, verify=self.verify, timeout=25)

    async def get(self, c: httpx.AsyncClient, path: str):
        r = await c.get(path)
        if r.status_code == 401:
            raise ProxmoxError("API-Token ungültig (401)")
        if r.status_code == 403:
            raise PermissionError(path)
        r.raise_for_status()
        return r.json().get("data")

    async def version(self):
        async with self.client() as c:
            return await self.get(c, "/version")

    async def post(self, path: str, data: dict | None = None):
        async with self.client() as c:
            r = await c.post(path, data=data or {})
            if r.status_code in (401, 403):
                raise ProxmoxError(f"Keine Berechtigung ({r.status_code}) – Token braucht VM.PowerMgmt")
            r.raise_for_status()
            return r.json().get("data")


async def _opt(coro, default=None):
    """Optional endpoints: missing privileges or features must not break the whole collection."""
    try:
        return await coro
    except PermissionError:
        return default
    except (httpx.HTTPError, ValueError) as e:
        log.debug("Proxmox optional: %s", e)
        return default


def _pct(used, total):
    return round(used / total * 100, 1) if used is not None and total else None


async def collect(api: Api) -> dict:
    async with api.client() as c:
        version = await api.get(c, "/version")
        status = await _opt(api.get(c, "/cluster/status"), [])
        resources = await api.get(c, "/cluster/resources")
        tasks = await _opt(api.get(c, "/cluster/tasks"), [])
        backup_jobs = await _opt(api.get(c, "/cluster/backup"), [])
        ha = await _opt(api.get(c, "/cluster/ha/status/current"), [])

        nodes_res = [r for r in resources if r.get("type") == "node"]
        nodes = []

        async def node_details(n):
            name = n["node"]
            online = n.get("status") == "online"
            info = {"name": name, "online": online, "cpu": round((n.get("cpu") or 0) * 100, 1) if online else None,
                    "maxcpu": n.get("maxcpu"), "mem": _pct(n.get("mem"), n.get("maxmem")), "mem_used": n.get("mem"),
                    "mem_total": n.get("maxmem"), "uptime": n.get("uptime"), "level": n.get("level")}
            if not online:
                return info
            st, upd, sub, disks = await asyncio.gather(
                _opt(api.get(c, f"/nodes/{name}/status"), {}), _opt(api.get(c, f"/nodes/{name}/apt/update"), None),
                _opt(api.get(c, f"/nodes/{name}/subscription"), {}), _opt(api.get(c, f"/nodes/{name}/disks/list"), []))
            rootfs = (st or {}).get("rootfs") or {}
            swap = (st or {}).get("swap") or {}
            info.update({
                "pveversion": (st or {}).get("pveversion"), "kernel": ((st or {}).get("current-kernel") or {}).get("release")
                or (st or {}).get("kversion"), "loadavg": (st or {}).get("loadavg"),
                "cpu_model": ((st or {}).get("cpuinfo") or {}).get("model"),
                "rootfs": _pct(rootfs.get("used"), rootfs.get("total")), "swap": _pct(swap.get("used"), swap.get("total")),
                "updates": None if upd is None else len(upd),
                "update_packages": None if upd is None else [f"{u.get('Package')} {u.get('OldVersion', '')} → {u.get('Version', '')}"
                                                             for u in upd][:100],
                "pve_update": None if upd is None else next((u.get("Version") for u in upd if u.get("Package") == "pve-manager"), None),
                "subscription": {"status": (sub or {}).get("status"), "level": (sub or {}).get("level"),
                                 "next_due": (sub or {}).get("nextduedate")},
                "disks": [{"dev": d.get("devpath"), "model": d.get("model"), "type": d.get("type"), "size": d.get("size"),
                           "health": d.get("health"), "wearout": d.get("wearout"), "used": d.get("used")} for d in (disks or [])],
            })
            return info
        nodes = await asyncio.gather(*(node_details(n) for n in nodes_res))

    guests = []
    for r in resources:
        if r.get("type") not in ("qemu", "lxc") or r.get("template"):
            continue
        running = r.get("status") == "running"
        guests.append({
            "vmid": r.get("vmid"), "name": r.get("name") or f"{r.get('type')} {r.get('vmid')}", "type": r.get("type"),
            "node": r.get("node"), "status": r.get("status"), "running": running,
            "cpu": round((r.get("cpu") or 0) * 100, 1) if running else None, "maxcpu": r.get("maxcpu"),
            "mem": _pct(r.get("mem"), r.get("maxmem")) if running else None, "maxmem": r.get("maxmem"),
            "disk": _pct(r.get("disk"), r.get("maxdisk")) if r.get("type") == "lxc" else None, "maxdisk": r.get("maxdisk"),
            "uptime": r.get("uptime"), "netin": r.get("netin"), "netout": r.get("netout"),
            "tags": [t for t in (r.get("tags") or "").split(";") if t], "hastate": r.get("hastate"), "lock": r.get("lock"),
        })
    storages = [{"name": r.get("storage"), "node": r.get("node"), "type": r.get("plugintype"), "status": r.get("status"),
                 "shared": bool(r.get("shared")), "used": r.get("disk"), "total": r.get("maxdisk"),
                 "percent": _pct(r.get("disk"), r.get("maxdisk")), "content": r.get("content")}
                for r in resources if r.get("type") == "storage"]

    cluster = next((s for s in status or [] if s.get("type") == "cluster"), None)
    now = time.time()
    backups = [t for t in tasks or [] if t.get("type") == "vzdump"]
    recent = [t for t in backups if (t.get("starttime") or 0) > now - 7 * 86400]
    return {
        "ts": now, "version": (version or {}).get("version"), "release": (version or {}).get("release"),
        "cluster": {"name": cluster.get("name"), "quorate": bool(cluster.get("quorate")), "nodes": cluster.get("nodes")}
        if cluster else None,
        "nodes": sorted(nodes, key=lambda n: n["name"]),
        "guests": sorted(guests, key=lambda g: g["vmid"] or 0),
        "storages": sorted(storages, key=lambda s: (s["node"] or "", s["name"] or "")),
        "backups": [{"node": t.get("node"), "vmid": t.get("id"), "start": t.get("starttime"), "end": t.get("endtime"),
                     "status": t.get("status"), "ok": t.get("status") == "OK", "user": t.get("user")}
                    for t in sorted(recent, key=lambda t: t.get("starttime") or 0, reverse=True)[:50]],
        "backup_jobs": [{"id": j.get("id"), "schedule": j.get("schedule") or j.get("starttime"), "enabled": j.get("enabled", 1) != 0,
                         "storage": j.get("storage"), "vmids": j.get("vmid") or ("alle" if j.get("all") else ""),
                         "mode": j.get("mode"), "comment": j.get("comment")} for j in backup_jobs or []],
        "ha": [{"sid": h.get("sid"), "state": h.get("state"), "node": h.get("node"), "status": h.get("status")}
               for h in ha or [] if h.get("type") == "service"],
        "tasks_failed": [{"type": t.get("type"), "node": t.get("node"), "id": t.get("id"), "status": t.get("status"),
                          "start": t.get("starttime")} for t in tasks or []
                         if t.get("status") not in (None, "OK", "") and t.get("endtime") and (t.get("starttime") or 0) > now - 86400][:20],
    }


ACTIONS = {"start", "shutdown", "stop", "reboot", "suspend", "resume"}


async def guest_action(api: Api, node: str, kind: str, vmid: int, action: str) -> str:
    if action not in ACTIONS or kind not in ("qemu", "lxc"):
        raise ProxmoxError("Ungültige Aktion")
    if kind == "lxc" and action in ("suspend", "resume"):
        raise ProxmoxError("Container unterstützen kein Pausieren über diese Funktion")
    return await api.post(f"/nodes/{node}/{kind}/{int(vmid)}/status/{action}")
