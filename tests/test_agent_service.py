"""Transport isolation and private credential lifecycle with an empty model directory."""

import http.client
import json
import os
import stat
import sys
import unittest

from tests import test_service
from tests.test_catalog import WorkspaceTest


class AgentServiceTests(WorkspaceTest):
    command = test_service.ServiceTests.command
    cli = test_service.ServiceTests.cli
    get = test_service.ServiceTests.get
    stop = test_service.ServiceTests.stop

    def setUp(self):
        super().setUp()
        self.item = self.add()
        self.add("雪", "电影")
        self.port = test_service.free_port()
        self.env = dict(
            os.environ,
            SOUNDBENCH_DATA=str(self.base),
            SOUNDBENCH_HOME=str(self.root),
            SOUNDBENCH_MODELS=str(self.base / "none"),
            SOUNDBENCH_PORT=str(self.port),
            SOUNDBENCH_PYTHON=sys.executable,
        )
        self.addCleanup(self.stop)
        self.key = self.base / "client.token"

    def issue(self):
        return self.cli("mcp", "issue", "--name", "渲染机", "--project", "剧场", "--out", self.key.name)

    def test_off_by_default_credential_never_reappears(self):
        status = self.cli("mcp", "status")
        self.assertFalse(status["active"])
        self.assertEqual(status["keys"], [])
        self.assertEqual(set(status["projects"]), {"剧场", "电影"})
        self.get("agents", post=dict(action="issue", label="Test", projects=["剧场"]), status=403)
        cred = self.issue()
        self.assertEqual(cred["scope"], "read")
        self.assertNotIn("token", cred)
        self.assertEqual(stat.S_IMODE(self.key.stat().st_mode), 0o600)
        original = self.key.read_text().strip()
        self.assertTrue(original.startswith("sb_"))
        self.command(
            "soundbench",
            "mcp",
            "issue",
            "--name",
            "X",
            "--project",
            "剧场",
            "--out",
            self.key.name,
            ok=False,
        )
        self.stop()
        status = self.cli("mcp", "status")
        self.assertEqual(len(status["keys"]), 1)
        self.assertNotIn(original, json.dumps(status))
        self.assertEqual(self.key.read_text().strip(), original)
        self.assertEqual(self.cli("mcp", "revoke", cred["id"])["revoked"], cred["id"])
        self.assertEqual(self.cli("mcp", "status")["keys"], [])
        for path in (self.root / "runtime").rglob("*"):
            if path.is_file() and path.suffix in (".log", ".json"):
                self.assertNotIn(original, path.read_text())

    def test_reject_wildcards_plaintext_lan_and_public_bind(self):
        for host in ("0.0.0.0", "127.0.0.2", "::", "192.168.1.10", "8.8.8.8", "localhost"):
            self.command("soundbench", "mcp", "start", "--host", host, ok=False)
        self.assertFalse(self.cli("mcp", "status")["active"])

    @unittest.skipUnless(os.environ.get("SOUNDBENCH_MCP_PYTHON"), "optional MCP environment")
    def test_gateway_auth_and_download(self):
        cred = self.issue()
        token = self.key.read_text().strip()
        port = test_service.free_port()
        status = self.cli("mcp", "start", "--port", str(port))
        self.assertTrue(status["active"])
        self.assertEqual(status["url"], f"http://127.0.0.1:{port}/mcp")

        def call(path="/mcp", *, method="GET", auth=True, headers=None, data=None, expected=200):
            conn = http.client.HTTPConnection("127.0.0.1", port, timeout=10)
            try:
                hdr = {
                    "Accept": "application/json, text/event-stream",
                    "Content-Type": "application/json",
                }
                if auth:
                    hdr["Authorization"] = "Bearer " + token
                hdr.update(headers or {})
                conn.request(method, path, json.dumps(data) if data else None, hdr)
                r = conn.getresponse()
                body = r.read()
                self.assertEqual(r.status, expected, msg=body[:100])
                return body
            finally:
                conn.close()

        call(auth=False, expected=401)
        call(headers={"Host": "untrusted.tld"}, expected=403)
        call(headers={"Origin": "https://example.org"}, expected=403)
        call("/api/agents", expected=404)
        call("/api/shutdown", method="POST", expected=404)
        call("/mcp?token=dummy", expected=400)

        def rpc(name, args):
            msg = dict(
                jsonrpc="2.0",
                id=1,
                method="tools/call",
                params=dict(name="soundbench_" + name, arguments=args),
            )
            return json.loads(call(method="POST", data=msg))["result"]

        self.assertEqual(rpc("list_projects", {})["structuredContent"]["projects"], ["剧场"])
        ticket = rpc("download_asset", dict(project="剧场", id=self.item["id"]))["structuredContent"]
        self.assertEqual(call(ticket["path"]), self.wav.read_bytes())
        call(ticket["path"], auth=False, expected=401)
        self.cli("mcp", "revoke", cred["id"])
        call(ticket["path"], expected=401)
        call(expected=401)
        self.assertFalse(self.cli("mcp", "stop")["active"])
        self.assertEqual(self.get("ping")["app"], "SoundBench")

    @unittest.skipUnless(os.environ.get("SOUNDBENCH_MCP_PYTHON"), "optional MCP environment")
    def test_https_pairing_kit_and_service_restart(self):
        import subprocess
        import zipfile

        self.cli("mcp", "issue", "--name", "测试机", "--scope", "studio", "--out", self.key.name)
        port = test_service.free_port()
        status = self.cli("mcp", "start", "--self-signed", "--port", str(port))
        self.assertTrue(status["tls"])
        kit = self.base / "client.zip"
        self.cli("mcp", "kit", "--out", str(kit))
        with zipfile.ZipFile(kit) as z:
            self.assertEqual(
                set(z.namelist()),
                {
                    "soundbench_client.py",
                    "soundbench_projects.py",
                    "soundbench_install.py",
                    "soundbench_discovery.py",
                    "skills/soundbench/SKILL.md",
                    "skills/soundbench/agents/openai.yaml",
                    "Connect.cmd",
                    "Connect.command",
                    "binding.md",
                    "soundbench.crt",
                    "soundbench.json",
                    "README.md",
                },
            )
            self.assertTrue((z.getinfo("Connect.command").external_attr >> 16) & 0o100)
            for f in z.namelist():
                self.assertNotIn(self.key.read_bytes().strip(), z.read(f))
                self.assertNotIn(b"PRIVATE KEY", z.read(f))
            z.extractall(self.base)
        self.key.rename(self.base / "soundbench.token")

        def doctor():
            return subprocess.run(
                [sys.executable, "soundbench_client.py", "doctor"],
                env=self.env,
                cwd=self.base,
                timeout=10,
                capture_output=True,
                text=True,
            )

        d = doctor()
        self.assertEqual(d.returncode, 0, d.stderr)
        self.assertEqual(json.loads(d.stdout)["scope"], "studio")
        self.stop()
        self.assertNotEqual(doctor().returncode, 0)
        self.assertFalse(self.cli("mcp", "status")["active"])
        self.cli("mcp", "start", "--self-signed", "--port", str(port))
        self.assertEqual(doctor().returncode, 0)

    @unittest.skipUnless(os.environ.get("SOUNDBENCH_MCP_PYTHON"), "optional MCP environment")
    def test_installed_pair_and_renew_via_cli(self):
        import contextlib
        import io
        import zipfile
        from argparse import Namespace
        from unittest.mock import patch

        import soundbench_client as connector

        self.cli("mcp", "start", "--self-signed", "--port", str(test_service.free_port()))
        kit = self.base / "client.zip"
        self.cli("mcp", "kit", "--out", str(kit))
        source = self.base / "kit"
        with zipfile.ZipFile(kit) as z:
            z.extractall(source)
        args = Namespace(
            config=source / "soundbench.json",
            name="studio",
            label="测试开发机",
            repair=False,
            skill=False,
            renew=False,
        )
        install = connector.installer
        log = io.StringIO()
        original = connector.Client.pair_request

        def approve(client, params):
            reply = original(client, params)
            if params["action"] == "begin":
                code = reply["code"]
                if "renew_token" in params:
                    self.cli("mcp", "pair-renew", code, params["renew_token"][3:23])
                else:
                    self.cli("mcp", "pair-approve", code, "--name", args.label, "--scope", "studio")
            return reply

        with (
            patch.dict(os.environ, {}),
            patch.object(install, "clients_root", return_value=self.base / "profiles"),
            patch.object(install, "codex_path", return_value=None),
            patch.object(connector.Client, "pair_request", approve),
            contextlib.redirect_stdout(log),
            contextlib.redirect_stderr(log),
        ):
            self.cli("mcp", "pair-open")
            install.install(connector.Client, args)
            client = connector.Client(install.folder("studio") / "soundbench.json")
            first = client.token()
            self.cli("mcp", "pair-close")
            install.install(connector.Client, args)
            self.assertEqual(first, client.token())
            args.renew = True
            self.cli("mcp", "pair-open")
            install.install(connector.Client, args)
            self.assertEqual(first[:23], client.token()[:23])
            self.assertNotEqual(first, client.token())
            self.assertNotIn(first, log.getvalue())
            self.assertNotIn(client.token(), log.getvalue())
            self.assertEqual(len(self.cli("mcp", "status")["keys"]), 1)

    def test_local_linked_workspace_and_detach(self):
        from app.store import Studio

        other = self.base / "other"
        other.mkdir()
        studio = Studio(other)
        new = studio.add(self.wav, dict(title="音轨", project="剧场"))
        port = test_service.free_port()
        peer = dict(self.env, SOUNDBENCH_HOME=str(other), SOUNDBENCH_PORT=str(port))
        self.command("service", "start", env=peer)
        self.addCleanup(self.command, "service", "stop", env=peer)
        link = self.cli("mcp", "attach", "--name", "第二库", "--path", str(other), "--port", str(port))
        self.cli("mcp", "issue", "--name", "测试机", "--scope", "studio", "--out", self.key.name)
        ping = self.get("ping")
        headers = {
            "Content-Type": "application/json",
            "X-SoundBench": "1",
            "X-SoundBench-Instance": ping["instance"],
            "Authorization": "Bearer " + self.key.read_text().strip(),
        }

        def call(name, code=200, **kwargs):
            return self.get(
                "agent-bridge",
                post=dict(
                    action="call",
                    name="soundbench_" + name,
                    arguments=dict(workspace=link["id"], **kwargs),
                ),
                headers=headers,
                status=code,
            )

        project = call("create_project", project="归途")
        self.assertTrue(project["created"])
        self.assertFalse((self.root / "projects" / project["id"]).exists())
        self.assertEqual(call("search_assets", project="剧场")["items"][0]["id"], new["id"])
        ticket = call("download_asset", project="剧场", id=new["id"])
        self.assertEqual(ticket["sha256"], new["sha256"])
        self.command("service", "stop", env=peer)
        listing = self.cli("mcp", "status")["libraries"]
        self.assertTrue(listing[1]["available"])
        self.assertFalse(listing[1]["writable"])
        self.cli("mcp", "detach", link["id"])
        call("create_project", 403, project="不可写")
        self.get(
            "agent-bridge",
            post=dict(action="file", download_id=ticket["download_id"]),
            headers=headers,
            status=400,
        )

    @unittest.skipUnless(os.environ.get("SOUNDBENCH_MCP_PYTHON"), "optional MCP environment")
    def test_interoperability_with_sdk_and_parallel_clients(self):
        import subprocess
        import zipfile

        self.issue()
        self.key.rename(self.base / "read.token")
        self.cli("mcp", "issue", "--name", "studio", "--scope", "studio", "--out", "studio.token")
        self.cli("mcp", "start", "--self-signed", "--port", str(test_service.free_port()))
        self.cli("mcp", "kit", "--out", "client.zip")
        with zipfile.ZipFile(self.base / "client.zip") as archive:
            archive.extractall(self.base)
        proc = subprocess.run(
            [
                self.env["SOUNDBENCH_MCP_PYTHON"],
                "-B",
                str(test_service.BASE / "tests/mcp_protocol_check.py"),
            ],
            cwd=self.base,
            env=self.env,
            capture_output=True,
            text=True,
            timeout=45,
        )
        self.assertEqual(proc.returncode, 0, proc.stderr[-750:])
        self.assertNotIn("禁止", self.cli("projects"))
        self.assertIn("通关", self.cli("projects"))

    def test_cold_start_probe_waits_for_a_slow_library(self):
        import threading
        import time
        from http.server import BaseHTTPRequestHandler, HTTPServer
        from unittest.mock import patch

        from app import control

        class SlowStudio(BaseHTTPRequestHandler):
            def do_GET(self):
                time.sleep(4.2)
                self.send_response(200)
                self.end_headers()
                try:
                    self.wfile.write(b'{"app":"SoundBench","instance":"test-startup"}')
                except BrokenPipeError:
                    pass

            def log_message(self, *args):
                pass

        with (
            HTTPServer(("127.0.0.1", 0), SlowStudio) as server,
            patch.object(control, "PORT", server.server_port),
            patch.object(control, "instance", return_value="test-startup"),
            patch.object(control.subprocess, "Popen") as launch,
        ):
            launch.return_value.poll.return_value = None
            inbound = threading.Thread(target=server.handle_request, daemon=True)
            inbound.start()
            try:
                control.launch(self.studio.runtime)
                launch.assert_called_once()
            finally:
                inbound.join(timeout=6)
