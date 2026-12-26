"""The capability boundary is the same for every transport and every tool."""

import json
import stat
from unittest.mock import patch

from app.agent_keys import AccessDenied, Keyring
from app.agents import Agents
from app.jobs import Runner
from tests.test_catalog import WorkspaceTest


class AccessTests(WorkspaceTest):
    def setUp(self):
        super().setUp()
        self.one = self.add("鼓声", prompt="战鼓", project="渡口")
        self.two = self.add("琴声", prompt="琴", project="府邸")
        self.common = self.add("钟声", project="")
        with patch("app.jobs.threading.Thread.start"):
            self.api = Agents(Runner(self.studio))
        self.ring = self.api.keys
        self.read = self.ring.issue("Read", ["渡口"])
        self.write = self.ring.issue("Studio", ["渡口", "府邸"], scope="generate")

    def invoke(self, tool, grant=None, **fields):
        return self.api.call((grant or self.read)["token"], "soundbench_" + tool, fields)

    def test_access_is_opt_in_project_bound_and_expiring(self):
        for val in (None, "", self.read["token"] + "x", "other"):
            with self.assertRaises(AccessDenied):
                self.ring.authenticate(val)
        for projects in ([""], ["通用素材"], [], ["未知"], "渡口"):
            with self.assertRaises(ValueError):
                self.ring.issue("bad", projects)
        for args in (dict(scope="root"), dict(hours=0), dict(max_pending=True)):
            with self.assertRaises(ValueError):
                self.ring.issue("bad", ["渡口"], **args)
        self.assertEqual(self.ring.authenticate(self.read["token"])["scope"], "read")
        with patch("app.agent_keys.time.time", return_value=self.read["expires"] + 1):
            with self.assertRaises(AccessDenied):
                self.ring.authenticate(self.read["token"])
        self.assertNotIn("token", json.dumps(self.ring.listing()))
        self.assertNotIn(self.read["token"], self.ring.file.read_text())
        self.assertEqual(stat.S_IMODE(self.ring.file.stat().st_mode), 0o600)
        ring = Keyring(self.studio)
        self.assertEqual(ring.authenticate(self.write["token"])["projects"], ["渡口", "府邸"])
        self.ring.revoke(self.write["id"])
        with self.assertRaises(AccessDenied):
            self.invoke("list_projects", self.write)

    def test_read_tools_never_leak_other_projects_or_paths(self):
        self.assertEqual(self.invoke("list_projects")["projects"], ["渡口"])
        self.assertEqual(self.invoke("list_projects", self.write)["projects"], ["渡口", "府邸"])
        results = self.invoke("search_assets", project="渡口", q="战鼓")
        self.assertEqual(results["total"], 1)
        self.assertEqual(results["items"][0]["id"], self.one["id"])
        item = self.invoke("get_asset", project="渡口", id=self.one["id"])
        self.assertEqual(item["sha256"], self.one["sha256"])
        for out in [
            results,
            item,
            self.invoke("list_models", project="渡口"),
            self.invoke("list_voices", project="渡口"),
        ]:
            data = json.dumps(out, ensure_ascii=False)
            for private in (
                str(self.root),
                self.two["id"],
                "府邸",
                "model_files",
                "snapshot",
                "terms_url",
                "path",
                "reference_text",
            ):
                self.assertNotIn(private, data)
        for row in (self.two, self.common):
            for name in ("get_asset", "download_asset"):
                with self.assertRaises(ValueError):
                    self.invoke(name, project="渡口", id=row["id"])
        with self.assertRaises(AccessDenied):
            self.invoke("search_assets", project="府邸")
        with self.assertRaises(AccessDenied):
            self.invoke("search_assets", project="")
        with self.assertRaises(ValueError):
            self.invoke("search_assets", project="渡口", path="/arbitrary/file")
        self.assertEqual(len(self.studio.jobs), 0)

    def test_write_actions_hidden_and_blocked_and_no_admin_tools(self):
        read = {t["name"] for t in self.api.tools(self.read["token"])}
        full = {t["name"] for t in self.api.tools(self.write["token"])}
        self.assertTrue(read < full)
        for suffix in (
            "generate_sfx",
            "generate_music",
            "generate_voice",
            "retake_voice",
            "cancel_job",
            "retry_job",
            "batch_generate",
        ):
            self.assertIn("soundbench_" + suffix, full - read)
            with self.assertRaises(AccessDenied):
                self.invoke(suffix, project="渡口")
        for suffix in ("stop", "import", "download_model", "set_storage", "delete", "issue_key"):
            self.assertNotIn("soundbench_" + suffix, full)
            with self.assertRaises(ValueError):
                self.invoke(suffix, self.write, project="渡口")
        self.assertFalse(self.studio.jobs)
