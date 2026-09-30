"""Async ICMP echo via unprivileged datagram sockets (net.ipv4.ping_group_range) – no root, no ping binary."""
import asyncio
import os
import socket
import struct
import time


def _checksum(data: bytes) -> int:
    if len(data) % 2:
        data += b"\0"
    s = sum(struct.unpack(f"!{len(data) // 2}H", data))
    s = (s >> 16) + (s & 0xFFFF)
    s += s >> 16
    return ~s & 0xFFFF


async def ping(host: str, count: int = 4, timeout: float = 1.0, interval: float = 0.25) -> dict:
    loop = asyncio.get_running_loop()
    try:
        infos = await loop.getaddrinfo(host, None, type=socket.SOCK_DGRAM)
    except socket.gaierror as e:
        raise OSError(f"Name nicht auflösbar: {host} ({e.strerror})") from e
    family, _, _, _, sockaddr = sorted(infos, key=lambda i: i[0] != socket.AF_INET)[0]
    v6 = family == socket.AF_INET6
    sock = socket.socket(family, socket.SOCK_DGRAM, socket.IPPROTO_ICMPV6 if v6 else socket.IPPROTO_ICMP)
    sock.setblocking(False)
    # connected datagram socket: works with asyncio and uvloop (uvloop lacks sock_sendto/sock_recvfrom)
    sock.connect(sockaddr)
    ident = os.getpid() & 0xFFFF
    rtts: list[float] = []
    try:
        for seq in range(count):
            payload = struct.pack("!d", time.perf_counter()) + b"itm-ping"
            header = struct.pack("!BBHHH", 128 if v6 else 8, 0, 0, ident, seq)
            packet = header + payload
            if not v6:  # kernel fills the ICMPv6 checksum itself
                packet = struct.pack("!BBHHH", 8, 0, _checksum(packet), ident, seq) + payload
            start = time.perf_counter()
            await loop.sock_sendall(sock, packet)
            deadline = start + timeout
            while True:
                remaining = deadline - time.perf_counter()
                if remaining <= 0:
                    break
                try:
                    data = await asyncio.wait_for(loop.sock_recv(sock, 1024), remaining)
                except asyncio.TimeoutError:
                    break
                # datagram ICMP sockets deliver the ICMP header without IP header
                rtype, _, _, _, rseq = struct.unpack("!BBHHH", data[:8])
                if rtype == (129 if v6 else 0) and rseq == seq:
                    rtts.append((time.perf_counter() - start) * 1000)
                    break
            if seq < count - 1:
                await asyncio.sleep(interval)
    finally:
        sock.close()
    received = len(rtts)
    return {
        "address": sockaddr[0], "sent": count, "received": received,
        "loss": round((count - received) / count * 100, 1),
        "rtt_min": round(min(rtts), 2) if rtts else None, "rtt_avg": round(sum(rtts) / received, 2) if rtts else None,
        "rtt_max": round(max(rtts), 2) if rtts else None,
    }
