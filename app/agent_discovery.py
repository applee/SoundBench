"""Opt-in registration on the selected private interface using native macOS Bonjour."""

import asyncio
import ctypes as c
import select
import socket
import ssl
import subprocess
import sys
from contextlib import contextmanager
from pathlib import Path

from soundbench_discovery import SERVICE, private, record, service_name


def address(interface):
    """Return this interface's current LAN address or None on an unavailable network."""
    if sys.platform != "darwin" or not isinstance(interface, str) or not interface:
        return None
    try:
        result = (
            subprocess.run(
                ["/usr/sbin/ipconfig", "getifaddr", interface],
                timeout=1,
                capture_output=True,
                check=True,
            )
            .stdout.strip()
            .decode("ascii")
        )
    except (OSError, ValueError, subprocess.SubprocessError):
        return None
    return result if private(result) else None


@contextmanager
def _register(index, name, port, txt):
    """Bind DNSServiceRegister to this process so gateway exit also removes the record."""
    lib = c.CDLL("/usr/lib/libSystem.B.dylib")
    ptr, word, string = c.c_void_p, c.c_uint32, c.c_char_p
    callback = c.CFUNCTYPE(None, ptr, word, c.c_int32, string, string, string, ptr)
    ref = ptr()
    lib.DNSServiceRegister.argtypes = [
        c.POINTER(ptr),
        word,
        word,
        string,
        string,
        string,
        string,
        c.c_uint16,
        c.c_uint16,
        ptr,
        callback,
        ptr,
    ]
    lib.DNSServiceRefSockFD.argtypes = [ptr]
    lib.DNSServiceProcessResult.argtypes = [ptr]
    lib.DNSServiceRefDeallocate.argtypes = [ptr]
    lib.DNSServiceRefDeallocate.restype = None
    active = False

    @callback
    def registered(_ref, flags, error, instance, _type, _domain, _context):
        nonlocal active
        active = bool(not error and flags & 0x2 and instance == name.encode("ascii"))

    no_rename = 0x8
    result = lib.DNSServiceRegister(
        c.byref(ref),
        no_rename,
        index,
        name.encode("ascii"),
        SERVICE.encode("ascii"),
        b"local.",
        None,
        socket.htons(port),
        len(txt),
        txt,
        registered,
        None,
    )
    if result:
        raise ValueError("无法注册 Bonjour，请检查本地网络权限")
    try:
        fd = lib.DNSServiceRefSockFD(ref)
        if (
            fd < 0
            or not select.select([fd], [], [], 3)[0]
            or lib.DNSServiceProcessResult(ref)
            or not active
        ):
            raise ValueError("Bonjour 注册超时或名称已占用，请检查网络权限")
        loop = asyncio.get_running_loop()

        def consume():
            if lib.DNSServiceProcessResult(ref) or not active:
                loop.remove_reader(fd)
                print("Bonjour 注册已失效，请重启 MCP 服务", file=sys.stderr)

        loop.add_reader(fd, consume)
        try:
            yield
        finally:
            loop.remove_reader(fd)
    finally:
        lib.DNSServiceRefDeallocate(ref)


@contextmanager
def advertise(config):
    """No publication unless explicitly requested for a self-signed private HTTPS gateway."""
    if not config.get("discovery"):
        yield
        return
    host = config.get("host")
    if sys.platform != "darwin" or not private(host) or not config.get("cert") or not config.get("key"):
        raise ValueError("自动发现需要 macOS 上的局域网 HTTPS 服务")
    index = next((i for i, interface in socket.if_nameindex() if address(interface) == host), None)
    if not index:
        raise ValueError("未找到此地址对应的局域网网卡")
    der = ssl.PEM_cert_to_DER_cert(Path(config["cert"]).read_text("ascii"))
    port = config["port"]
    with _register(index, service_name(der, port), port, record(host)):
        yield
