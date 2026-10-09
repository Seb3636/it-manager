"""Sorting by IP address per octet (10.0.0.9 before 10.0.0.10) – used for all host/device lists."""
import ipaddress


def ip_key(addr: str | None, name: str | None = None) -> tuple:
    s = (addr or "").strip()
    try:
        ip = ipaddress.ip_address(s.split("%")[0])
        return (0 if ip.version == 4 else 1, int(ip), "", (name or "").lower())
    except ValueError:
        return (2 if s else 3, 0, s.lower(), (name or "").lower())


def by_ip(items, addr=lambda o: o.address, name=lambda o: o.name):
    return sorted(items, key=lambda o: ip_key(addr(o), name(o)))
