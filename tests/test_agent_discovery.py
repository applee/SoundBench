"""No multicast or LAN advertisements during regression tests."""

import asyncio
import base64
import http.server
import io
import json
import os
import socket
import ssl
import struct
import sys
import tempfile
import threading
import unittest
import zipfile
from contextlib import closing
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import soundbench_discovery as client
from app import agent_discovery as host
from app.agent_pairing import bundle, identity
from soundbench_client import Client


class DiscoveryTests(unittest.TestCase):
    def test_explicit_private_addresses_only(self):
        for value in ("192.168.1.31", "10.0.0.1", "172.26.240.58"):
            self.assertTrue(client.private(value))
        for value in (
            None,
            1,
            True,
            "",
            "0.0.0.0",
            "localhost",
            "127.0.0.1",
            "10.00.0.1",
            "172.32.0.1",
            "100.64.0.1",
            "169.254.1.1",
            "192.0.2.1",
            "8.8.8.8",
            "::1",
        ):
            self.assertFalse(client.private(value))
        with patch.object(host, "_register") as register:
            with host.advertise({}):
                pass
            with (
                self.assertRaises(ValueError),
                host.advertise({"discovery": True, "host": "127.0.0.1"}),
            ):
                pass
            register.assert_not_called()
        self.assertIsNone(host.address(None))

    def test_mdns_requires_matching_service_and_private_sender(self):
        name = client.service_name(b"public DER", 8897)
        query = client.question(name, b"\x01\x02")
        sender = ("192.168.2.40", 5353)

        def reply(owner=b"\xc0\x0c", address=sender[0], ttl=10):
            data = client.record(address)
            return (
                b"\x01\x02"
                + struct.pack("!HHHHH", 0x8400, 1, 1, 0, 0)
                + query[12:]
                + owner
                + struct.pack("!HHIH", 16, 1, ttl, len(data))
                + data
            )

        data = reply()
        for response in (data, reply(query[12:-4])):
            self.assertEqual(client.candidate(query, response, sender), sender[0])
        for size in range(len(data)):
            self.assertIsNone(client.candidate(query, data[:size], sender))
        for other in (
            query,
            b"\x01\x03" + data[2:],
            reply(b"\xc0\xff"),
            reply(ttl=0),
            reply(address="10.0.0.1"),
            data.replace(b"soundbench", b"elsewhere1"),
        ):
            self.assertIsNone(client.candidate(query, other, sender))
        for address in (("8.8.8.8", 5353), (sender[0], 1234)):
            self.assertIsNone(client.candidate(query, data, address))

    @unittest.skipUnless(sys.platform == "darwin", "macOS Bonjour API")
    def test_local_only_registration_lifetime(self):
        # kDNSServiceInterfaceIndexLocalOnly is IPC only; never announces on the LAN.
        name = client.service_name(os.urandom(32), 45003)

        async def probe():
            with host._register(0xFFFFFFFF, name, 45003, client.record("10.0.0.2")):
                await asyncio.sleep(0)

        asyncio.run(probe())


@unittest.skipUnless(os.environ.get("SOUNDBENCH_MCP_PYTHON"), "optional MCP environment")
class IdentityTests(unittest.TestCase):
    def setUp(self):
        root = tempfile.TemporaryDirectory()
        self.addCleanup(root.cleanup)
        self.folder = Path(root.name)
        self.python = os.environ["SOUNDBENCH_MCP_PYTHON"]
        self.ip = "192.168.4.23"
        self.original = identity(self.folder, self.python, self.ip)

    def test_v010_unchanged_from_registration_and_ip_move(self):
        original = {k: Path(v).read_bytes() for k, v in self.original.items()}
        first = identity(self.folder, self.python, self.ip, discovery=True)
        self.assertEqual(first, self.original)
        moved = identity(self.folder, self.python, "192.168.4.49", discovery=True)
        self.assertEqual(moved, self.original)
        normal = identity(self.folder, self.python, "192.168.4.49")
        self.assertNotEqual(normal, moved)
        self.assertEqual(original, {k: Path(v).read_bytes() for k, v in self.original.items()})
        Path(first["cert"]).unlink()
        with self.assertRaises(ValueError):
            identity(self.folder, self.python, "192.168.4.49", discovery=True)
        self.assertEqual(Path(first["key"]).read_bytes(), original["key"])

    def _serve(self, cert):
        seen = []

        class Handler(http.server.BaseHTTPRequestHandler):
            def do_GET(self):
                seen.append((self.headers["Host"], self.headers["Authorization"]))
                self.send_response(200)
                self.end_headers()

            def log_message(self, *_args):
                pass

        server = http.server.HTTPServer(("127.0.0.1", 0), Handler)
        self.addCleanup(server.server_close)
        context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        context.load_cert_chain(cert["cert"], cert["key"])
        server.socket = context.wrap_socket(server.socket, server_side=True)
        thread = threading.Thread(
            target=server.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True
        )
        thread.start()
        self.addCleanup(thread.join, 2)
        self.addCleanup(server.shutdown)
        return server.server_port, seen

    def test_kit_after_ip_change_trusts_only_original_host(self):
        initial = identity(self.folder, self.python, self.ip, discovery=True)
        moved = identity(self.folder, self.python, "192.168.4.49", discovery=True)
        url = "https://192.168.4.49:8897/mcp"
        gateway = SimpleNamespace(
            lock=threading.Lock(),
            bind=dict(moved, discovery=True),
            status=lambda: dict(active=True, url=url, tls=True),
        )
        dest = self.folder / "kit"
        with zipfile.ZipFile(io.BytesIO(base64.b64decode(bundle(gateway)["data"]))) as archive:
            self.assertIn("soundbench_discovery.py", archive.namelist())
            self.assertEqual(archive.read("soundbench.crt"), Path(initial["cert"]).read_bytes())
            self.assertNotIn("server.key", archive.namelist())
            archive.extractall(dest)
        config = dest / "soundbench.json"
        self.assertEqual(json.loads(config.read_text())["identity_host"], self.ip)
        instance = Client(config)
        self.assertTrue(instance.discovery)
        self.assertEqual(instance.url, url)
        port, seen = self._serve(initial)
        dial = socket.create_connection
        with (
            patch.object(
                socket, "create_connection", side_effect=lambda addr, t: dial(("127.0.0.1", port), t)
            ),
            patch.object(client, "discover") as lookup,
        ):
            with closing(instance.connection()) as conn:
                conn.request("GET", "/mcp")
                with conn.getresponse() as result:
                    self.assertEqual(result.status, 200)
            self.assertEqual(seen, [("192.168.4.49:8897", None)])
            lookup.assert_not_called()

    def test_real_tls_before_credentials_after_ip_change(self):
        valid, seen = self._serve(self.original)
        other = self.folder / "other"
        other.mkdir()
        wrong, rejected = self._serve(identity(other, self.python, self.ip))
        config = self.folder / "soundbench.json"
        cert = self.folder / "soundbench.crt"
        cert.write_bytes(Path(self.original["cert"]).read_bytes())
        config.write_text(
            json.dumps({"discovery": True, "certificate": cert.name, "identity_host": self.ip})
        )
        ctx = ssl.create_default_context(cafile=cert)
        instance = SimpleNamespace(config=config, host=self.ip, port=8897, context=ctx)
        # Map two private destinations onto actual isolated loopback TLS servers.
        route = {"192.168.4.49": valid, self.ip: wrong}
        dial = socket.create_connection

        def local(address, timeout):
            self.assertIn(address[0], route)
            return dial(("127.0.0.1", route[address[0]]), timeout)

        with (
            patch.object(socket, "create_connection", side_effect=local),
            patch.object(client, "discover", return_value=["192.168.4.49"]) as lookup,
        ):
            with closing(client.connect(instance)) as conn:
                conn.request("GET", "/mcp", headers={"Authorization": "test"})
                with conn.getresponse() as result:
                    self.assertEqual(result.status, 200)
            self.assertEqual(instance.url, "https://192.168.4.49:8897/mcp")
            self.assertEqual(seen, [("192.168.4.49:8897", "test")])
            self.assertFalse(rejected)
            with closing(client.connect(instance)):
                pass
            self.assertEqual(lookup.call_count, 1)
            route["192.168.4.49"] = wrong
            with self.assertRaises(ValueError):
                client.connect(instance)
            self.assertFalse(rejected)
