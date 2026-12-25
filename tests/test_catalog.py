"""Portable catalog tests use tiny, locally synthesized sounds."""

import hashlib
import json
import shutil
import struct
import unittest
import wave
from pathlib import Path
from tempfile import TemporaryDirectory

from app.store import Studio


class WorkspaceTest(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.base = Path(tmp.name)
        self.root = self.base / "work"
        self.root.mkdir()
        self.wav = self.base / "tone.wav"
        with wave.open(str(self.wav), "wb") as f:
            f.setparams((1, 2, 16000, 0, "NONE", "not compressed"))
            f.writeframes(struct.pack("<hh", 300, -300) * 800)
        self.studio = Studio(self.root)

    def add(self, title="衣袖", project="剧场", **values):
        return self.studio.add(self.wav, dict(title=title, project=project, **values))


class CatalogTests(WorkspaceTest):
    def test_portable_asset_roundtrip(self):
        item = self.add(prompt="雨天的布料", caption="Wet fabric", seed=0)
        self.assertEqual(item.get("sha256"), hashlib.sha256(self.wav.read_bytes()).hexdigest())
        self.assertTrue(item["project_id"])
        manifest = json.loads((self.root / "workspace.json").read_text())
        self.assertEqual(manifest["schema"], 1)
        moved = self.base / "moved"
        shutil.copytree(self.root, moved, ignore=shutil.ignore_patterns("index"))
        studio = Studio(moved)
        self.assertEqual(studio.get(item["id"]), item)
        self.assertEqual(studio.search(q="雨天")["total"], 1)
        self.assertEqual(studio.search(q="wet FABRIC")["total"], 1)
        self.assertEqual(studio.search(q="0", field="seed")["total"], 1)
        self.assertNotIn(str(self.root), json.dumps(studio.detail(item["id"])))
        self.assertTrue(studio.index.path.is_file())

    def test_short_chinese_literal_and_filters(self):
        a = self.add(
            "拔剑",
            kind="generated",
            prompt="月下挥剑破风",
            caption="Fast blade WHOOSH",
            seed=4012,
            batch="11111111111111111111",
        )
        self.add("破浪", prompt="风", seed=40123)
        self.add("长剑", project="")
        self.studio.update(dict(id=a["id"], favorite=True, projects=["巡演"]))
        search = self.studio.search
        for q in ("破风", "剑破风", "FAST blade", "whoosh", a["id"], "11111111111111111111"):
            with self.subTest(q=q):
                self.assertEqual([row["id"] for row in search(q=q)["items"]], [a["id"]])
        self.assertEqual(search(q="剑")["total"], 2)
        self.assertEqual(search(q="4012", field="seed")["total"], 1)
        self.assertEqual(search(q="4012", field="prompt")["total"], 0)
        self.assertEqual(search(q="WHOOSH", field="prompt")["total"], 1)
        self.assertEqual(search(q="剑", project="巡演", favorite=True, kind="generated")["total"], 1)
        self.assertEqual(search(project="")["total"], 1)
        self.assertEqual(search(q="破浪", project="巡演")["total"], 0)
        for q in ['"hello*', ' OR "x%', "%%", "()(NEAR)", "tags:*"]:
            self.assertEqual(search(q=q)["total"], 0)
        self.assertEqual(search()["total"], 3, "关联同一原声不应重复计数")
        self.assertEqual(search(q="拔剑", kind="import")["total"], 0)

    def test_model_and_verified_revision_are_searchable_without_partial_numeric_hits(self):
        a = self.add("Wind", model="test-a", revision="11" * 20, weights_sha256="33" * 32)
        self.add("Wind other", model="test-b")
        for q in ("11" * 20, "33" * 32):
            self.assertEqual([i["id"] for i in self.studio.search(q=q)["items"]], [a["id"]])
        self.assertEqual(self.studio.search(q="11")["total"], 0)
        self.assertEqual(self.studio.search(q="wind", model="test-a")["total"], 1)

    def test_variant_number_matches_titles_not_random_ids_or_seed_fragments(self):
        self.add("候选 01")
        other = self.add("候选 02", batch="0123456789abcdefabcd", seed=5012, revision="01cc")
        results = self.studio.search(q="候选 01")
        self.assertEqual([i["title"] for i in results["items"]], ["候选 01"])
        for value in (other["id"], other["batch"], other["sha256"], "5012"):
            self.assertIn(other["id"], [i["id"] for i in self.studio.search(q=value)["items"]])

    def test_bounded_list_and_incremental_updates(self):
        ids = {self.add(str(n))["id"] for n in range(5)}
        pages = [self.studio.search(limit=2, offset=n) for n in (0, 2, 4)]
        self.assertEqual([len(p["items"]) for p in pages], [2, 2, 1])
        self.assertEqual({i["id"] for p in pages for i in p["items"]}, ids)
        self.assertNotIn("peaks", pages[0]["items"][0])
        for options in [dict(limit=0), dict(limit=5000), dict(offset=-1), dict(field=";delete")]:
            with self.assertRaises(ValueError):
                self.studio.search(**options)
        name = ids.pop()
        self.studio.update({"id": name, "title": "神秘音色"})
        self.assertEqual(self.studio.search(q="神秘")["total"], 1)
        self.assertEqual(Studio(self.root).search(q="神秘")["total"], 1)

    def test_project_metadata_and_edits_are_independent(self):
        item = self.add()
        self.assertIn("project_id", item)
        key = item["id"]
        self.studio.update(dict(id=key, projects=["街道"]))
        self.studio.annotate(
            key,
            "剧场",
            {
                "collection": "道具",
                "role": "团长",
                "action": "开幕",
                "notes": "短一点",
                "tags": ["室内", "金属"],
                "edit": {"start": 0.01, "end": 0.05},
            },
        )
        self.studio.annotate(
            key, "街道", {"collection": "群众", "role": "路人", "edit": {"gain_db": 3}}
        )
        db = Studio(self.root)
        self.assertEqual(db.detail(key, "街道")["edit"], {"gain_db": 3})
        self.assertEqual(db.detail(key, "剧场")["edit"]["end"], 0.05)
        self.assertEqual(db.search(project="街道", q="团长")["total"], 0)
        self.assertEqual(db.search(q="团长", collection="道具")["total"], 1)
        self.assertEqual(db.search(q="金属", field="tags")["total"], 1)
        self.assertEqual(db.search(q="路人")["items"][0]["view_project"], "街道")
        self.assertEqual(db.search(project="街道", collection="群众")["total"], 1)
        self.assertEqual(len(list(db.library.glob("*.wav"))), 1)
        with self.assertRaises(ValueError):
            db.annotate(key, "不存在", {"tags": ["bad"]})
        with self.assertRaises(ValueError):
            db.annotate(key, "剧场", {"edit": {"start": 1}})
        db.update(dict(id=key, projects=[]))
        self.assertEqual(db.search(q="路人")["total"], 0)
        db.update(dict(id=key, projects=["街道"]))
        self.assertEqual(db.detail(key, "街道")["role"], "路人")

    def test_relationships_are_traversable_after_rebuild(self):
        a = self.add("石砖", kind="generated", prompt="stone")
        b = self.add("水花", kind="generated", prompt="water")
        c = self.add("石头落水", parents=[a["id"], b["id"]], refs=["mix/recipe.json"])
        self.studio.annotate(
            c["id"],
            "剧场",
            {
                "target": "sounds/pond.wav",
                "events": [{"clip": "test-01", "time": 1.95, "cue": "pond_splash", "frame": 117}],
                "beds": ["test-02"],
            },
        )
        self.studio.reindex()
        db = Studio(self.root)
        detail = db.detail(c["id"])
        self.assertEqual({p["id"] for p in detail["sources"]}, {a["id"], b["id"]})
        self.assertEqual(db.detail(a["id"])["outputs"][0]["id"], c["id"])
        self.assertEqual(db.search(q="pond_splash", field="event")["total"], 1)
        self.assertEqual(db.search(q="test-02")["total"], 1)
        self.assertEqual(db.search(q="pond.wav", field="path")["total"], 1)
        self.assertEqual(db.search(q="recipe.json")["total"], 1)
        self.assertEqual(db.search(clip="test-01", at=1.95)["items"][0]["id"], c["id"])
        self.assertEqual(db.search(clip="test-01", at=3)["total"], 0)
        self.assertEqual(db.search(clip="test-02", at=3)["total"], 1)
        with self.assertRaises(ValueError):
            db.add(self.wav, dict(title="missing", parents=["f" * 20]))
        self.assertEqual(len(list(db.library.glob("*.wav"))), 3)

    def test_terms_can_match_different_fields_and_group_exact_prompt_pairs(self):
        a = self.add("小路", kind="generated", prompt="微风中的落叶", caption="A dry leaf")
        self.add("微雨", kind="generated", prompt="微风中的落叶", caption="A dry leaf")
        self.add("雨天", kind="generated", prompt="微风中的落叶", caption="A wet leaf")
        self.add("风", project="另一舞台")
        self.studio.annotate(a["id"], "剧场", {"role": "戏中人", "action": "路过"})
        self.assertEqual(self.studio.search(q="戏中人 落叶")["total"], 1)
        it = self.studio.detail(a["id"])
        self.assertEqual(it["prompt_count"], 2)
        self.assertEqual(self.studio.search(q=it["prompt_id"], field="prompt_id")["total"], 2)
        self.assertEqual(self.studio.search(q="微风中的落叶", field="prompt")["total"], 3)
        self.assertEqual(self.studio.search(q="leaf", field="prompt", project="另一舞台")["total"], 0)

    def test_cue_matches_report_time_and_ambient_beds(self):
        a = self.add("落地")
        b = self.add("树林")
        self.studio.annotate(a["id"], "剧场", {"events": [{"clip": "s1", "time": 2.03, "cue": "hit"}]})
        self.studio.annotate(b["id"], "剧场", {"beds": ["s1"]})
        matches = self.studio.search(clip="s1", at=2)
        self.assertTrue(all("event_hit" in item for item in matches["items"]))
        self.assertEqual(
            {it["title"]: it["event_hit"] for it in matches["items"]},
            {"落地": "2.030 s", "树林": "bed"},
        )

    def test_index_recovery_does_not_resurrect_removed_records(self):
        item = self.add()
        self.studio.index.path.write_bytes(b"corrupt index")
        db = Studio(self.root)
        self.assertEqual(db.search()["total"], 1)
        db.source(item["id"]).unlink()
        db = Studio(self.root)
        self.assertEqual(db.search()["total"], 0)
        self.assertTrue(any(item["id"] in message for message in db.warnings))

    def test_refuses_legacy_root_before_creating_files(self):
        legacy = self.base / "v0"
        (legacy / "library").mkdir(parents=True)
        (legacy / "library" / "projects.json").write_text("[]")
        with self.assertRaises(ValueError):
            Studio(legacy)
        self.assertEqual(list(legacy.iterdir()), [legacy / "library"])
