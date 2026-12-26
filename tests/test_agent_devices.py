"""Device lifecycle and pairing use empty workspaces and isolated loopback listeners."""

import http.client
import json
import os
import ssl
import sys
import time
import unittest
from concurrent.futures import ThreadPoolExecutor
from unittest.mock import patch

from app.agent_keys import AccessDenied, Keyring
from app.agent_service import AgentService
from app.jobs import Runner
from tests import test_agent_jobs, test_service
from tests.test_catalog import WorkspaceTest


class DeviceTests(WorkspaceTest):
    def setUp(self):
        super().setUp()
        self.item = self.add()
        with patch("app.jobs.threading.Thread.start"):
            self.service = AgentService(Runner(self.studio))
        self.api = self.service.api
        self.manage = self.service.manage
        self.gateway = self.service.gateway
        self.live = self.enterContext(
            patch.object(self.gateway, "status", return_value={"active": True})
        )

    def request(self, action="begin", **params):
        return self.gateway.pairing.request({"action": action, **params}, "127.0.0.1", self.api)

    def poll(self, req):
        return self.request("poll", secret=req["secret"])

    def test_closed_by_default_expiry_and_no_self_approval(self):
        with self.assertRaises(AccessDenied):
            self.request(label="test")
        until = self.manage(dict(action="pair_open"))["until"]
        with self.assertRaises(ValueError):
            self.request(label="untrusted", scope="studio")
        with self.assertRaises(ValueError):
            self.request("pair_approve", label="untrusted")
        req = self.request(label="开发机")
        self.assertRegex(req["code"], "^[A-Z]{4}-[A-Z]{4}$")
        self.assertGreaterEqual(len(req["secret"]), 43)
        self.assertLessEqual(req["expires"], until)
        self.assertEqual(self.poll(req), {"state": "waiting"})
        result = self.service.status()
        self.assertEqual(result["pairing"]["requests"][0]["code"], req["code"])
        self.assertNotIn(req["secret"], json.dumps(result))
        self.assertNotIn(req["secret"], str(vars(self.gateway.pairing)))
        with patch("app.agent_devices.time.time", return_value=until + 1):
            self.assertEqual(self.service.status()["pairing"], dict(until=0, requests=[]))
            with self.assertRaises(AccessDenied):
                self.poll(req)
        self.assertFalse(self.api.keys.listing())
        self.live.return_value = {"active": False}
        with self.assertRaises(ValueError):
            self.manage(dict(action="pair_open"))

    def test_deny_close_ratelimit_and_atomic_redeem(self):
        self.manage(dict(action="pair_open"))
        req = self.request(label="拒绝")
        self.manage(dict(action="pair_deny", code=req["code"]))
        self.assertEqual(self.poll(req), dict(state="denied"))
        req = self.request(label="先关闭")
        self.manage(dict(action="pair_approve", code=req["code"], label="主机", scope="studio"))
        self.manage(dict(action="pair_close"))
        with self.assertRaises(AccessDenied):
            self.poll(req)
        self.assertFalse(self.api.keys.listing())
        self.manage(dict(action="pair_open"))
        req = self.request(label="同一设备")
        grant = dict(action="pair_approve", code=req["code"], label="可信设备", projects=["剧场"])
        self.assertNotIn("token", self.manage(grant))
        with self.assertRaises(ValueError):
            self.manage(grant)

        def attempt(_):
            try:
                return self.poll(req)
            except AccessDenied:
                return {"state": "denied"}

        with ThreadPoolExecutor(max_workers=4) as pool:
            rows = list(pool.map(attempt, range(4)))
        self.assertEqual(sum(row["state"] == "approved" for row in rows), 1)
        self.assertEqual(len(self.api.keys.listing()), 1)
        with self.assertRaisesRegex(ValueError, "频繁"):
            for i in range(18):
                self.request(label=f"workstation {i}")

    def test_renewal_requires_original_credential_and_exact_approval(self):
        first = self.manage(dict(action="issue", label="A", projects=["剧场"], hours=1))
        second = self.manage(dict(action="issue", label="B", scope="studio"))
        with patch("app.agent_keys.time.time", return_value=first["expires"] + 20):
            self.manage(dict(action="pair_open"))
            with self.assertRaises(AccessDenied):
                self.api.keys.authenticate(first["token"])
            with self.assertRaises(AccessDenied):
                self.request(label="A", renew_token=first["token"][:24] + second["token"][24:])
            with self.assertRaises(ValueError):
                self.request(label="A", renew_id=first["id"])
            fresh = self.request(label="New")
            with self.assertRaises(ValueError):
                self.manage(dict(action="pair_approve", id=first["id"], code=fresh["code"]))
            req = self.request(label="A", renew_token=first["token"])
            stale = self.request(label="A", renew_token=first["token"])
            snapshot = self.service.status()
            self.assertNotIn(first["token"], json.dumps(snapshot))
            self.assertNotIn(first["token"], str(vars(self.gateway.pairing)))
            self.assertEqual(snapshot["pairing"]["requests"][-1]["renew_id"], first["id"])
            for wrong in [
                dict(id=second["id"]),
                dict(scope="studio", label="elevated"),
                dict(id=first["id"], scope="studio"),
            ]:
                with self.assertRaises(ValueError):
                    self.manage(dict(action="pair_approve", code=req["code"], **wrong))
            self.manage(dict(action="pair_approve", id=first["id"], code=req["code"]))
            with self.assertRaises(AccessDenied):
                self.gateway.pairing.request(
                    dict(action="poll", secret=req["secret"]), "127.0.0.2", self.api
                )
            self.assertEqual(self.api.keys.authenticate(self.poll(req)["token"])["id"], first["id"])
            self.assertEqual(self.poll(stale), {"state": "denied"})
            with self.assertRaises(ValueError):
                self.manage(dict(action="pair_approve", id=first["id"], code=stale["code"]))
            with self.assertRaises(AccessDenied):
                self.request(label="A", renew_token=first["token"])

    def test_abandoned_renewal_never_breaks_an_existing_device(self):
        original = self.manage(dict(action="issue", label="laptop", scope="studio"))
        self.manage(dict(action="pair_open"))
        req = self.request(label="laptop", renew_token=original["token"])
        self.manage(dict(action="pair_approve", code=req["code"], id=original["id"]))
        before = self.api.keys.file.read_bytes()
        with patch("app.agent_devices.time.monotonic", return_value=time.monotonic() + 301):
            with self.assertRaises(AccessDenied):
                self.poll(req)
        self.assertEqual(self.api.keys.file.read_bytes(), before)
        self.assertEqual(self.api.keys.authenticate(original["token"])["scope"], "studio")

    def test_half_written_activity_never_breaks_access_or_exposes_unknown_fields(self):
        device = self.manage(dict(action="issue", label="laptop", scope="studio"))
        (self.api.keys.file.parent / "activity.json").write_text(
            json.dumps({device["id"]: dict(last_seen=-10, calls="invalid", unknown="omit")})
        )
        keys = Keyring(self.studio)
        self.assertEqual(keys.listing()[0]["calls"], 0)
        keys.observe(device["token"], "soundbench_list_projects")
        state = Keyring(self.studio).listing()[0]
        self.assertEqual(state["calls"], 1)
        self.assertNotIn("omit", (self.api.keys.file.parent / "activity.json").read_text())

    def test_legacy_credential_rename_pause_and_revocation(self):
        original = self.manage(dict(action="issue", label="原机", projects=["剧场"]))
        token = original["token"]
        uid = original["id"]
        path = self.api.keys.file
        before = path.read_bytes()
        old = Keyring(self.studio)
        old.authenticate(token)
        self.assertEqual(path.read_bytes(), before)
        receipt = self.api.call(
            token, "soundbench_download_asset", dict(project="剧场", id=self.item["id"])
        )
        self.manage(dict(action="rename", id=uid, label="书房"))
        self.assertEqual(self.api.keys.authenticate(token)["label"], "书房")
        self.manage(dict(action="pause", id=uid))
        self.assertTrue(Keyring(self.studio).listing()[0]["paused"])
        with self.assertRaises(AccessDenied):
            self.api.tools(token)
        self.manage(dict(action="resume", id=uid))
        self.api.keys.authenticate(token)
        with self.assertRaises(ValueError):
            self.api.files.resolve(token, receipt["download_id"])
        self.manage(dict(action="pair_open"))
        req = self.request(label="换机", renew_token=token)
        self.manage(dict(action="pair_approve", code=req["code"], id=uid, hours=12))
        self.manage(dict(action="revoke", id=uid))
        self.assertEqual(self.poll(req), dict(state="denied"))
        self.assertEqual(Keyring(self.studio).listing(), [])
        with self.assertRaises(AccessDenied):
            self.api.keys.authenticate(token)


class RenewalTests(unittest.TestCase):
    setUp = test_agent_jobs.JobTests.setUp
    setup_model = test_agent_jobs.JobTests.setup_model
    call = test_agent_jobs.JobTests.call

    def test_approved_renewal_preserves_ownership_scope_and_dedupe(self):
        job = self.call("generate_sfx", **self.req)
        service = AgentService(self.runner)
        service._api = self.api
        with patch.object(service.gateway, "status", return_value={"active": True}):
            service.manage(dict(action="pair_open"))

            def request(**data):
                return service.gateway.pairing.request(data, "127.0.0.1", self.api)

            device = request(action="begin", label="a", renew_token=self.a["token"])
            service.manage(dict(action="pair_approve", id=self.a["id"], code=device["code"], hours=720))
            self.assertEqual(self.call("get_job", id=job["id"])["id"], job["id"])
            renewal = request(action="poll", secret=device["secret"])
        with self.assertRaises(AccessDenied):
            self.call("get_job", id=job["id"])
        grant = Keyring(self.db).authenticate(renewal["token"])
        for k in ["id", "scope", "projects", "max_pending", "created"]:
            self.assertEqual(grant[k], self.a[k])
        self.assertGreater(grant["expires"], self.a["expires"])
        self.assertEqual(self.call("get_job", renewal, id=job["id"])["id"], job["id"])
        job2 = self.call("generate_sfx", renewal, **self.req)
        self.assertTrue(job2["replayed"])
        self.assertEqual(job2["id"], job["id"])
        self.assertEqual(len(self.db.jobs), 1)
        self.api.keys.revoke(grant["id"])
        different = self.api.keys.issue("a", ["Demo"], scope="generate")
        with self.assertRaises(ValueError):
            self.call("get_job", different, id=job["id"])


class PairProtocolTests(WorkspaceTest):
    command = test_service.ServiceTests.command
    cli = test_service.ServiceTests.cli
    get = test_service.ServiceTests.get
    stop = test_service.ServiceTests.stop

    def setUp(self):
        super().setUp()
        self.add()
        self.port = test_service.free_port()
        self.env = dict(
            os.environ,
            SOUNDBENCH_PORT=str(self.port),
            SOUNDBENCH_DATA=str(self.base),
            SOUNDBENCH_HOME=str(self.root),
            SOUNDBENCH_MODELS=str(self.base / "none"),
            SOUNDBENCH_PYTHON=sys.executable,
        )
        self.addCleanup(self.stop)

    def test_pause_resume_and_revoke_guard_linked_operations(self):
        from app.store import Studio

        other = self.base / "second"
        other.mkdir()
        source = Studio(other)
        item = source.add(self.wav, dict(title="drum", project="Audio"))
        peer_port = test_service.free_port()
        peer = dict(self.env, SOUNDBENCH_HOME=str(other), SOUNDBENCH_PORT=str(peer_port))
        self.command("service", "start", env=peer)
        self.addCleanup(self.command, "service", "stop", env=peer)
        link = self.cli(
            "mcp", "attach", "--name", "Peer", "--path", str(other), "--port", str(peer_port)
        )
        self.cli("mcp", "issue", "--name", "desktop", "--scope", "studio", "--out", "client.token")
        token = (self.base / "client.token").read_text().strip()
        headers = {
            "X-SoundBench": "1",
            "X-SoundBench-Instance": self.get("ping")["instance"],
            "Content-Type": "application/json",
        }
        device = self.get("agents")["keys"][0]["id"]

        def call(status):
            return self.get(
                "agent-bridge",
                post=dict(
                    action="call",
                    name="soundbench_download_asset",
                    arguments=dict(workspace=link["id"], project="Audio", id=item["id"]),
                ),
                headers={**headers, "Authorization": "Bearer " + token},
                status=status,
            )

        receipt = call(200)
        self.assertEqual(receipt["sha256"], item["sha256"])
        self.get("agents", headers=headers, post=dict(action="pause", id=device))
        call(403)
        self.get("agents", headers=headers, post=dict(action="resume", id=device))
        self.get(
            "agent-bridge",
            post=dict(action="file", download_id=receipt["download_id"]),
            headers={**headers, "Authorization": "Bearer " + token},
            status=400,
        )
        self.assertEqual(call(200)["sha256"], item["sha256"])
        self.cli("mcp", "revoke", device)
        call(403)
        self.assertTrue((other / "library" / (item["id"] + ".wav")).exists())

    @unittest.skipUnless(os.environ.get("SOUNDBENCH_MCP_PYTHON"), "optional MCP environment")
    def test_https_end_to_end_and_activity(self):
        port = test_service.free_port()
        self.cli("mcp", "start", "--self-signed", "--port", str(port))
        crt = self.root / "runtime/agents/tls/127.0.0.1/server.crt"
        context = ssl.create_default_context(cafile=crt)
        headers = {
            "X-SoundBench": "1",
            "X-SoundBench-Instance": self.get("ping")["instance"],
            "Content-Type": "application/json",
        }

        def manage(**actions):
            return self.get("agents", post=actions, headers=headers)

        def post(data, status=200, path="/pair", **extra):
            conn = http.client.HTTPSConnection("127.0.0.1", port, timeout=10, context=context)
            try:
                conn.request(
                    "POST", path, json.dumps(data), {"Content-Type": "application/json", **extra}
                )
                r = conn.getresponse()
                body = r.read()
                self.assertEqual(r.status, status)
                if path == "/pair":
                    self.assertEqual(r.getheader("Cache-Control"), "no-store")
                if status == 200:
                    return json.loads(body)
            finally:
                conn.close()

        begin = dict(action="begin", label="Game Dev")
        post(begin, 403)
        post(dict(action="pair_open"), 404, path="/api/agents")
        manage(action="pair_open")
        post(begin, 403, Origin="https://example.org")
        post(begin, 403, Host="wrong")
        post(begin, 400, path="/pair?a=1")
        post(dict(begin, scope="studio"), 400)
        post(dict(action="pair_approve"), 400)
        post(dict(begin, label="x" * 4096), 413)
        device = post(begin)
        self.assertNotIn(device["secret"], json.dumps(self.get("agents")))
        poll = dict(action="poll", secret=device["secret"])
        self.assertEqual(post(poll), dict(state="waiting"))
        manage(
            action="pair_approve", code=device["code"], scope="read", projects=["剧场"], label="开发机"
        )
        grant = post(poll)
        self.assertEqual(grant["state"], "approved")
        post(poll, 403)
        bearer = {
            "Authorization": "Bearer " + grant["token"],
            "Accept": "application/json, text/event-stream",
        }
        data = dict(
            jsonrpc="2.0",
            id=1,
            method="tools/call",
            params=dict(name="soundbench_list_projects", arguments={}),
        )
        listing = post(data, path="/mcp", **bearer)
        self.assertEqual(listing["result"]["structuredContent"]["projects"], ["剧场"])
        status = self.get("agents")["keys"][0]
        self.assertGreater(status["last_seen"], 0)
        self.assertEqual(status["last_action"], "soundbench_list_projects")
        self.assertEqual(status["calls"], 1)
        manage(action="pause", id=status["id"])
        post(data, 401, path="/mcp", **bearer)
        manage(action="resume", id=status["id"])
        self.assertIn("result", post(data, path="/mcp", **bearer))
        renewal = post(dict(begin, renew_token=grant["token"]))
        pending = self.get("agents")["pairing"]["requests"]
        self.assertEqual(pending[0]["renew_id"], status["id"])
        self.assertNotIn(grant["token"], json.dumps(pending))
        manage(action="pair_approve", code=renewal["code"], id=status["id"], hours=96)
        renewed = post(dict(action="poll", secret=renewal["secret"]))
        post(data, 401, path="/mcp", **bearer)
        bearer["Authorization"] = "Bearer " + renewed["token"]
        self.assertIn("result", post(data, path="/mcp", **bearer))
        manage(action="revoke", id=status["id"])
        post(data, 401, path="/mcp", **bearer)
        post(dict(begin, renew_token=renewed["token"]), 403)
        for _ in range(6):
            post(begin)
        post(begin, 429)
        self.cli("mcp", "stop")
        self.assertEqual(self.get("agents")["pairing"], dict(until=0, requests=[]))
        for f in (self.root / "runtime").rglob("*"):
            if f.is_file() and f.suffix in {".json", ".log"}:
                self.assertNotIn(grant["token"], f.read_text())
                self.assertNotIn(device["secret"], f.read_text())
                self.assertNotIn(renewed["token"], f.read_text())
                self.assertNotIn(renewal["secret"], f.read_text())
