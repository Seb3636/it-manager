#!/usr/bin/env python3
"""IT-Manager monitoring agent. Pure stdlib, Python >= 3.6.

  itm-agent.py --once              print one JSON snapshot and exit (used for agentless SSH polling)
  itm-agent.py -c /etc/itm-agent.conf   push snapshots to the IT-Manager server in a loop
"""
import json
import os
import platform
import re
import shutil
import socket
import ssl
import subprocess
import threading
import sys
import time
import uuid
import http.client
import urllib.request

VERSION = "1.15.0"
IDLE_TIMEOUT = 50  # seconds without any frame from the server -> reconnect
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


_IDENT = None


def identity():
    """Static hardware identity (DMI) and timezone – read once and cached."""
    global _IDENT
    if _IDENT is not None:
        return _IDENT
    bad = ("", "To be filled by O.E.M.", "Default string", "None", "System Serial Number", "Not Specified", "Unknown", "Not Applicable")

    def dmi(n):
        v = read("/sys/class/dmi/id/" + n).strip()
        return None if v in bad else v

    board = dmi("board_name")
    bvendor = dmi("board_vendor")
    if board and bvendor and bvendor not in board:
        board = f"{bvendor} {board}"
    bios = " ".join(x for x in (dmi("bios_version"), dmi("bios_date")) if x) or None
    tz = None
    try:
        rp = os.path.realpath("/etc/localtime")
        tz = rp.split("/zoneinfo/", 1)[1] if "/zoneinfo/" in rp else None
    except OSError:
        tz = None
    tz = tz or (read("/etc/timezone").strip() or None)
    _IDENT = {"manufacturer": dmi("sys_vendor"), "model": dmi("product_name"), "serial": dmi("product_serial"),
              "board": board, "bios": bios, "tz": tz}
    return _IDENT


def nics():
    """Physical network adapters with their assigned IPs (for switch-port correlation on the server)."""
    base = "/sys/class/net"
    try:
        names = sorted(os.listdir(base))
    except OSError:
        return []
    ips_by = {}
    gw_by = {}
    try:
        r = subprocess.run(["ip", "-o", "addr", "show"], stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                           timeout=5, universal_newlines=True)
        for line in (r.stdout or "").splitlines():
            p = line.split()
            if len(p) >= 4 and p[2] in ("inet", "inet6") and not p[3].startswith("fe80"):
                ips_by.setdefault(p[1], []).append(p[3].split("/")[0])
    except Exception:  # noqa: BLE001
        pass
    try:
        r = subprocess.run(["ip", "route", "show", "default"], stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                           timeout=5, universal_newlines=True)
        for line in (r.stdout or "").splitlines():
            p = line.split()
            if "via" in p and "dev" in p:
                gw_by[p[p.index("dev") + 1]] = p[p.index("via") + 1]
    except Exception:  # noqa: BLE001
        pass
    out = []
    for n in names:
        if n == "lo" or not os.path.exists(f"{base}/{n}/device"):  # only real/physical NICs
            continue
        mac = read(f"{base}/{n}/address").strip()
        if not mac or mac == "00:00:00:00:00:00":
            continue
        spd = None
        try:
            s = int(read(f"{base}/{n}/speed").strip())
            spd = s * 1000000 if s > 0 else None  # Mbit/s -> bit/s
        except (ValueError, OSError):
            spd = None
        out.append({"name": n, "desc": None, "mac": mac.lower(),
                    "up": read(f"{base}/{n}/operstate").strip() == "up", "speed": spd,
                    "ips": ips_by.get(n, []), "gateway": gw_by.get(n), "dhcp": None})
    return out


def pdisks():
    """Physical disks (model, serial, size, SSD/HDD, mount points) via lsblk."""
    if not shutil.which("lsblk"):
        return []
    try:
        r = subprocess.run(["lsblk", "-bJ", "-o", "NAME,TYPE,MODEL,SERIAL,SIZE,ROTA,TRAN,MOUNTPOINT"],
                           stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, timeout=8, universal_newlines=True)
        data = json.loads(r.stdout or "{}")
    except Exception:  # noqa: BLE001
        return []

    def mounts(node):
        m = [node["mountpoint"]] if node.get("mountpoint") else []
        for ch in node.get("children") or []:
            m += mounts(ch)
        return m

    out = []
    for d in data.get("blockdevices") or []:
        name = d.get("name") or ""
        if d.get("type") != "disk" or name.startswith(("loop", "ram", "sr", "zram", "fd")):
            continue
        rota = d.get("rota")
        media = "HDD" if rota in (True, 1, "1") else ("SSD" if rota in (False, 0, "0") else None)
        try:
            size = int(d.get("size"))
        except (TypeError, ValueError):
            size = None
        out.append({"name": "/dev/" + name, "model": (d.get("model") or "").strip() or None,
                    "serial": (d.get("serial") or "").strip() or None, "size": size, "media": media,
                    "bus": (d.get("tran") or "").upper() or None, "health": None, "status": None,
                    "partitions": len(d.get("children") or []), "mounts": [m for m in mounts(d) if m]})
    return out


NET_FS = {"cifs", "smbfs", "smb3", "nfs", "nfs4", "fuse.sshfs", "ncpfs", "afs", "9p", "glusterfs", "ceph", "fuse.rclone"}


def netdrives():
    """Mounted network drives/shares this host connects to (SMB/NFS/…)."""
    out = []
    for line in read("/proc/mounts").splitlines():
        p = line.split()
        if len(p) < 3 or p[2] not in NET_FS:
            continue
        out.append({"mount": p[1].replace("\\040", " "), "remote": p[0], "user": None, "fs": p[2]})
    return out


def shares():
    """Network shares this host offers (NFS exports and Samba shares)."""
    out = []
    for line in read("/etc/exports").splitlines():
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        path = line.split()[0]
        out.append({"name": path, "path": path, "desc": "NFS", "admin": False})
    conf = read("/etc/samba/smb.conf")
    if conf:
        section, spath = None, None
        for raw in conf.splitlines():
            line = raw.strip()
            if not line or line.startswith(("#", ";")):
                continue
            m = re.match(r"\[([^\]]+)\]", line)
            if m:
                if section and section.lower() not in ("global", "printers", "print$"):
                    out.append({"name": section, "path": spath, "desc": "Samba", "admin": False})
                section, spath = m.group(1).strip(), None
            elif section and "=" in line:
                k, v = (x.strip() for x in line.split("=", 1))
                if k.lower() == "path":
                    spath = v
        if section and section.lower() not in ("global", "printers", "print$"):
            out.append({"name": section, "path": spath, "desc": "Samba", "admin": False})
    return out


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


def _own_session():
    """logind session of this process (SSH polling runs in one), None when started by systemd."""
    for line in read("/proc/self/cgroup").splitlines():
        part = line.rsplit("/", 1)[-1]
        if part.startswith("session-") and part.endswith(".scope"):
            return part[8:-6]
    return None


def _sessions():
    res = {}
    base = "/run/systemd/sessions"
    try:
        names = os.listdir(base)
    except OSError:
        return res
    for n in names:
        if "." in n:
            continue
        kv = dict(l.split("=", 1) for l in read(os.path.join(base, n)).splitlines() if "=" in l and not l.startswith("#"))
        res[n] = kv
    return res


def logged_users():
    """Interactive logins (desktop, console, SSH) from logind, local sessions first. In SSH polling mode the
    IT-Manager's own connections (same remote host as the polling session) are left out."""
    sess = _sessions()
    own = _own_session()
    poller = (sess.get(own) or {}).get("REMOTE_HOST") if own else None
    users = {}
    for sid, s in sess.items():
        if sid == own or s.get("CLASS") != "user" or s.get("STATE") == "closing" or not s.get("USER"):
            continue
        if poller and s.get("REMOTE_HOST") == poller:
            continue
        remote = s.get("REMOTE") == "1"
        since = int(s.get("REALTIME") or 0) / 1e6 or None
        kind = s.get("TYPE") if s.get("TYPE") in ("x11", "wayland") else ("ssh" if s.get("SERVICE") == "sshd" else
                                                                          "remote" if remote else "console")
        u = users.setdefault(s["USER"], {"name": s["USER"], "since": since, "kind": kind, "from": s.get("REMOTE_HOST")})
        if since and (not u["since"] or since < u["since"]):
            u["since"] = since
        if kind in ("x11", "wayland") or (u["kind"] in ("ssh", "remote") and not remote):
            u["kind"], u["from"] = kind, s.get("REMOTE_HOST")
    local = ("x11", "wayland", "console")
    return sorted(users.values(), key=lambda u: (u["kind"] not in local, -(u["since"] or 0)))


# ------------------------------------------------------------------ GPUs: NVIDIA via nvidia-smi, AMD/Intel via sysfs
VIRTUAL_GPU_VENDORS = {"0x1af4", "0x1b36", "0x15ad", "0x1234", "0x1013", "0x1414", "0x80ee"}  # virtio, QXL, VMware, bochs, cirrus, Hyper-V, VirtualBox
GPU_VENDORS = {"0x10de": "NVIDIA", "0x1002": "AMD", "0x8086": "Intel"}
_gpu_names = {"ts": 0, "data": {}}


def _gpu_name_map():
    """PCI slot -> readable name from lspci (cached for an hour)."""
    import re
    if time.time() - _gpu_names["ts"] < 3600:
        return _gpu_names["data"]
    names = {}
    for line in sh("lspci -mm -D 2>/dev/null", timeout=10).splitlines():
        f = re.findall(r'"([^"]*)"', line)
        if len(f) >= 3 and any(x in f[0] for x in ("VGA", "3D", "Display")):
            vendor = "NVIDIA" if "NVIDIA" in f[1] else "AMD" if ("AMD" in f[1] or "ATI" in f[1]) else "Intel" if "Intel" in f[1] else f[1]
            m = re.search(r"\[([^\]]+)\]", f[2])
            names[line.split()[0]] = "%s %s" % (vendor, m.group(1) if m else f[2])
    _gpu_names.update(ts=time.time(), data=names)
    return names


def _num(x):
    try:
        return float(x)
    except (TypeError, ValueError):
        return None


def _intel_gpu_busy():
    """Intel iGPUs expose no gpu_busy_percent in sysfs. If intel_gpu_top (intel-gpu-tools) is installed,
    sample it briefly for the busiest engine. Best effort: degrades to None on any issue."""
    import re
    if not sh("command -v intel_gpu_top", timeout=5).strip():
        return None
    try:
        out = sh("timeout 2 intel_gpu_top -J -s 400 2>/dev/null", timeout=4)
        chunk = out.rsplit('"engines"', 1)[-1]  # engines block of the most recent sample
        vals = [float(x) for x in re.findall(r'"busy"\s*:\s*([\d.]+)', chunk)]
        return round(max(vals), 1) if vals else None
    except Exception:  # noqa: BLE001
        return None


def _ensure_intel_gpu_tools():
    """Make intel-gpu-tools part of the agent: install it (background, non-blocking) so the Intel iGPU
    utilisation can be sampled. Linux + root only, at most once a week, degrades silently on any issue."""
    import subprocess
    try:
        if os.geteuid() != 0:
            return
        stamp = "/var/cache/itm-agent/igt.try"
        if os.path.exists(stamp) and time.time() - os.path.getmtime(stamp) < 7 * 86400:
            return
        os.makedirs("/var/cache/itm-agent", exist_ok=True)
        open(stamp, "w").close()  # mark the attempt first, so a failing install isn't retried every poll
        if os.path.exists("/usr/bin/apt-get"):
            cmd = "DEBIAN_FRONTEND=noninteractive apt-get install -y --no-install-recommends intel-gpu-tools"
        elif sh("command -v dnf", timeout=5).strip():
            cmd = "dnf install -y intel-gpu-tools"
        elif sh("command -v pacman", timeout=5).strip():
            cmd = "pacman -S --noconfirm intel-gpu-tools"
        else:
            return
        # fire and forget – the install must not block the snapshot; the value appears on a later poll
        subprocess.Popen(cmd + " >/dev/null 2>&1", shell=True, stdin=subprocess.DEVNULL, start_new_session=True)
    except Exception:  # noqa: BLE001
        pass


def gpus():
    import glob
    out = []
    if os.path.exists("/usr/bin/nvidia-smi") or sh("command -v nvidia-smi", timeout=5).strip():
        q = "nvidia-smi --query-gpu=name,utilization.gpu,memory.used,memory.total,temperature.gpu --format=csv,noheader,nounits"
        for line in sh(q + " 2>/dev/null", timeout=10).splitlines():
            f = [x.strip() for x in line.split(",")]
            if len(f) >= 5 and f[0]:
                used, total = _num(f[2]), _num(f[3])
                out.append({"name": f[0] if f[0].startswith("NVIDIA") else "NVIDIA " + f[0], "vendor": "NVIDIA", "util": _num(f[1]),
                            "mem_used": used * 1048576 if used is not None else None,
                            "mem_total": total * 1048576 if total is not None else None, "temp": _num(f[4])})
    have_nvidia = bool(out)
    for card in sorted(glob.glob("/sys/class/drm/card[0-9]*")):
        if "-" in os.path.basename(card):
            continue  # connectors (card0-HDMI-A-1)
        dev = card + "/device"
        vendor = read(dev + "/vendor").strip()
        if not vendor or vendor in VIRTUAL_GPU_VENDORS or (vendor == "0x10de" and have_nvidia):
            continue
        slot = os.path.basename(os.path.realpath(dev))
        g = {"name": _gpu_name_map().get(slot) or "%s GPU" % GPU_VENDORS.get(vendor, ""), "vendor": GPU_VENDORS.get(vendor, vendor),
             "util": _num(read(dev + "/gpu_busy_percent").strip()), "mem_used": _num(read(dev + "/mem_info_vram_used").strip()),
             "mem_total": _num(read(dev + "/mem_info_vram_total").strip()), "temp": None}
        for t in glob.glob(dev + "/hwmon/hwmon*/temp1_input"):
            v = _num(read(t).strip())
            if v:
                g["temp"] = v / 1000
                break
        if g["util"] is None and GPU_VENDORS.get(vendor) == "Intel":
            g["util"] = _intel_gpu_busy()
            if g["util"] is None:
                _ensure_intel_gpu_tools()  # not installed yet → install in the background for the next poll
        out.append(g)
    return out


_last_cache = {"ts": 0, "data": None}


def last_user(skip_host=None):
    """Most recent login from wtmp ('last'), only asked when nobody is logged in; cached 5 minutes."""
    import re
    from datetime import datetime
    if time.time() - _last_cache["ts"] < 300:
        return _last_cache["data"]
    res = None
    for line in sh("export LANG=C; last -w --time-format iso -n 30 2>/dev/null || wtmpdb last -w --time-format iso -n 30 2>/dev/null", timeout=10).splitlines():
        f = line.split()
        if not f or f[0] in ("reboot", "shutdown", "wtmp", "wtmpdb", "runlevel") or (skip_host and skip_host in f[1:3]):
            continue
        # login, and logout if the session has ended: the last stamp is the most recent moment
        stamps = re.findall(r"(\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d)([+-]\d\d):?(\d\d)", line)
        ts = None
        if stamps:
            try:
                ts = datetime.strptime("".join(stamps[-1]), "%Y-%m-%dT%H:%M:%S%z").timestamp()
            except ValueError:
                pass
        res = {"name": f[0], "ts": ts}
        break
    _last_cache.update(ts=time.time(), data=res)
    return res


def users_info():
    users = logged_users()
    if users:
        return users, None
    own = _own_session()
    return users, last_user((_sessions().get(own) or {}).get("REMOTE_HOST") if own else None)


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
        users, last = users_info()
        return {
            "agent_version": VERSION,
            "hostname": socket.gethostname(),
            "os": os_release(), "kernel": platform.release(), "arch": platform.machine(),
            "cpu_model": cpu_model(), "cpu_count": os.cpu_count(),
            "uptime": up, "cpu": cpu, "load": [round(x, 2) for x in load],
            "mem": meminfo(), "disks": disks(), "net": net, "temp": temperature(),
            "docker": docker(), "failed_units": failed_units(),
            "users": users, "last_user": last, "gpus": gpus(),
            "updates": with_release_dates(updates(), background=self.background),
            "nics": nics(),
            "pdisks": pdisks(),
            "netdrives": netdrives(),
            "shares": shares(),
            **identity(),
            "ts": now,
        }


def once():
    s = Sampler(background=False)
    time.sleep(1)
    print(json.dumps(s.sample()))


# ------------------------------------------------------------------ transport (HTTPS with optional pin, WebSocket channel)
def _ssl_ctx(cfg):
    if not cfg.get("url", "").startswith("https"):
        return None
    if cfg.get("verify_tls", True):
        return ssl.create_default_context()
    return ssl._create_unverified_context()  # self-signed: protected by the certificate pin instead


def _check_pin(cfg, sock):
    """verify_tls=False (self-signed): pin the server certificate seen at enrollment (TOFU)."""
    if not isinstance(sock, ssl.SSLSocket) or cfg.get("verify_tls", True):
        return
    import hashlib
    fp = hashlib.sha256(sock.getpeercert(True)).hexdigest()
    if cfg.get("pin") and cfg["pin"] != fp:
        raise ssl.SSLError("Server-Zertifikat stimmt nicht mit dem gespeicherten Fingerabdruck überein")
    cfg["pin"] = fp


def https(cfg, method, path, body=None, headers=None, timeout=20):
    """Small HTTP(S) client with certificate pinning; returns (status, bytes)."""
    from urllib.parse import urlparse
    u = urlparse(cfg["url"].rstrip("/") + path)
    if u.scheme == "https":
        conn = http.client.HTTPSConnection(u.hostname, u.port or 443, timeout=timeout, context=_ssl_ctx(cfg))
    else:
        conn = http.client.HTTPConnection(u.hostname, u.port or 80, timeout=timeout)
    try:
        conn.connect()
        _check_pin(cfg, conn.sock)
        h = {"User-Agent": "itm-agent/" + VERSION}
        if body is not None:
            h["Content-Type"] = "application/json"
        h.update(headers or {})
        conn.request(method, u.path + ("?" + u.query if u.query else ""), body=body, headers=h)
        r = conn.getresponse()
        return r.status, r.read()
    finally:
        conn.close()


class WS:
    """Minimal RFC 6455 client (stdlib only)."""

    def __init__(self, cfg, path, headers):
        import base64
        from urllib.parse import urlparse
        u = urlparse(cfg["url"].rstrip("/") + path)
        port = u.port or (443 if u.scheme == "https" else 80)
        raw = socket.create_connection((u.hostname, port), timeout=20)
        if u.scheme == "https":
            raw = _ssl_ctx(cfg).wrap_socket(raw, server_hostname=u.hostname)
            _check_pin(cfg, raw)
        self.sock = raw
        self.lock = threading.Lock()
        key = base64.b64encode(os.urandom(16)).decode()
        req = ["GET %s HTTP/1.1" % (u.path or "/"), "Host: %s:%d" % (u.hostname, port), "Upgrade: websocket",
               "Connection: Upgrade", "Sec-WebSocket-Key: " + key, "Sec-WebSocket-Version: 13",
               "User-Agent: itm-agent/" + VERSION] + ["%s: %s" % kv for kv in headers.items()]
        self.sock.sendall(("\r\n".join(req) + "\r\n\r\n").encode())
        buf = b""
        while b"\r\n\r\n" not in buf:
            chunk = self.sock.recv(4096)
            if not chunk:
                raise ConnectionError("Verbindung beim Handshake geschlossen")
            buf += chunk
        head, self.rest = buf.split(b"\r\n\r\n", 1)
        status = head.split(b"\r\n")[0]
        if b" 101 " not in status + b" ":
            raise ConnectionError("WebSocket abgelehnt: " + status.decode(errors="replace"))
        # the server sends WebSocket pings (20 s) and keepalive messages (30 s): silence means the connection is dead
        # (e.g. after an IP change no FIN/RST ever arrives) – time out and reconnect instead of waiting forever
        self.sock.settimeout(IDLE_TIMEOUT)
        try:
            self.sock.setsockopt(socket.SOL_SOCKET, socket.SO_KEEPALIVE, 1)
            for opt, val in (("TCP_KEEPIDLE", 30), ("TCP_KEEPINTVL", 10), ("TCP_KEEPCNT", 3)):
                if hasattr(socket, opt):
                    self.sock.setsockopt(socket.IPPROTO_TCP, getattr(socket, opt), val)
        except OSError:
            pass

    def _read(self, n):
        out = self.rest[:n]
        self.rest = self.rest[n:]
        while len(out) < n:
            try:
                chunk = self.sock.recv(max(65536, n - len(out)))
            except socket.timeout:
                raise ConnectionError("keine Daten vom Server seit %d s – Verbindung tot, neu verbinden" % IDLE_TIMEOUT)
            if not chunk:
                raise ConnectionError("Verbindung geschlossen")
            out += chunk
        if len(out) > n:
            self.rest = out[n:] + self.rest
            out = out[:n]
        return out

    def send(self, text, opcode=1):
        import struct
        data = text.encode() if isinstance(text, str) else text
        head = bytearray([0x80 | opcode])
        n = len(data)
        if n < 126:
            head.append(0x80 | n)
        elif n < 65536:
            head.append(0x80 | 126)
            head += struct.pack(">H", n)
        else:
            head.append(0x80 | 127)
            head += struct.pack(">Q", n)
        mask = os.urandom(4)
        head += mask
        masked = bytes(b ^ mask[i % 4] for i, b in enumerate(data)) if n < 4096 else _mask(data, mask)
        with self.lock:
            self.sock.sendall(bytes(head) + masked)

    def recv(self):
        """Next text message (handles ping/pong/close/fragments); raises ConnectionError on close."""
        import struct
        parts = []
        while True:
            b1, b2 = self._read(2)
            op, n = b1 & 0x0F, b2 & 0x7F
            if n == 126:
                n = struct.unpack(">H", self._read(2))[0]
            elif n == 127:
                n = struct.unpack(">Q", self._read(8))[0]
            mask = self._read(4) if b2 & 0x80 else None
            data = self._read(n) if n else b""
            if mask:
                data = _mask(data, mask)
            if op == 8:
                raise ConnectionError("vom Server geschlossen")
            if op == 9:
                self.send(data, opcode=10)
                continue
            if op == 10:
                continue
            parts.append(data)
            if b1 & 0x80:
                return b"".join(parts).decode("utf-8", "replace")

    def close(self):
        try:
            self.send(b"", opcode=8)
        except Exception:
            pass
        try:
            self.sock.close()
        except Exception:
            pass


def _mask(data, mask):
    n = len(data)
    m = int.from_bytes((mask * (n // 4 + 1))[:n], "big")
    return (int.from_bytes(data, "big") ^ m).to_bytes(n, "big")


# ------------------------------------------------------------------ remote execution over the channel
class Remote:
    """Processes started by the server: plain (pipes) or interactive (pty, for the web terminal)."""

    def __init__(self, ws, allow):
        self.ws, self.allow, self.procs, self.socks = ws, allow, {}, {}

    def send(self, **msg):
        self.ws.send(json.dumps(msg))

    def handle(self, m):
        t, pid = m.get("t"), m.get("id")
        if t in ("spawn", "write") and not self.allow:
            self.send(t="exit" if t == "spawn" else "res", id=pid, code=126, ok=False,
                      error="Befehle sind auf diesem Host deaktiviert (Nur-Monitoring)")
            return
        if t in ("tcp_open", "udp", "ping"):  # network probe for devices in this host's network
            threading.Thread(target=getattr(self, "net_" + t), args=(m,), daemon=True).start()
            return
        if t == "tcp_data" and pid in self.socks:
            import base64
            try:
                self.socks[pid].sendall(base64.b64decode(m.get("d", "")))
            except OSError:
                self.close_sock(pid)
            return
        if t == "tcp_close":
            self.close_sock(pid, notify=False)
            return
        if t == "spawn":
            self.spawn(m)  # registers the process before the next message (stdin/eof) is handled
        elif t == "write":
            threading.Thread(target=self.write, args=(m,), daemon=True).start()
        elif pid in self.procs:
            p = self.procs[pid]
            try:
                if t == "stdin":
                    import base64
                    p.stdin(base64.b64decode(m["d"]))
                elif t == "eof":
                    p.eof()
                elif t == "resize":
                    p.resize(int(m.get("cols", 80)), int(m.get("rows", 24)))
                elif t == "kill":
                    p.kill()
            except Exception as e:
                sys.stderr.write("process %s: %s\n" % (pid, e))

    # ---- network probe (TCP relay, UDP request/response, ICMP ping)
    def net_tcp_open(self, m):
        import base64
        pid = m["id"]
        try:
            sock = socket.create_connection((m["host"], int(m["port"])), timeout=10)
            sock.settimeout(None)
        except Exception as e:
            self.send(t="res", id=pid, ok=False, error=str(e))
            return
        self.socks[pid] = sock
        self.send(t="res", id=pid, ok=True)
        try:
            while True:
                data = sock.recv(65536)
                if not data:
                    break
                self.send(t="tcp_data", id=pid, d=base64.b64encode(data).decode())
        except Exception:
            pass
        self.close_sock(pid)

    def close_sock(self, pid, notify=True):
        sock = self.socks.pop(pid, None)
        if sock:
            try:
                sock.close()
            except OSError:
                pass
            if notify:
                try:
                    self.send(t="tcp_close", id=pid)
                except Exception:
                    pass

    def net_udp(self, m):
        import base64
        replies = []
        try:
            info = socket.getaddrinfo(m["host"], int(m["port"]), 0, socket.SOCK_DGRAM)[0]
            s = socket.socket(info[0], socket.SOCK_DGRAM)
            s.settimeout(float(m.get("timeout", 3)))
            s.sendto(base64.b64decode(m["d"]), info[4])
            try:
                replies.append(s.recv(65535))
                s.settimeout(0.05)
                while True:
                    replies.append(s.recv(65535))
            except socket.timeout:
                pass
            s.close()
            self.send(t="res", id=m["id"], ok=True, replies=[base64.b64encode(r).decode() for r in replies])
        except Exception as e:
            self.send(t="res", id=m["id"], ok=False, error=str(e))

    def net_ping(self, m):
        try:
            self.send(t="res", id=m["id"], ok=True, **icmp_ping(m["host"], int(m.get("count", 4)), float(m.get("timeout", 1.5))))
        except Exception as e:
            self.send(t="res", id=m["id"], ok=False, error=str(e))

    def write(self, m):
        import base64
        try:
            path = m["path"]
            d = os.path.dirname(path)
            if d:
                os.makedirs(d, exist_ok=True)
            tmp = path + ".itm-tmp"
            with open(tmp, "wb") as f:
                f.write(base64.b64decode(m.get("d", "")))
            if m.get("mode") is not None:
                os.chmod(tmp, int(m["mode"]))
            os.replace(tmp, path)
            self.send(t="res", id=m["id"], ok=True)
        except Exception as e:
            self.send(t="res", id=m["id"], ok=False, error=str(e))

    def spawn(self, m):
        import base64
        pid = m["id"]
        try:
            p = (PtyProc if m.get("pty") else PipeProc)(m)
        except Exception as e:
            self.send(t="out", id=pid, s="e", d=base64.b64encode(("start failed: %s\n" % e).encode()).decode())
            self.send(t="exit", id=pid, code=127)
            return
        self.procs[pid] = p
        threading.Thread(target=self._run, args=(pid, p), daemon=True).start()

    def _run(self, pid, p):
        import base64
        def emit(stream, data):
            try:
                self.send(t="out", id=pid, s=stream, d=base64.b64encode(data).decode())
            except Exception:
                pass  # channel gone – the process is killed by kill_all()
        try:
            code = p.run(emit)
        finally:
            self.procs.pop(pid, None)
        try:
            self.send(t="exit", id=pid, code=code)
        except Exception:
            pass

    def kill_all(self):
        for pid in list(self.socks):
            self.close_sock(pid, notify=False)
        for p in list(self.procs.values()):
            try:
                p.kill()
            except Exception:
                pass


def icmp_ping(host, count=4, timeout=1.5):
    """ICMP echo (agent runs as root: raw socket; otherwise unprivileged ping socket)."""
    import struct
    addr = socket.getaddrinfo(host, None, socket.AF_INET)[0][4][0]
    try:
        s = socket.socket(socket.AF_INET, socket.SOCK_RAW, socket.IPPROTO_ICMP)
        raw = True
    except PermissionError:
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM, socket.IPPROTO_ICMP)
        raw = False
    ident = os.getpid() & 0xFFFF
    rtts = []

    def csum(b):
        if len(b) % 2:
            b += b"\0"
        t = sum(struct.unpack("!%dH" % (len(b) // 2), b))
        t = (t >> 16) + (t & 0xFFFF)
        t += t >> 16
        return ~t & 0xFFFF
    try:
        for seq in range(1, count + 1):
            payload = struct.pack("!d", time.time()) + b"itm-probe"
            hdr = struct.pack("!BBHHH", 8, 0, 0, ident, seq)
            pkt = struct.pack("!BBHHH", 8, 0, csum(hdr + payload), ident, seq) + payload
            start = time.time()
            s.sendto(pkt, (addr, 0))
            deadline = start + timeout
            while True:
                left = deadline - time.time()
                if left <= 0:
                    break
                s.settimeout(left)
                try:
                    data = s.recv(2048)
                except socket.timeout:
                    break
                icmp = data[(data[0] & 0x0F) * 4:] if raw else data
                typ, _, _, rid, rseq = struct.unpack("!BBHHH", icmp[:8])
                if typ == 0 and rseq == seq and (not raw or rid == ident):
                    rtts.append((time.time() - start) * 1000)
                    break
            if seq < count:
                time.sleep(0.2)
    finally:
        s.close()
    n = len(rtts)
    return {"address": addr, "sent": count, "received": n, "loss": round((count - n) / count * 100, 1),
            "rtt_min": round(min(rtts), 2) if rtts else None, "rtt_avg": round(sum(rtts) / n, 2) if rtts else None,
            "rtt_max": round(max(rtts), 2) if rtts else None}


class PipeProc:
    def __init__(self, m):
        self.p = subprocess.Popen(["/bin/sh", "-c", m["cmd"]], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                  stderr=subprocess.STDOUT if m.get("merge") else subprocess.PIPE, start_new_session=True)

    def run(self, emit):
        readers = []
        for stream, f in (("o", self.p.stdout), ("e", self.p.stderr)):
            if f is None:
                continue
            def pump(stream=stream, f=f):
                fd = f.fileno()
                while True:
                    data = os.read(fd, 65536)
                    if not data:
                        break
                    emit(stream, data)
            th = threading.Thread(target=pump, daemon=True)
            th.start()
            readers.append(th)
        for th in readers:
            th.join()
        return self.p.wait()

    def stdin(self, data):
        self.p.stdin.write(data)
        self.p.stdin.flush()

    def eof(self):
        self.p.stdin.close()

    def resize(self, cols, rows):
        pass

    def kill(self):
        import signal
        try:
            os.killpg(self.p.pid, signal.SIGTERM)
        except OSError:
            return
        def hard():
            time.sleep(5)
            try:
                os.killpg(self.p.pid, signal.SIGKILL)
            except OSError:
                pass
        threading.Thread(target=hard, daemon=True).start()


class PtyProc:
    def __init__(self, m):
        import pty
        cmd = m.get("cmd")   # set = run this command in the pty (e.g. docker exec), else a login shell
        self.pid, self.fd = pty.fork()
        if self.pid == 0:
            os.environ["TERM"] = m.get("term") or "xterm-256color"
            try:
                os.setpriority(os.PRIO_PROCESS, 0, 0)  # the agent itself runs with Nice=10
            except (AttributeError, OSError):
                pass
            os.chdir(os.path.expanduser("~"))
            if cmd:
                os.execvp("/bin/sh", ["/bin/sh", "-c", cmd])
            else:
                shell = os.environ.get("SHELL") or ("/bin/bash" if os.path.exists("/bin/bash") else "/bin/sh")
                os.execvp(shell, [shell, "-l"])
        self.resize(int(m.get("cols", 120)), int(m.get("rows", 32)))

    def run(self, emit):
        while True:
            try:
                data = os.read(self.fd, 65536)
            except OSError:
                break
            if not data:
                break
            emit("o", data)
        _, status = os.waitpid(self.pid, 0)
        os.close(self.fd)
        return os.WEXITSTATUS(status) if os.WIFEXITED(status) else -1

    def stdin(self, data):
        os.write(self.fd, data)

    def eof(self):
        os.write(self.fd, b"\x04")

    def resize(self, cols, rows):
        import fcntl
        import struct
        import termios
        fcntl.ioctl(self.fd, termios.TIOCSWINSZ, struct.pack("HHHH", rows, cols, 0, 0))

    def kill(self):
        import signal
        try:
            os.kill(self.pid, signal.SIGHUP)
        except OSError:
            pass


# ------------------------------------------------------------------ main loop
def self_update(cfg, latest):
    """Replace this script with the server's version and restart (agent runs as root via systemd)."""
    status, code = https(cfg, "GET", "/api/agent/script", headers={"Authorization": "Bearer " + cfg["token"]}, timeout=30)
    if status != 200 or b"VERSION = " not in code or b"def loop(" not in code:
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


def save_cfg(cfg_path, cfg):
    tmp = cfg_path + ".tmp"
    old = os.umask(0o077)
    try:
        with open(tmp, "w") as f:
            json.dump(cfg, f)
        os.replace(tmp, cfg_path)
    finally:
        os.umask(old)


class Channel(threading.Thread):
    """Persistent outbound WebSocket to the server: reports + commands. Reconnects with backoff."""

    def __init__(self, cfg, cfg_path):
        super().__init__(daemon=True)
        self.cfg, self.cfg_path, self.ws, self.remote = cfg, cfg_path, None, None
        self.interval, self.latest = int(cfg.get("interval", 10)), None
        self.connected = threading.Event()
        self.triggers = None  # TriggerManager, set in loop()

    def send_report(self, snap):
        ws = self.ws
        if not ws or not self.connected.is_set():
            return False
        try:
            ws.send(json.dumps({"t": "report", "data": snap}))
            return True
        except Exception:
            self.connected.clear()
            return False

    def send_event(self, check_id, severity, title, detail, source):
        """Report a trigger firing over the channel; returns True if it went out."""
        ws = self.ws
        if not ws or not self.connected.is_set():
            return False
        try:
            ws.send(json.dumps({"t": "event", "check_id": check_id, "severity": severity,
                                "title": title, "detail": detail, "source": source}))
            return True
        except Exception:
            self.connected.clear()
            return False

    def send_notice_ack(self, nid, state, user=None):
        """Tell the server a user notice was shown / acknowledged."""
        ws = self.ws
        if not ws or not self.connected.is_set():
            return False
        try:
            ws.send(json.dumps({"t": "notice_ack", "id": nid, "state": state, "user": user or ""}))
            return True
        except Exception:
            self.connected.clear()
            return False

    def run(self):
        delay = 2
        while True:
            pin_before = self.cfg.get("pin")
            try:
                self.ws = WS(self.cfg, "/api/agent/ws", {"Authorization": "Bearer " + self.cfg["token"]})
                if self.cfg.get("pin") != pin_before:
                    save_cfg(self.cfg_path, self.cfg)
                self.remote = Remote(self.ws, self.cfg.get("allow_commands", True))
                self.ws.send(json.dumps({"t": "hello", "version": VERSION, "platform": "linux",
                                         "allow_commands": self.cfg.get("allow_commands", True)}))
                self.connected.set()
                if delay > 2:
                    sys.stderr.write("channel: wieder verbunden\n")
                delay = 2
                while True:
                    m = json.loads(self.ws.recv())
                    if m.get("t") == "welcome":
                        self.interval = int(m.get("interval", self.interval))
                        self.latest = m.get("agent_version")
                    elif m.get("t") == "triggers_changed":
                        if self.triggers:
                            self.triggers.refresh()
                    elif m.get("t") == "notice":
                        notice_show(self, m)
                    elif m.get("t") == "help_config":
                        with _help_lock:
                            _help_cfg[0] = {k: v for k, v in m.items() if k != "t"}
                    elif m.get("t") in ("event_ack", "keepalive"):
                        pass
                    else:
                        self.remote.handle(m)
            except Exception as e:
                sys.stderr.write("channel: %s\n" % e)
            self.connected.clear()
            if self.remote:
                self.remote.kill_all()
            if self.ws:
                self.ws.close()
            time.sleep(delay)
            delay = min(delay * 2, 60)


# ------------------------------------------------------------------ user notices (dialog in the graphical session)
_notice_seen = set()
_notice_done = set()
_notice_lock = threading.Lock()


def notice_show(channel, m):
    """A message the admin pushed; show it to a graphical user as a dialog that must be acknowledged (best effort –
    headless servers simply have nowhere to show it and the notice stays open on the server)."""
    try:
        nid = int(m.get("id"))
    except (TypeError, ValueError):
        return
    with _notice_lock:
        if nid in _notice_done or nid in _notice_seen:
            return
        _notice_seen.add(nid)
    t = threading.Thread(target=_notice_worker, args=(channel, nid, (m.get("title") or "Mitteilung"),
                                                       (m.get("body") or ""), (m.get("severity") or "info")), daemon=True)
    t.start()


def _gui_sessions():
    """[(user, uid, display)] for active graphical login sessions (x11/wayland)."""
    out = []
    try:
        res = subprocess.run(["loginctl", "list-sessions", "--no-legend"], capture_output=True, text=True, timeout=5)
        for line in res.stdout.splitlines():
            parts = line.split()
            if not parts:
                continue
            info = subprocess.run(["loginctl", "show-session", parts[0], "-p", "Name", "-p", "Type",
                                   "-p", "Active", "-p", "Display", "-p", "User"],
                                  capture_output=True, text=True, timeout=5).stdout
            d = dict(x.split("=", 1) for x in info.splitlines() if "=" in x)
            if d.get("Active") != "yes" or d.get("Type") not in ("x11", "wayland"):
                continue
            user, uid, disp = d.get("Name"), d.get("User"), d.get("Display") or ":0"
            if user and uid:
                out.append((user, uid, disp))
    except Exception:
        pass
    return out


def _notice_worker(channel, nid, title, body, sev):
    tool = shutil.which("zenity") or shutil.which("kdialog")
    for _ in range(17280):  # ~24 h at 5 s
        sess = _gui_sessions()
        if tool and sess:
            user, uid, disp = sess[0]
            channel.send_notice_ack(nid, "shown", user)
            env = ["DISPLAY=%s" % disp, "DBUS_SESSION_BUS_ADDRESS=unix:path=/run/user/%s/bus" % uid]
            if tool.endswith("zenity"):
                kind = "--error" if sev == "crit" else ("--warning" if sev == "warn" else "--info")
                cmd = ["sudo", "-u", user, "env"] + env + [tool, kind, "--no-markup", "--title", title,
                                                           "--text", (body or title)]
            else:  # kdialog
                cmd = ["sudo", "-u", user, "env"] + env + [tool, "--title", title, "--msgbox",
                                                           (title + "\n\n" + body) if body else title]
            try:
                r = subprocess.run(cmd, timeout=86400)
                if r.returncode == 0:
                    with _notice_lock:
                        _notice_done.add(nid)
                    channel.send_notice_ack(nid, "acked", user)
                    return
            except Exception:
                pass
        time.sleep(5)


# ------------------------------------------------------------------ trigger checks (client-side, event-driven)
def _trig_decode(v):
    return (v or "").replace("%09", "\t").replace("%0A", "\n").replace("%0D", "\r").replace("%25", "%")


def _parse_triggers(text):
    out = []
    for line in (text or "").splitlines():
        if not line.strip():
            continue
        d = {}
        for part in line.split("\t"):
            k, _, v = part.partition("=")
            d[k] = _trig_decode(v)
        if d.get("id"):
            out.append(d)
    return out


class _Matcher:
    """Optional text filter for a trigger (substring or regex over the event text)."""

    def __init__(self, t):
        self.needle = t.get("match") or ""
        self.rx = None
        if self.needle and t.get("mode") == "re":
            try:
                self.rx = re.compile(self.needle)
            except re.error:
                self.rx = None

    def ok(self, text):
        if not self.needle:
            return True
        return bool(self.rx.search(text)) if self.rx else (self.needle.lower() in (text or "").lower())


class TriggerWatcher(threading.Thread):
    """Watches one source on this client and reports matching events through the channel."""

    def __init__(self, mgr, t):
        super().__init__(daemon=True)
        self.mgr, self.t = mgr, t
        self.cid = int(t["id"])
        self.name = t.get("name") or "Trigger"
        self.src = t.get("src")
        self.sev = "crit" if t.get("sev") == "crit" else "warn"
        self.cooldown = int(t.get("cooldown") or 0)
        self.match = _Matcher(t)
        self.stop = threading.Event()
        self._last = {}
        self.proc = None

    def fire(self, title, detail=""):
        title = (title or self.name).strip()[:300] or self.name
        now = time.time()
        if self.cooldown > 0 and now - self._last.get(title, 0) < self.cooldown:
            return
        self._last[title] = now
        if len(self._last) > 500:
            self._last = {k: v for k, v in self._last.items() if now - v < max(self.cooldown, 3600)}
        self.mgr.channel.send_event(self.cid, self.sev, f"{self.name}: {title}" if title != self.name else title,
                                    (detail or "")[:4000] or None, self.src)

    def run(self):
        try:
            if self.src == "journal":
                self._run_journal()
            elif self.src == "logfile":
                self._run_logfile()
        except Exception as e:  # noqa: BLE001
            sys.stderr.write("trigger %s: %s\n" % (self.cid, e))

    def _run_journal(self):
        while not self.stop.is_set():
            cmd = ["journalctl", "-f", "-n", "0", "-o", "json", "--no-pager"]
            if self.t.get("unit"):
                cmd += ["-u", self.t["unit"]]
            pr = self.t.get("priority")
            if pr not in (None, ""):
                cmd += ["-p", str(pr)]
            try:
                self.proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, bufsize=1,
                                             universal_newlines=True)
            except FileNotFoundError:
                sys.stderr.write("trigger %s: journalctl nicht verfügbar\n" % self.cid)
                return
            for line in self.proc.stdout:
                if self.stop.is_set():
                    break
                try:
                    j = json.loads(line)
                except ValueError:
                    continue
                msg = j.get("MESSAGE")
                if isinstance(msg, list):  # binary payload: list of byte values
                    try:
                        msg = bytes(msg).decode("utf-8", "replace")
                    except Exception:  # noqa: BLE001
                        msg = ""
                msg = msg or ""
                if not self.match.ok(msg):
                    continue
                who = j.get("_SYSTEMD_UNIT") or j.get("SYSLOG_IDENTIFIER") or j.get("_COMM") or ""
                self.fire(msg.splitlines()[0][:200] if msg else (who or "Journal-Ereignis"),
                          (f"Dienst: {who}\n" if who else "") + msg)
            try:
                self.proc.terminate()
            except Exception:  # noqa: BLE001
                pass
            if not self.stop.is_set():
                self.stop.wait(3)  # journalctl ended unexpectedly – restart with backoff

    def _run_logfile(self):
        path = self.t.get("path")
        if not path:
            return
        pos, inode = None, None
        while not self.stop.is_set():
            try:
                st = os.stat(path)
                if inode != st.st_ino or (pos is not None and st.st_size < pos):
                    inode, pos = st.st_ino, 0  # new or truncated file: read from the start
                with open(path, "r", errors="replace") as f:
                    if pos is None:
                        f.seek(0, os.SEEK_END)  # first run: only new lines from now on
                        pos = f.tell()
                    else:
                        f.seek(pos)
                    for line in f:
                        if not line.endswith("\n"):
                            break  # partial line – wait for the rest
                        pos = f.tell()
                        line = line.rstrip("\r\n")
                        if line and self.match.ok(line):
                            self.fire(line[:200], line)
            except FileNotFoundError:
                pos, inode = None, None
            except Exception as e:  # noqa: BLE001
                sys.stderr.write("trigger %s (logfile): %s\n" % (self.cid, e))
            self.stop.wait(1.5)

    def shutdown(self):
        self.stop.set()
        if self.proc:
            try:
                self.proc.terminate()
            except Exception:  # noqa: BLE001
                pass


class TriggerManager(threading.Thread):
    """Fetches the host's trigger definitions and keeps one watcher per trigger running."""

    def __init__(self, cfg, channel):
        super().__init__(daemon=True)
        self.cfg, self.channel = cfg, channel
        self.watchers = {}  # cid -> (line, TriggerWatcher)
        self._refresh = threading.Event()

    def refresh(self):
        self._refresh.set()

    def run(self):
        while True:
            try:
                self._sync()
            except Exception as e:  # noqa: BLE001
                sys.stderr.write("triggers: %s\n" % e)
            self._refresh.wait(300)  # periodic refetch as a fallback; the server also nudges us
            self._refresh.clear()

    def _sync(self):
        status, body = https(self.cfg, "GET", "/api/agent/triggers",
                             headers={"Authorization": "Bearer " + self.cfg["token"]}, timeout=20)
        if status != 200:
            return
        wanted = {}
        for t in _parse_triggers(body.decode("utf-8", "replace")):
            wanted[int(t["id"])] = t
        # stop watchers that are gone or changed
        for cid in list(self.watchers):
            line, w = self.watchers[cid]
            raw = "\t".join(f"{k}={v}" for k, v in sorted((wanted.get(cid) or {}).items()))
            if cid not in wanted or raw != line:
                w.shutdown()
                del self.watchers[cid]
        # start new/changed watchers
        for cid, t in wanted.items():
            if cid in self.watchers:
                continue
            line = "\t".join(f"{k}={v}" for k, v in sorted(t.items()))
            w = TriggerWatcher(self, t)
            self.watchers[cid] = (line, w)
            w.start()



# ------------------------------------------------------------------ "Problem melden" (GUI-Formular, wie Windows)
# Das Formular laeuft als angemeldeter Desktop-Benutzer (gestartet ueber einen Launcher) und legt JSON/PNG in die
# Outbox; der Agent (root) leitet es mit dem Agent-Token an /api/agent/help weiter – der Benutzer sieht das Token nie.
HELP_DIR = "/var/lib/itm-agent/help"
HELP_OUTBOX = HELP_DIR + "/outbox"
_help_cfg = [None]
_help_lock = threading.Lock()
_help_tried = {}
_desk_cache = {}

HELP_FORM_PY = r'''#!/usr/bin/env python3
# IT-Manager – "Problem melden". Laeuft als angemeldeter Desktop-Benutzer. Legt die Meldung (und optional einen
# Screenshot) in die Outbox; der Agent leitet sie weiter. Bevorzugt Tkinter, faellt sonst auf zenity zurueck.
import json, os, sys, time, uuid, subprocess, shutil, tempfile
try:
    import pwd
except Exception:
    pwd = None

DIR = os.path.dirname(os.path.abspath(__file__))
OUT = os.path.join(DIR, "outbox")
CFG = {"company": "IT-Support", "name": "Hilfe"}
try:
    with open(os.path.join(DIR, "help.json")) as _f:
        CFG.update(json.load(_f) or {})
except Exception:
    pass
COMPANY = CFG.get("company") or "IT-Support"

def fullname():
    try:
        g = pwd.getpwuid(os.getuid()).pw_gecos.split(",")[0].strip()
        if g:
            return g
    except Exception:
        pass
    return os.environ.get("USER") or ""

SHOT = {"path": None}

def grab():
    fd, path = tempfile.mkstemp(prefix="itm-shot-", suffix=".png"); os.close(fd)
    for t in (["gnome-screenshot", "-f", path], ["spectacle", "-b", "-n", "-f", "-o", path],
              ["scrot", "-o", path], ["grim", path], ["import", "-window", "root", path]):
        if not shutil.which(t[0]):
            continue
        try:
            subprocess.run(t, timeout=30, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            if os.path.exists(path) and os.path.getsize(path) > 0:
                return path
        except Exception:
            pass
    try:
        os.unlink(path)
    except OSError:
        pass
    return None

def store(data, shot_path):
    rid = str(uuid.uuid4())
    os.makedirs(OUT, exist_ok=True)
    if shot_path and os.path.exists(shot_path):
        shutil.copyfile(shot_path, os.path.join(OUT, rid + ".png"))
    tmp = os.path.join(OUT, rid + ".tmp")
    with open(tmp, "w") as f:
        json.dump(data, f)
    os.replace(tmp, os.path.join(OUT, rid + ".json"))  # die JSON ist der Ausloeser – zuletzt schreiben
    return rid

def tk_form():
    import tkinter as tk
    from tkinter import ttk, messagebox
    root = tk.Tk()
    root.title(COMPANY + " - Problem melden")
    try:
        root.attributes("-topmost", True)
    except Exception:
        pass
    frm = ttk.Frame(root, padding=14); frm.pack(fill="both", expand=True)
    frm.columnconfigure(0, weight=1)
    st = {"row": 0}
    def put(w, **kw):
        w.grid(column=0, row=st["row"], sticky="we", **kw); st["row"] += 1; return w
    put(ttk.Label(frm, text="Beschreiben Sie Ihr Problem - die Meldung geht direkt an " + COMPANY + ".", wraplength=470), pady=(0, 8))
    def entry(label, val=""):
        put(ttk.Label(frm, text=label))
        e = put(ttk.Entry(frm, width=58), pady=(0, 6)); e.insert(0, val); return e
    e_name = entry("Ihr Name", fullname())
    e_contact = entry("Rueckruf unter (Telefon oder E-Mail, optional)")
    put(ttk.Label(frm, text="Wer hat das Problem?"))
    scope_var = tk.StringVar(value="user")
    sf = put(ttk.Frame(frm), pady=(0, 6))
    for v, l in (("user", "Nur ich"), ("department", "Meine Abteilung"), ("company", "Das ganze Unternehmen")):
        ttk.Radiobutton(sf, text=l, value=v, variable=scope_var).pack(side="left", padx=(0, 10))
    e_short = entry("Kurzbeschreibung")
    put(ttk.Label(frm, text="Details"))
    txt = put(tk.Text(frm, width=58, height=6), pady=(0, 6))
    put(ttk.Label(frm, text="Wichtigkeit"))
    prio_var = tk.StringVar(value="normal")
    pf = put(ttk.Frame(frm), pady=(0, 6))
    for v, l in (("high", "Sehr wichtig"), ("normal", "Wichtig"), ("low", "Nicht wichtig")):
        ttk.Radiobutton(pf, text=l, value=v, variable=prio_var).pack(side="left", padx=(0, 10))
    put(ttk.Label(frm, text="Screenshot (optional)"))
    shotf = put(ttk.Frame(frm), pady=(0, 2))
    img_lbl = put(ttk.Label(frm), pady=(0, 6))
    def do_shot():
        root.withdraw(); root.update(); time.sleep(0.4)
        p = grab()
        try:
            root.deiconify(); root.lift()
        except Exception:
            pass
        if not p:
            messagebox.showinfo("Problem melden", "Es wurde kein Screenshot-Werkzeug gefunden oder die Aufnahme ist fehlgeschlagen.\n(gnome-screenshot, spectacle, scrot, grim oder ImageMagick 'import')")
            return
        SHOT["path"] = p
        try:
            im = tk.PhotoImage(file=p)
            fac = max(1, -(-im.width() // 280))
            prev = im.subsample(fac, fac)
            img_lbl.configure(image=prev); img_lbl.image = prev
        except Exception:
            img_lbl.configure(text="(Screenshot angehaengt)")
        del_btn.state(["!disabled"])
    def del_shot():
        if SHOT["path"]:
            try:
                os.unlink(SHOT["path"])
            except OSError:
                pass
        SHOT["path"] = None
        img_lbl.configure(image=""); img_lbl.image = None; img_lbl.configure(text="")
        del_btn.state(["disabled"])
    ttk.Button(shotf, text="Bildschirm aufnehmen", command=do_shot).pack(side="left")
    del_btn = ttk.Button(shotf, text="Entfernen", command=del_shot); del_btn.pack(side="left", padx=(8, 0)); del_btn.state(["disabled"])
    btnf = put(ttk.Frame(frm), pady=(8, 0))
    def confirm(rid):
        for w in list(frm.winfo_children()):
            w.destroy()
        lbl = ttk.Label(frm, text="Vielen Dank! Ihre Meldung wird gesendet ...", wraplength=390)
        lbl.grid(column=0, row=0, padx=10, pady=16)
        ttk.Button(frm, text="OK", command=root.destroy).grid(column=0, row=1, pady=(0, 10))
        ok = os.path.join(OUT, rid + ".ok"); err = os.path.join(OUT, rid + ".err")
        n = {"i": 0}
        def poll():
            n["i"] += 1
            if os.path.exists(ok):
                try:
                    num = open(ok).read().strip()
                except Exception:
                    num = ""
                lbl.configure(text="Vielen Dank! Ihre Meldung ist eingegangen (Nr. " + num + ").\nWir kuemmern uns darum.")
                return
            if os.path.exists(err):
                try:
                    msg = open(err, encoding="utf-8").read().strip()
                except Exception:
                    msg = "abgelehnt"
                lbl.configure(text="Die Meldung wurde abgelehnt: " + msg)
                return
            if n["i"] >= 60:
                lbl.configure(text="Vielen Dank! Ihre Meldung wurde gespeichert und wird gesendet, sobald eine Verbindung besteht.")
                return
            root.after(500, poll)
        root.after(500, poll)
    def submit():
        short = e_short.get().strip()
        if not short:
            messagebox.showwarning("Problem melden", "Bitte geben Sie eine Kurzbeschreibung ein."); e_short.focus(); return
        data = {"name": e_name.get().strip(), "contact": e_contact.get().strip(), "scope": scope_var.get(),
                "short": short, "details": txt.get("1.0", "end").strip(), "priority": prio_var.get(),
                "computer": os.uname().nodename}
        try:
            rid = store(data, SHOT["path"])
        except Exception as ex:
            messagebox.showerror("Problem melden", "Die Meldung konnte nicht gespeichert werden:\n" + str(ex)); return
        confirm(rid)
    ttk.Button(btnf, text="Senden", command=submit).pack(side="right")
    ttk.Button(btnf, text="Abbrechen", command=root.destroy).pack(side="right", padx=(0, 8))
    root.mainloop()

def zenity_form():
    z = shutil.which("zenity")
    if not z:
        sys.stderr.write("weder tkinter noch zenity vorhanden\n"); return
    SEP = "\x1f"
    r = subprocess.run([z, "--forms", "--title", COMPANY + " - Problem melden",
                        "--text", "Problem an " + COMPANY + " melden",
                        "--add-entry", "Ihr Name", "--add-entry", "Rueckruf (Tel./E-Mail, optional)",
                        "--add-entry", "Kurzbeschreibung", "--add-entry", "Details",
                        "--add-combo", "Wichtigkeit", "--combo-values", "Wichtig|Sehr wichtig|Nicht wichtig",
                        "--separator", SEP], capture_output=True, text=True)
    if r.returncode != 0:
        return
    vals = (r.stdout.rstrip("\n").split(SEP) + [""] * 5)[:5]
    name, contact, short, details, prio = vals
    if not short.strip():
        subprocess.run([z, "--error", "--text", "Kurzbeschreibung fehlt."]); return
    pmap = {"Sehr wichtig": "high", "Wichtig": "normal", "Nicht wichtig": "low"}
    data = {"name": name.strip(), "contact": contact.strip(), "scope": "user", "short": short.strip(),
            "details": details.strip(), "priority": pmap.get(prio, "normal"), "computer": os.uname().nodename}
    shot = None
    if subprocess.run([z, "--question", "--text", "Soll ein Screenshot des Bildschirms angehaengt werden?"]).returncode == 0:
        shot = grab()
    try:
        store(data, shot)
    except Exception as ex:
        subprocess.run([z, "--error", "--text", "Konnte nicht gespeichert werden: " + str(ex)]); return
    subprocess.run([z, "--info", "--text", "Vielen Dank! Ihre Meldung wurde gesendet."])

try:
    import tkinter as _tkcheck  # noqa: F401
    _HAVE_TK = True
except Exception:
    _HAVE_TK = False

if __name__ == "__main__":
    try:
        if _HAVE_TK:
            tk_form()
        else:
            zenity_form()
    except Exception as e:
        sys.stderr.write("help form: %s\n" % e)
'''


def _run_as_user(user, uid, args, timeout=20):
    env = ["XDG_RUNTIME_DIR=/run/user/%s" % uid, "DBUS_SESSION_BUS_ADDRESS=unix:path=/run/user/%s/bus" % uid]
    return subprocess.run(["sudo", "-u", user, "env"] + env + list(args), capture_output=True, text=True, timeout=timeout)


def _have_tkinter():
    py = shutil.which("python3") or sys.executable
    try:
        return subprocess.run([py, "-c", "import tkinter"], stdout=subprocess.DEVNULL,
                              stderr=subprocess.DEVNULL, timeout=15).returncode == 0
    except Exception:
        return False


def _install_tk():
    env = dict(os.environ, DEBIAN_FRONTEND="noninteractive", NEEDRESTART_SUSPEND="1", NEEDRESTART_MODE="a")
    cmds = []
    if shutil.which("apt-get"):
        cmds = [["apt-get", "install", "-y", "-q", "python3-tk"]]
    elif shutil.which("dnf"):
        cmds = [["dnf", "-y", "-q", "install", "python3-tkinter"]]
    elif shutil.which("apk"):
        cmds = [["apk", "add", "-q", "python3-tkinter"]]
    elif shutil.which("zypper"):
        cmds = [["zypper", "--non-interactive", "install", "python3-tk"]]
    elif shutil.which("pacman"):
        cmds = [["pacman", "-S", "--noconfirm", "tk"]]
    for c in cmds:
        try:
            subprocess.run(c, env=env, timeout=600, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        except Exception as e:
            sys.stderr.write("python3-tk Installation: %s\n" % e)


def help_write_files(agent_cfg, hc):
    os.makedirs(HELP_OUTBOX, exist_ok=True)
    try:
        os.chmod(HELP_DIR, 0o755)
        os.chmod(HELP_OUTBOX, 0o1733)  # sticky: jeder darf anlegen, aber nicht fremde Dateien sehen/loeschen
    except OSError:
        pass
    with open(os.path.join(HELP_DIR, "help.py"), "w") as f:
        f.write(HELP_FORM_PY)
    os.chmod(os.path.join(HELP_DIR, "help.py"), 0o755)
    with open(os.path.join(HELP_DIR, "help.json"), "w") as f:
        json.dump({"company": hc.get("company") or "IT-Support", "name": hc.get("name") or "Hilfe"}, f)
    for which in ("logo", "icon"):
        if not hc.get(which):
            p = os.path.join(HELP_DIR, which + ".png")
            if os.path.exists(p):
                _safe_unlink(p)
            continue
        try:
            st, data = https(agent_cfg, "GET", "/api/agent/help-image/" + which,
                             headers={"Authorization": "Bearer " + agent_cfg["token"]}, timeout=30)
            if st == 200 and data:
                with open(os.path.join(HELP_DIR, which + ".png"), "wb") as f:
                    f.write(data)
        except Exception:
            pass


def _desktop_entry(hc):
    name = hc.get("name") or "Hilfe"
    company = hc.get("company") or "IT-Support"
    icon = os.path.join(HELP_DIR, "icon.png")
    if not os.path.exists(icon):
        icon = "help-browser"
    py = shutil.which("python3") or "/usr/bin/python3"
    return ("[Desktop Entry]\n"
            "Type=Application\n"
            "Version=1.0\n"
            "Name=" + name + "\n"
            "Comment=Problem an " + company + " melden\n"
            "Exec=" + py + " " + os.path.join(HELP_DIR, "help.py") + "\n"
            "Icon=" + icon + "\n"
            "Terminal=false\n"
            "Categories=Utility;\n")


def _file_has(path, content):
    try:
        with open(path) as f:
            return f.read() == content
    except OSError:
        return False


def _write_user_file(directory, name, content, pw, executable=False):
    os.makedirs(directory, exist_ok=True)
    path = os.path.join(directory, name)
    with open(path, "w") as f:
        f.write(content)
    os.chmod(path, 0o755 if executable else 0o644)
    try:
        os.chown(path, pw.pw_uid, pw.pw_gid)
    except OSError:
        pass
    return path


def _user_desktop_dir(user, uid, home):
    if user in _desk_cache:
        d = _desk_cache[user]
        return d if d and os.path.isdir(d) else None
    d = None
    try:
        r = _run_as_user(user, uid, ["xdg-user-dir", "DESKTOP"], timeout=8)
        cand = (r.stdout or "").strip()
        if cand and os.path.isdir(cand):
            d = cand
    except Exception:
        pass
    if not d:
        cand = os.path.join(home, "Desktop")
        d = cand if os.path.isdir(cand) else None
    _desk_cache[user] = d
    return d


def _write_launchers(hc, sess):
    import pwd
    entry = _desktop_entry(hc)
    name = hc.get("name") or "Hilfe"
    for user, uid, _disp in sess:
        try:
            pw = pwd.getpwnam(user)
        except KeyError:
            continue
        appfile = os.path.join(pw.pw_dir, ".local", "share", "applications", "itm-help.desktop")
        if not _file_has(appfile, entry):
            try:
                _write_user_file(os.path.dirname(appfile), "itm-help.desktop", entry, pw)
            except OSError as e:
                sys.stderr.write("help launcher (menu) %s: %s\n" % (user, e))
        desk = _user_desktop_dir(user, uid, pw.pw_dir)
        if desk:
            deskfile = os.path.join(desk, name + ".desktop")
            if not _file_has(deskfile, entry):
                try:
                    _write_user_file(desk, name + ".desktop", entry, pw, executable=True)
                    try:
                        _run_as_user(user, uid, ["gio", "set", deskfile, "metadata::trusted", "true"], timeout=10)
                    except Exception:
                        pass
                except OSError as e:
                    sys.stderr.write("help launcher (desktop) %s: %s\n" % (user, e))


def _remove_launchers(sess):
    import pwd
    for user, uid, _disp in sess:
        try:
            pw = pwd.getpwnam(user)
        except KeyError:
            continue
        _safe_unlink(os.path.join(pw.pw_dir, ".local", "share", "applications", "itm-help.desktop"))
        desk = _user_desktop_dir(user, uid, pw.pw_dir)
        if not desk:
            continue
        try:
            for f in os.listdir(desk):
                if f.endswith(".desktop"):
                    fp = os.path.join(desk, f)
                    try:
                        with open(fp, errors="replace") as fh:
                            if "itm-agent/help/help.py" in fh.read():
                                os.unlink(fp)
                    except OSError:
                        pass
        except OSError:
            pass


def _safe_unlink(path):
    try:
        os.unlink(path)
    except OSError:
        pass


def _help_finish(rid, error, payload):
    p = os.path.join(HELP_OUTBOX, rid + (".err" if error else ".ok"))
    try:
        with open(p, "w", encoding="utf-8") as f:
            f.write(payload or "")
        os.chmod(p, 0o644)
    except OSError:
        pass
    _safe_unlink(os.path.join(HELP_OUTBOX, rid + ".json"))
    _safe_unlink(os.path.join(HELP_OUTBOX, rid + ".png"))
    _help_tried.pop(rid, None)


def _help_post(cfg, data, png_path):
    body_json = json.dumps(data).encode()
    if png_path:
        boundary = "----itm" + uuid.uuid4().hex
        parts = [("--" + boundary + "\r\n").encode(),
                 b'Content-Disposition: form-data; name="data"\r\nContent-Type: application/json; charset=utf-8\r\n\r\n',
                 body_json + b"\r\n",
                 ("--" + boundary + "\r\n").encode(),
                 ('Content-Disposition: form-data; name="image"; filename="%s"\r\n' % os.path.basename(png_path)).encode(),
                 b"Content-Type: image/png\r\n\r\n"]
        with open(png_path, "rb") as f:
            parts.append(f.read())
        parts.append(("\r\n--" + boundary + "--\r\n").encode())
        body = b"".join(parts)
        headers = {"Authorization": "Bearer " + cfg["token"], "Content-Type": "multipart/form-data; boundary=" + boundary}
    else:
        body = body_json
        headers = {"Authorization": "Bearer " + cfg["token"], "Content-Type": "application/json"}
    return https(cfg, "POST", "/api/agent/help", body, headers, timeout=60)


def help_forward(cfg):
    import uuid  # noqa: F401 (uuid wird in _help_post genutzt)
    if not os.path.isdir(HELP_OUTBOX):
        return
    try:
        files = [f for f in os.listdir(HELP_OUTBOX) if f.endswith(".json")]
    except OSError:
        return
    done = 0
    for fn in files:
        if done >= 5:
            break
        rid = fn[:-5]
        jpath = os.path.join(HELP_OUTBOX, fn)
        if not re.match(r"^[0-9a-fA-F-]{36}$", rid):
            _safe_unlink(jpath)
            continue
        if time.time() - _help_tried.get(rid, 0) < 60:
            continue
        done += 1
        png = os.path.join(HELP_OUTBOX, rid + ".png")
        try:
            if os.path.getsize(jpath) > 65536:
                _help_finish(rid, True, "Meldung zu groß"); continue
            with open(jpath, encoding="utf-8") as f:
                data = json.load(f)
            if not isinstance(data, dict):
                _safe_unlink(jpath); continue
            try:
                import pwd
                data["user"] = pwd.getpwuid(os.stat(jpath).st_uid).pw_name
            except Exception:
                pass
            has_png = os.path.exists(png) and 0 < os.path.getsize(png) <= 12 * 1024 * 1024
            if os.path.exists(png) and not has_png:
                _safe_unlink(png)
            _help_tried[rid] = time.time()
            st, body = _help_post(cfg, data, png if has_png else None)
            if st == 200:
                try:
                    ticket = str((json.loads(body or b"{}") or {}).get("ticket") or "")
                except Exception:
                    ticket = ""
                _help_finish(rid, False, ticket)
            elif 400 <= st < 500:
                try:
                    msg = str((json.loads(body or b"{}") or {}).get("detail") or "abgelehnt")
                except Exception:
                    msg = "abgelehnt"
                _help_finish(rid, True, msg)
            # 5xx / Netzfehler: Datei liegen lassen, spaeter erneut
        except Exception as e:
            sys.stderr.write("help forward %s: %s\n" % (rid, e))
    _help_cleanup()


def _help_cleanup():
    try:
        now = time.time()
        for f in os.listdir(HELP_OUTBOX):
            if f.endswith((".ok", ".err", ".png", ".tmp")):
                p = os.path.join(HELP_OUTBOX, f)
                try:
                    if now - os.path.getmtime(p) > 86400:
                        os.unlink(p)
                except OSError:
                    pass
    except OSError:
        pass


class HelpManager(threading.Thread):
    """Stellt das "Problem melden"-Formular im Desktop bereit und leitet eingegangene Meldungen weiter."""

    def __init__(self, cfg):
        super().__init__(daemon=True)
        self.cfg = cfg
        self._state = None
        self._synced = 0.0
        self._tk_done = False

    def run(self):
        while True:
            try:
                self._tick()
            except Exception as e:
                sys.stderr.write("help: %s\n" % e)
            time.sleep(30)

    def _tick(self):
        help_forward(self.cfg)  # ausstehende Meldungen weiterleiten (auch ohne GUI/aktivierte Funktion)
        with _help_lock:
            hc = _help_cfg[0]
        if not hc:
            return
        enabled = bool(hc.get("enabled"))
        sess = _gui_sessions()
        if not enabled:
            _remove_launchers(sess)
            return
        if not sess:
            return  # Headless-Server: nichts bereitstellen, nichts installieren
        if not self._tk_done:
            self._tk_done = True
            if not _have_tkinter():
                _install_tk()
        state = "|".join(str(x) for x in (enabled, hc.get("name"), hc.get("company"), hc.get("icon"), hc.get("logo"), VERSION))
        now = time.time()
        if state != self._state or now - self._synced > 3600:
            help_write_files(self.cfg, hc)
            self._state = state
            self._synced = now
        _write_launchers(hc, sess)

_beat = [time.time()]


def watchdog(limit=300):
    """Exit when the report loop has not come round for `limit` seconds (something hangs) – systemd restarts us."""
    while True:
        time.sleep(30)
        if time.time() - _beat[0] > limit:
            sys.stderr.write("watchdog: report loop hangs for %ds, restarting\n" % (time.time() - _beat[0]))
            sys.stderr.flush()
            os._exit(3)


def loop(cfg_path):
    with open(cfg_path) as f:
        cfg = json.load(f)
    interval = int(cfg.get("interval", 10))
    ch = None
    if cfg.get("channel", True):
        ch = Channel(cfg, cfg_path)
        ch.start()
        ch.connected.wait(10)
        tm = TriggerManager(cfg, ch)
        ch.triggers = tm
        tm.start()
        HelpManager(cfg).start()
    threading.Thread(target=watchdog, daemon=True).start()
    s = Sampler()
    time.sleep(1)
    while True:
        start = time.time()
        _beat[0] = start
        try:
            snap = s.sample()
            latest = None
            if ch and ch.send_report(snap):
                interval, latest = ch.interval, ch.latest
            else:  # no channel (older server / proxy without WebSocket): plain HTTPS report
                status, body = https(cfg, "POST", "/api/agent/report", json.dumps(snap).encode(),
                                     {"Authorization": "Bearer " + cfg["token"]}, timeout=15)
                if status != 200:
                    raise RuntimeError("HTTP %s" % status)
                resp = json.loads(body or b"{}")
                interval = int(resp.get("interval", interval))
                latest = resp.get("agent_version")
            if latest and latest != VERSION and cfg.get("auto_update", True):
                self_update(cfg, latest)
        except Exception as e:
            sys.stderr.write("report failed: %s\n" % e)
        time.sleep(max(1, interval - (time.time() - start)))


def primary_ip():
    try:
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        s.connect(("192.0.2.1", 9))  # no packet is sent; selects the outgoing interface
        ip = s.getsockname()[0]
        s.close()
        return ip
    except OSError:
        return None


def enroll(url, token, insecure, cfg_path="/etc/itm-agent.conf"):
    """One-time registration with an enrollment token; writes the agent configuration."""
    cfg = {"url": url.rstrip("/"), "verify_tls": not insecure}
    mid = read("/etc/machine-id").strip() or read("/var/lib/dbus/machine-id").strip()
    body = json.dumps({"token": token, "hostname": socket.gethostname(), "fqdn": socket.getfqdn(), "machine_id": mid,
                       "platform": "linux", "os": os_release(), "ip": primary_ip(), "version": VERSION}).encode()
    status, resp = https(cfg, "POST", "/api/agent/enroll", body)
    data = json.loads(resp or b"{}")
    if status != 200:
        sys.stderr.write("Registrierung fehlgeschlagen: %s\n" % (data.get("detail") or status))
        sys.exit(2)
    cfg.update({"token": data["agent_token"], "interval": data.get("interval", 10), "channel": True,
                "allow_commands": not data.get("monitor_only"), "auto_update": True})
    save_cfg(cfg_path, cfg)
    print("Registriert als %s (Host %s)%s" % (data.get("name"), data.get("host_id"),
                                              " – wartet auf Freigabe im IT-Manager" if data.get("pending") else ""))


if __name__ == "__main__":
    if "--enroll" in sys.argv:
        a = sys.argv[sys.argv.index("--enroll") + 1:]
        enroll(a[0], a[1], "--insecure" in sys.argv)
    elif "--once" in sys.argv:
        once()
    elif "--version" in sys.argv:
        print(VERSION)
    else:
        cfg = sys.argv[sys.argv.index("-c") + 1] if "-c" in sys.argv else "/etc/itm-agent.conf"
        loop(cfg)
