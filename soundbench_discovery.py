"""Portable client for opt-in SoundBench Bonjour discovery. Only the kit cert is trusted."""

import hashlib
import http.client
import ipaddress
import json
import secrets
import socket
import ssl
import struct
import time

_PRIVATE = tuple(ipaddress.ip_network(net) for net in ("10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16"))
SERVICE = "_soundbench._tcp"


def private(host):
    if not isinstance(host, str):
        return False
    try:
        address = ipaddress.IPv4Address(host)
    except ValueError:
        return False
    return any(address in network for network in _PRIVATE)


def service_name(der, port):
    # Routing hint only. The full leaf certificate is independently checked over TLS.
    return f"sb-{hashlib.sha256(der).hexdigest()[:32]}-{port}"


def record(host):
    raw = ("ip=" + host).encode("ascii")
    return bytes([len(raw)]) + raw


def question(name, nonce):
    labels = (name + "." + SERVICE + ".local").encode("ascii").split(b".")
    owner = b"".join(bytes([len(x)]) + x for x in labels) + b"\0"
    return nonce + struct.pack("!HHHHH", 0, 1, 0, 0, 0) + owner + struct.pack("!HH", 16, 1)


def candidate(query, packet, sender):
    """Strict subset of RFC 6762 §6.7 one-shot TXT replies, no arbitrary DNS traversal."""
    host, port = sender
    if port != 5353 or not private(host) or len(packet) < len(query) + 12:
        return None
    nonce, flags, questions, answers, _, _ = struct.unpack_from("!2sHHHHH", packet)
    if nonce != query[:2] or flags & 0xFE0F != 0x8400 or questions != 1 or not answers:
        return None
    if packet[12 : len(query)].lower() != query[12:].lower():
        return None
    offset = len(query)
    if packet[offset : offset + 2] == b"\xc0\x0c":
        offset += 2
    else:
        name = query[12:-4]
        if packet[offset : offset + len(name)].lower() != name.lower():
            return None
        offset += len(name)
    if len(packet) < offset + 10:
        return None
    kind, rrclass, ttl, size = struct.unpack_from("!HHIH", packet, offset)
    if (
        kind == 16
        and rrclass == 1
        and ttl
        and packet[offset + 10 : offset + 10 + size] == record(host)
        and size == len(record(host))
    ):
        return host
    return None


def discover(name, timeout=2.1):
    """One-shot queries use an ephemeral source port; no mDNS daemon needed by clients."""
    query = question(name, secrets.token_bytes(2))
    seen = set()
    end = time.monotonic() + timeout
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
        sock.bind(("", 0))
        if sock.getsockname()[1] == 5353:
            return
        sock.setsockopt(socket.IPPROTO_IP, socket.IP_MULTICAST_TTL, 255)
        for _ in range(2):
            deadline = min(end, time.monotonic() + 1.05)
            if deadline <= time.monotonic():
                break
            sock.sendto(query, ("224.0.0.251", 5353))
            while len(seen) < 3:
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    break
                sock.settimeout(remaining)
                try:
                    data, sender = sock.recvfrom(4096)
                except TimeoutError:
                    break
                host = candidate(query, data, sender)
                if host and host not in seen:
                    seen.add(host)
                    yield host


def _dial(host, port, identity, der, context, wait, timeout):
    # The certificate IP is our original reference identity. Only the TCP route and
    # HTTP Host change. Use the same verified socket for the actual HTTP request.
    raw = socket.create_connection((host, port), wait)
    try:
        sock = context.wrap_socket(raw, server_hostname=identity)
        try:
            if sock.getpeercert(binary_form=True) != der:
                raise ssl.SSLCertVerificationError("主机证书不匹配")
            sock.settimeout(timeout)
            conn = http.client.HTTPSConnection(host, port, context=context, timeout=timeout)
            conn.sock = sock
            return conn
        except BaseException:
            sock.close()
            raise
    finally:
        raw.close()


def connect(client, timeout=120):
    """Connect before HTTP and fail closed. Never replay a submitted operation."""
    config = client.config
    settings = json.loads(config.read_text("utf8"))
    identity = settings.get("identity_host")
    cert = config.parent / "soundbench.crt"
    port = client.port
    if (
        settings.get("discovery") is not True
        or settings.get("certificate") != "soundbench.crt"
        or cert.is_symlink()
        or not private(identity)
        or not private(client.host)
        or not 1024 <= port <= 65535
        or not client.context
        or client.context.verify_mode != ssl.CERT_REQUIRED
        or not client.context.check_hostname
    ):
        raise ValueError("自动发现需要可信的局域网 HTTPS 接入包")
    der = ssl.PEM_cert_to_DER_cert(cert.read_text("ascii"))
    timeout = 120 if timeout is None else timeout
    deadline = time.monotonic() + min(timeout, 7)
    mismatch = False

    def attempt(host):
        nonlocal mismatch
        wait = min(1.4, deadline - time.monotonic())
        if wait <= 0 or not private(host):
            return None
        try:
            return _dial(host, port, identity, der, client.context, wait, timeout)
        except ssl.SSLCertVerificationError:
            mismatch = True
        except OSError:
            pass
        return None

    initial = attempt(client.host)
    if initial:
        return initial
    try:
        for host in discover(service_name(der, port), min(2.1, deadline - time.monotonic())):
            conn = attempt(host)
            if conn:
                client.host = host
                client.url = f"https://{host}:{port}/mcp"
                return conn
    except OSError:
        pass
    if mismatch:
        raise ValueError("主机证书不匹配或已过期，请在主机确认身份和接入包") from None
    raise ValueError("未找到已配对的主机，请检查局域网、主机唤醒状态、外置盘和 Bonjour 发现设置")
