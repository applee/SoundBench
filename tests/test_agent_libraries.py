"""Only an explicit grant can search linked studios. Attaching one never opens a writable Studio."""

import json
from unittest.mock import patch

from app.agent_keys import AccessDenied
from app.agent_service import AgentService
from app.jobs import Runner
from app.store import Studio
from tests.test_catalog import WorkspaceTest


class LibraryGrantTests(WorkspaceTest):
    def setUp(self):
        super().setUp()
        self.add("远处的钟", project="剧场")
        self.add("山寺的钟", project="")
        self.other = self.base / "previous"
        self.other.mkdir()
        self.source = Studio(self.other)
        self.row = self.source.add(self.wav, dict(title="更鼓", prompt="敲钟", project="旧作"))
        with patch("app.jobs.threading.Thread.start"):
            self.service = AgentService(Runner(self.studio))
        self.api = self.service.api
        self.basic = self.service.manage(dict(action="issue", label="basic", projects=["剧场"]))
        self.before = {f: f.stat().st_mtime_ns for f in self.other.rglob("*")}
        self.link = self.service.manage(dict(action="attach", label="第一季", path=str(self.other)))
        self.grant = self.service.manage(
            dict(action="issue", label="all", projects=["剧场"], scope="generate", all_assets=True)
        )

    def invoke(self, tool, grant=None, **fields):
        return self.api.call((grant or self.grant)["token"], "soundbench_" + tool, fields)

    def test_studio_clients_create_and_share_new_projects_without_elevating_other_keys(self):
        left = self.service.manage(dict(action="issue", scope="studio", label="desktop"))
        right = self.service.manage(dict(action="issue", scope="studio", label="notebook"))
        created = self.invoke("create_project", left, project="新游戏")
        self.assertTrue(created["created"])
        self.assertFalse(self.invoke("create_project", right, project="新游戏")["created"])
        self.assertIn("新游戏", self.invoke("list_projects", right)["projects"])
        self.assertEqual(self.invoke("search_assets", right, project="新游戏")["total"], 0)
        self.assertNotIn("新游戏", self.invoke("list_projects", self.basic)["projects"])
        with self.assertRaises(AccessDenied):
            self.invoke("create_project", self.grant, project="另一个游戏")
        with self.assertRaises(ValueError):
            self.invoke("create_project", left, project="../bad")
        with self.assertRaises(ValueError):
            self.invoke("create_project", left, project="新片", workspace=self.link["id"])
        self.assertTrue((self.root / "projects" / created["id"] / "project.json").is_file())

    def test_empty_project_can_cast_a_preset_without_overwriting_an_existing_voice(self):
        owner = self.service.manage(dict(action="issue", scope="studio", label="desktop"))
        self.invoke("create_project", owner, project="新作")
        preset = dict(project="新作", name="说书人", speaker="uncle_fu")
        voices = self.invoke("list_voices", owner, project="新作")
        self.assertIn("uncle_fu", voices["speakers"])
        with self.assertRaises(AccessDenied):
            self.invoke("create_voice", self.grant, project="剧场", name="说书人", speaker="uncle_fu")
        created = self.invoke("create_voice", owner, **preset)
        self.assertTrue(created["created"])
        again = self.invoke("create_voice", owner, **preset)
        self.assertFalse(again["created"])
        self.assertEqual(created["id"], again["id"])
        for changes in ({"speaker": "vivian"}, {"reference": "local"}, {"speaker": "reference"}):
            with self.assertRaises(ValueError):
                self.invoke("create_voice", owner, **{**preset, **changes})
        self.assertEqual(len(self.invoke("list_voices", owner, project="新作")["profiles"]), 1)

    def test_search_download_and_revocation(self):
        with self.assertRaises(AccessDenied):
            self.invoke("search_library", self.basic)
        with self.assertRaises(AccessDenied):
            self.invoke("generate_voice", project="旧作")
        self.assertNotIn(
            "soundbench_search_library", [t["name"] for t in self.api.tools(self.basic["token"])]
        )
        rows = self.invoke("search_library", q="钟")
        self.assertEqual(rows["total"], 3)
        self.assertEqual(rows["unique_audio"], 1)
        compact = self.invoke("search_library", q="钟", distinct=True)
        self.assertEqual(compact["total"], 1)
        self.assertEqual(compact["records"], 3)
        self.assertEqual(len(compact["items"]), 1)
        self.assertFalse(rows["unavailable"])
        self.assertNotIn(str(self.base), json.dumps(rows))
        linked = self.invoke("search_library", library=self.link["id"], q=self.row["id"], details=True)
        self.assertEqual(linked["items"][0]["prompt"], "敲钟")
        self.assertEqual(linked["items"][0]["project"], "旧作")
        delivery = self.invoke("download_library", library=self.link["id"], ids=[self.row["id"]])
        self.assertEqual(delivery["sha256"], self.row["sha256"])
        chunk = self.invoke("read_chunk", download_id=delivery["download_id"], offset=0)
        self.assertTrue(chunk["eof"])
        self.assertEqual(self.before, {f: f.stat().st_mtime_ns for f in self.other.rglob("*")})
        self.service.manage(dict(action="detach", id=self.link["id"]))
        with self.assertRaises(ValueError):
            self.api.files.resolve(self.grant["token"], delivery["download_id"])
        self.assertEqual(self.invoke("search_library")["total"], 2)
        new = self.service.manage(dict(action="attach", label="另一季", path=str(self.other)))
        self.assertNotEqual(self.link["id"], new["id"])
        self.assertEqual(self.invoke("search_library")["total"], 2)

    def test_unmounted_or_replaced_source_never_silently_changes(self):
        self.assertEqual(self.invoke("search_library")["total"], 3)
        self.other.rename(self.base / "offline")
        report = self.invoke("search_library")
        self.assertEqual(report["total"], 2)
        self.assertEqual(report["unavailable"], [self.link["id"]])
        self.other.mkdir()
        alt = Studio(self.other)
        alt.add(self.wav, dict(title="新片", project="电影"))
        self.assertEqual(self.invoke("search_library")["total"], 2)
        with self.assertRaises(ValueError):
            self.invoke("download_library", library=self.link["id"], ids=[self.row["id"]])
