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

VERSION = "1.2.1"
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


def updates(max_age=3600):
    stamp = _pkg_stamp()
    if time.time() - _updates_cache["ts"] < max_age and stamp == _updates_cache["stamp"]:
        return _updates_cache["data"]
    _updates_cache["stamp"] = stamp
    data = {"count": None, "security": None, "packages": []}
    if os.path.exists("/usr/bin/apt"):
        out = sh("apt list --upgradable 2>/dev/null", 60)
        pk = [l.split("/")[0] for l in out.splitlines() if "/" in l and "Listing" not in l]
        data.update(count=len(pk), packages=pk[:200],
                    security=sum(1 for l in out.splitlines() if "-security" in l))
    elif os.path.exists("/usr/bin/dnf"):
        out = sh("dnf -q check-update 2>/dev/null", 120)
        pk = [l.split()[0] for l in out.splitlines() if l and not l.startswith(" ") and len(l.split()) >= 3]
        data.update(count=len(pk), packages=pk[:200])
    data["reboot_required"] = os.path.exists("/var/run/reboot-required") or newer_kernel_installed()
    _updates_cache.update(ts=time.time(), data=data)
    return data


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
    def __init__(self):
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
            "docker": docker(), "failed_units": failed_units(), "updates": updates(),
            "ts": now,
        }


def once():
    s = Sampler()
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
