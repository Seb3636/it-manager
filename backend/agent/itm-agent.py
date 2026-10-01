#!/usr/bin/env python3
"""IT-Manager monitoring agent. Pure stdlib, Python >= 3.6.

  itm-agent.py --once              print one JSON snapshot and exit (used for agentless SSH polling)
  itm-agent.py -c /etc/itm-agent.conf   push snapshots to the IT-Manager server in a loop
"""
import json
import os
import platform
import socket
import ssl
import subprocess
import sys
import time
import http.client
import urllib.request

VERSION = "1.3.0"
REAL_FS = {"ext2", "ext3", "ext4", "xfs", "btrfs", "zfs", "vfat", "f2fs", "reiserfs", "jfs", "ntfs", "ntfs3", "exfat", "nfs", "nfs4", "cifs", "fuse.mergerfs"}
SKIP_NET = ("lo", "veth", "docker", "br-", "virbr", "vnet", "tap", "fwpr", "fwln", "fwbr", "cali", "flannel", "cni")


def read(path, default=""):
    try:
        with open(path) as f:
            return f.read()
    except Exception:
        return default


def cpu_times():
    parts = read("/proc/stat").splitlines()[0].split()[1:]
    vals = [int(x) for x in parts]
    idle = vals[3] + (vals[4] if len(vals) > 4 else 0)
    return idle, sum(vals)


def net_bytes():
    rx = tx = 0
    for line in read("/proc/net/dev").splitlines()[2:]:
        name, data = line.split(":", 1)
        name = name.strip()
        if name.startswith(SKIP_NET):
            continue
        f = data.split()
        rx += int(f[0])
        tx += int(f[8])
    return rx, tx


def meminfo():
    info = {}
    for line in read("/proc/meminfo").splitlines():
        k, v = line.split(":", 1)
        info[k] = int(v.split()[0]) * 1024
    total = info.get("MemTotal", 0)
    avail = info.get("MemAvailable", info.get("MemFree", 0))
    swap_t = info.get("SwapTotal", 0)
    swap_u = swap_t - info.get("SwapFree", 0)
    return {
        "total": total, "used": total - avail,
        "percent": round((total - avail) / total * 100, 1) if total else 0,
        "swap_total": swap_t, "swap_used": swap_u,
    }


def disks():
    out, seen = [], set()
    for line in read("/proc/mounts").splitlines():
        p = line.split()
        if len(p) < 3 or p[2] not in REAL_FS or p[0] in seen:
            continue
        mnt = p[1].replace("\\040", " ")
        if mnt.startswith(("/snap", "/var/lib/docker", "/run", "/boot/efi")):
            continue
        try:
            st = os.statvfs(mnt)
        except Exception:
            continue
        total = st.f_blocks * st.f_frsize
        if total == 0:
            continue
        free = st.f_bavail * st.f_frsize
        used = total - st.f_bfree * st.f_frsize
        seen.add(p[0])
        out.append({"mount": mnt, "device": p[0], "fs": p[2], "total": total, "used": used,
                    "percent": round(used / (used + free) * 100, 1) if used + free else 0})
    return out


def os_release():
    d = {}
    for line in read("/etc/os-release").splitlines():
        if "=" in line:
            k, v = line.split("=", 1)
            d[k] = v.strip('"')
    return d.get("PRETTY_NAME") or platform.system()


def cpu_model():
    for line in read("/proc/cpuinfo").splitlines():
        if line.startswith("model name"):
            return line.split(":", 1)[1].strip()
    return platform.machine()


def temperature():
    best = None
    base = "/sys/class/thermal"
    try:
        for z in os.listdir(base):
            t = read(os.path.join(base, z, "temp")).strip()
            if t:
                v = int(t) / 1000
                best = v if best is None else max(best, v)
    except Exception:
        pass
    return best


class UnixHTTP(http.client.HTTPConnection):
    def __init__(self, path):
        super().__init__("localhost", timeout=5)
        self.sock_path = path

    def connect(self):
        self.sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        self.sock.settimeout(5)
        self.sock.connect(self.sock_path)


def docker_get(path):
    c = UnixHTTP("/var/run/docker.sock")
    c.request("GET", path)
    r = c.getresponse()
    data = r.read()
    c.close()
    if r.status != 200:
        raise RuntimeError("docker api %s" % r.status)
    return json.loads(data)


def docker():
    if not os.path.exists("/var/run/docker.sock"):
        return None
    try:
        items = docker_get("/containers/json?all=1")
    except Exception as e:
        return {"error": str(e), "containers": []}
    res = []
    for c in items:
        labels = c.get("Labels") or {}
        res.append({
            "id": c["Id"][:12], "name": (c.get("Names") or ["?"])[0].lstrip("/"),
            "image": c.get("Image"), "state": c.get("State"), "status": c.get("Status"),
            "project": labels.get("com.docker.compose.project"),
            "health": "healthy" if "(healthy)" in (c.get("Status") or "") else
                      "unhealthy" if "(unhealthy)" in (c.get("Status") or "") else None,
        })
    return {"containers": sorted(res, key=lambda x: x["name"])}


def sh(cmd, timeout=20):
    try:
        return subprocess.run(cmd, shell=True, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                              timeout=timeout, universal_newlines=True).stdout
    except Exception:
        return ""


def failed_units():
    out = sh("systemctl list-units --state=failed --no-legend --plain 2>/dev/null")
    return [l.split()[0] for l in out.splitlines() if l.strip()]


_updates_cache = {"ts": 0, "data": None, "stamp": None}


def _pkg_stamp():
    """Changes whenever packages were installed or package lists refreshed."""
    st = []
    for p in ("/var/lib/dpkg/status", "/var/lib/apt/lists", "/var/lib/rpm", "/var/run/reboot-required"):
        try:
            st.append(os.stat(p).st_mtime)
        except OSError:
            st.append(0)
    return tuple(st)


MAX_ITEMS = 300


def _dpkg_installed(name, arch):
    """Install/upgrade time of the current version = mtime of dpkg's file list."""
    for f in ("%s:%s.list" % (name, arch), name + ".list"):
        try:
            return int(os.stat("/var/lib/dpkg/info/" + f).st_mtime)
        except OSError:
            pass
    return None


def _apt_items():
    import re
    out = sh("apt list --upgradable 2>/dev/null", 60)
    items = []
    # openssl/stable-security 3.0.15-1~deb12u1 amd64 [upgradable from: 3.0.14-1~deb12u2]
    for l in out.splitlines():
        m = re.match(r"^([^/\s]+)/(\S+)\s+(\S+)\s+(\S+)(?:.*upgradable from: ([^\]]+))?", l)
        if not m:
            continue
        name, repo, new, arch, cur = m.groups()
        items.append({"name": name, "repo": repo.split(",")[0], "new": new, "current": cur, "arch": arch,
                      "security": "-security" in repo, "installed": _dpkg_installed(name, arch)})
    return items


def _rpm_time(v):
    """dnf prints buildtime as epoch or as "2026-01-17 11:09" (UTC)."""
    import calendar
    v = v.strip()
    if v.isdigit():
        return int(v)
    try:
        return calendar.timegm(time.strptime(v[:16], "%Y-%m-%d %H:%M"))
    except ValueError:
        return None


def _dnf_items():
    items = {}
    out = sh("dnf -q repoquery --upgrades --latest-limit 1 --qf '%{name}|%{arch}|%{evr}|%{buildtime}|%{reponame}' 2>/dev/null", 120)
    for l in out.splitlines():
        p = l.strip().split("|")
        if len(p) == 5 and p[0]:
            items[(p[0], p[1])] = {"name": p[0], "arch": p[1], "new": p[2], "repo": p[4], "security": False,
                                   "released": _rpm_time(p[3])}
    if not items:  # older dnf without --upgrades: fall back to check-update
        out = sh("dnf -q check-update 2>/dev/null", 120)
        for l in out.splitlines():
            p = l.split()
            if len(p) >= 3 and not l.startswith(" ") and "." in p[0]:
                n, a = p[0].rsplit(".", 1)
                items[(n, a)] = {"name": n, "arch": a, "new": p[1], "repo": p[2], "security": False}
    inst = sh("rpm -qa --qf '%{NAME}|%{ARCH}|%{EVR}|%{INSTALLTIME}\\n' 2>/dev/null", 60)
    for l in inst.splitlines():
        p = l.split("|")
        if len(p) == 4 and (p[0], p[1]) in items:
            items[(p[0], p[1])].update(current=p[2], installed=int(p[3]) if p[3].isdigit() else None)
    sec = sh("dnf -q updateinfo list --security 2>/dev/null", 60)
    secpk = {l.split()[-1] for l in sec.splitlines() if len(l.split()) >= 3}
    for it in items.values():
        it["security"] = any(x.startswith(it["name"] + "-" + it["new"].split(":")[-1]) for x in secpk)
    return list(items.values())


def updates(max_age=3600):
    stamp = _pkg_stamp()
    if time.time() - _updates_cache["ts"] < max_age and stamp == _updates_cache["stamp"]:
        return _updates_cache["data"]
    _updates_cache["stamp"] = stamp
    data = {"count": None, "security": None, "packages": [], "items": []}
    items = None
    if os.path.exists("/usr/bin/apt"):
        items = _apt_items()
    elif os.path.exists("/usr/bin/dnf"):
        items = _dnf_items()
    if items is not None:
        items.sort(key=lambda x: (not x["security"], x["name"]))
        data.update(count=len(items), security=sum(1 for i in items if i["security"]),
                    packages=[i["name"] for i in items][:200], items=items[:MAX_ITEMS])
    data["reboot_required"] = os.path.exists("/var/run/reboot-required") or newer_kernel_installed()
    _updates_cache.update(ts=time.time(), data=data)
    return data


# ---- release dates of pending apt updates (from the package changelog, fetched slowly and cached on disk)
_rel = {"cache": None, "path": None, "busy": False}


def _rel_path():
    for d in ("/var/cache/itm-agent", os.path.expanduser("~/.cache/itm-agent")):
        try:
            os.makedirs(d, exist_ok=True)
            if os.access(d, os.W_OK):
                return os.path.join(d, "release-dates.json")
        except OSError:
            pass
    return None


def _rel_cache():
    if _rel["cache"] is None:
        _rel["path"] = _rel_path()
        try:
            with open(_rel["path"]) as f:
                _rel["cache"] = json.load(f)
        except Exception:
            _rel["cache"] = {}
    return _rel["cache"]


def _rel_save():
    if not _rel["path"]:
        return
    try:
        tmp = _rel["path"] + ".tmp"
        with open(tmp, "w") as f:
            json.dump(_rel["cache"], f)
        os.replace(tmp, _rel["path"])
    except OSError:
        pass


def _changelog_date(name, version):
    """Date of the newest changelog entry (= the candidate version). 0 = not available."""
    import email.utils
    import re
    if not re.match(r"^[A-Za-z0-9.+_-]+$", name):
        return 0
    out = sh("apt-get -qq changelog %s 2>/dev/null | head -n 5000" % name, 25)
    started = False
    for l in out.splitlines():
        if not started:
            # first entry header: "glibc (2.35-0ubuntu3.15) jammy-security; urgency=medium"
            started = bool(re.match(r"^\S+ \([^)]+\) .*;", l))
        elif l.startswith(" -- ") and "  " in l[4:]:
            try:
                return int(email.utils.parsedate_to_datetime(l[4:].split("  ", 1)[1].strip()).timestamp())
            except Exception:
                return 0
    return 0


def fetch_release_dates(items, budget):
    """Fill the cache for items without a known date; stops after `budget` seconds."""
    cache = _rel_cache()
    start, changed = time.time(), False
    for it in items:
        key = it["name"] + "=" + it["new"]
        # >0: release date; <=0: -(time of failed attempt), retried after a day
        if not os.path.exists("/usr/bin/apt-get") or key in cache and (cache[key] > 0 or start + cache[key] < 86400):
            continue
        if time.time() - start > budget:
            break
        cache[key] = _changelog_date(it["name"], it["new"]) or -int(time.time())
        changed = True
    if changed:
        live = {i["name"] + "=" + i["new"] for i in items}
        for k in [k for k in cache if k not in live and len(cache) > 2000]:
            del cache[k]
        _rel_save()


def _rel_worker(items):
    try:
        fetch_release_dates(items, 600)
    finally:
        _rel["busy"] = False


def with_release_dates(data, background=True):
    items = (data or {}).get("items") or []
    if not items or not os.path.exists("/usr/bin/apt"):
        return data
    cache = _rel_cache()
    now = time.time()
    if any(cache.get(i["name"] + "=" + i["new"], -now) <= 0 and now + cache.get(i["name"] + "=" + i["new"], -now) >= 86400
           or i["name"] + "=" + i["new"] not in cache for i in items):
        if background:
            if not _rel["busy"]:
                import threading
                _rel["busy"] = True
                threading.Thread(target=_rel_worker, args=(list(items),), daemon=True).start()
        else:
            fetch_release_dates(items, 15)  # one-shot SSH poll: small budget, continues next poll
    out = dict(data)
    res = []
    for i in items:
        key = i["name"] + "=" + i["new"]
        # key missing = not determined yet, None = no changelog available
        res.append(dict(i, released=cache[key] if cache[key] > 0 else None) if key in cache else dict(i))
    out["items"] = res
    return out


def _vkey(v):
    import re
    return [int(x) if x.isdigit() else x for x in re.split(r"(\d+)", v)]


def newer_kernel_installed():
    """True if a newer kernel of the running flavour is installed (e.g. Raspberry Pi OS has no reboot-required flag)."""
    running = platform.release()
    flavour = running.rsplit("-", 1)[-1]
    try:
        installed = [d for d in os.listdir("/lib/modules") if d.rsplit("-", 1)[-1] == flavour]
    except OSError:
        return False
    return bool(installed) and running in installed and max(installed, key=_vkey) != running


class Sampler:
    def __init__(self, background=True):
        self.background = background
        self.prev_cpu = cpu_times()
        self.prev_net = net_bytes()
        self.prev_t = time.time()

    def sample(self):
        idle, total = cpu_times()
        rx, tx = net_bytes()
        now = time.time()
        d_idle, d_total = idle - self.prev_cpu[0], total - self.prev_cpu[1]
        dt = max(now - self.prev_t, 0.001)
        cpu = round((1 - d_idle / d_total) * 100, 1) if d_total > 0 else 0.0
        net = {"rx": max(0, (rx - self.prev_net[0]) / dt), "tx": max(0, (tx - self.prev_net[1]) / dt)}
        self.prev_cpu, self.prev_net, self.prev_t = (idle, total), (rx, tx), now
        load = os.getloadavg()
        up = float(read("/proc/uptime", "0").split()[0])
        return {
            "agent_version": VERSION,
            "hostname": socket.gethostname(),
            "os": os_release(), "kernel": platform.release(), "arch": platform.machine(),
            "cpu_model": cpu_model(), "cpu_count": os.cpu_count(),
            "uptime": up, "cpu": cpu, "load": [round(x, 2) for x in load],
            "mem": meminfo(), "disks": disks(), "net": net, "temp": temperature(),
            "docker": docker(), "failed_units": failed_units(),
            "updates": with_release_dates(updates(), background=self.background),
            "ts": now,
        }


def once():
    s = Sampler(background=False)
    time.sleep(1)
    print(json.dumps(s.sample()))


def self_update(cfg, ctx, latest):
    """Replace this script with the server's version and restart (agent runs as root via systemd)."""
    url = cfg["url"].rstrip("/") + "/api/agent/script"
    req = urllib.request.Request(url, headers={"Authorization": "Bearer " + cfg["token"]})
    with urllib.request.urlopen(req, timeout=30, context=ctx) as r:
        code = r.read()
    if b"VERSION = " not in code or b"def loop(" not in code:
        raise RuntimeError("unerwarteter Inhalt")
    compile(code, "itm-agent.py", "exec")  # refuse anything that does not even parse
    path = os.path.abspath(__file__)
    tmp = path + ".new"
    with open(tmp, "wb") as f:
        f.write(code)
    os.chmod(tmp, 0o755)
    os.replace(tmp, path)
    sys.stderr.write("agent updated %s -> %s, restarting\n" % (VERSION, latest))
    os.execv(sys.executable, [sys.executable, path] + sys.argv[1:])


def loop(cfg_path):
    with open(cfg_path) as f:
        cfg = json.load(f)
    url = cfg["url"].rstrip("/") + "/api/agent/report"
    interval = int(cfg.get("interval", 10))
    ctx = None
    if url.startswith("https") and not cfg.get("verify_tls", True):
        ctx = ssl._create_unverified_context()
    s = Sampler()
    time.sleep(1)
    while True:
        start = time.time()
        try:
            body = json.dumps(s.sample()).encode()
            req = urllib.request.Request(url, data=body, method="POST", headers={
                "Content-Type": "application/json", "Authorization": "Bearer " + cfg["token"]})
            with urllib.request.urlopen(req, timeout=15, context=ctx) as r:
                resp = json.loads(r.read() or b"{}")
                interval = int(resp.get("interval", interval))
            latest = resp.get("agent_version")
            if latest and latest != VERSION and cfg.get("auto_update", True):
                self_update(cfg, ctx, latest)
        except Exception as e:
            sys.stderr.write("report failed: %s\n" % e)
        time.sleep(max(1, interval - (time.time() - start)))


if __name__ == "__main__":
    if "--once" in sys.argv:
        once()
    elif "--version" in sys.argv:
        print(VERSION)
    else:
        cfg = sys.argv[sys.argv.index("-c") + 1] if "-c" in sys.argv else "/etc/itm-agent.conf"
        loop(cfg)
