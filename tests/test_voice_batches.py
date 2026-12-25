"""Script preflight, deduplication, partial retries and selected-take export."""

import json
from types import SimpleNamespace
from unittest.mock import patch
from zipfile import ZipFile

import numpy as np

from app import speech_engine, voice_refs
from app import voice_batches as batches
from app.model_catalog import CLONE
from app.store import Studio
from app.transfer import make_backup, restore, verify
from tests.test_voice_refs import VoiceFixture


class BatchTests(VoiceFixture):
    def setUp(self):
        super().setUp()
        self.package(CLONE)
        self.ref = self.design_ref()
        self.actor1 = self.actor(self.ref)
        self.actor2 = self.actor(self.ref, name="看守")
        self.req = dict(
            project="港口",
            name="第一场",
            script="编号,角色,台词,用途,候选数,种子\nport_1,船长,前面是重镇。,登场,2,100\nport_2,看守,快来！,技能,1,200",
        )

    def start(self):
        plan = batches.plan(self.db, self.req)
        self.assertTrue(plan["ready"])
        return batches.start(self.runner, dict(self.req, token=plan["token"]))

    def finish(self, row, num=1):
        j = self.db.jobs[row["job"]]
        for index in range(j["done"], j["done"] + num):

            def generate(**kwargs):
                yield SimpleNamespace(
                    audio=np.sin(np.arange(8000) / 20) * 0.3, sample_rate=24000, token_count=9
                )

            path = self.root / "generated.wav"
            actor = j["speech"]["profile"]
            s = speech_engine.render(
                SimpleNamespace(generate=generate),
                j["speech"],
                j["seed"] + index,
                path,
                lambda n: None,
                reference=voice_refs.resolve(self.db.root, actor),
            )
            attrs = {
                k: j[k]
                for k in (
                    "project",
                    "task",
                    "model",
                    "revision",
                    "title",
                    "prompt",
                    "caption",
                    "voice_batch",
                )
            }
            result = self.db.add(
                path,
                dict(
                    attrs,
                    speech=s,
                    kind="generated",
                    type=j["task"],
                    batch=j["id"],
                    variant=index + 1,
                    seed=j["seed"] + index,
                ),
            )
            j["done"] += 1
            j["ids"].append(result["id"])
        j["status"] = "done" if j["done"] == j["count"] else "error"
        self.db.save_job(j)

    def test_preflight_multiple_formats_and_no_side_effect(self):
        p = batches.plan(self.db, self.req)
        self.assertTrue(p["ready"])
        self.assertEqual(p["takes"], 3)
        self.assertEqual(p["rows"][0]["caption"], "前面是众镇。")
        self.assertEqual(p["rows"][1]["profile"], self.actor2["id"])
        for raw in (
            "\ufeffline_id\tcharacter\tprompt\nA1\t船长\t快走。",
            json.dumps(dict(line_id="A1", character="船长", prompt="快走。", version=1)),
            '编号,角色,台词\nA1,船长,"快走！\n出发。"',
        ):
            row = batches.plan(self.db, dict(self.req, script=raw))
            self.assertTrue(row["ready"], row)
            self.assertEqual(len(row["rows"]), 1)
        self.assertFalse(self.db.jobs)
        self.assertFalse(self.db.items)

    def test_invalid_scripts_fail_before_writing_any_job(self):
        for extra in (
            "PORT_1,船长,重复,登场,1,42",
            "../x,船长,路径,登场,1,42",
            "A3,无,文本,剧情,1,42",
            "A3,船长,文本,剧情,5,42",
            "A3,船长,文本,剧情,1,42,更多",
        ):
            bad = dict(self.req, script=self.req["script"] + "\n" + extra)
            r = batches.plan(self.db, bad)
            self.assertFalse(r["ready"])
            self.assertTrue(r["errors"])
            with self.assertRaises(ValueError):
                batches.start(self.runner, dict(bad, token="x"))
        for invalid in (
            "",
            "编号,角色,台词,台词\n1,船长,甲,乙",
            "编号,角色,台词,unknown\n1,船长,甲,乙",
            '{"line_id":"x","prompt":"go","character":"看守","count":true}',
            "编号,角色,台词\nCON,船长,甲",
        ):
            with self.assertRaises(ValueError):
                batches.start(self.runner, dict(self.req, script=invalid, token="x"))
        self.assertFalse(self.db.jobs)
        self.assertTrue(self.runner.q.empty())

    def test_character_changes_reject_stale_token_existing_job_is_immutable(self):
        p = batches.plan(self.db, self.req)
        v2 = self.actor(self.design_ref(seed=98), previous=self.actor1["id"])
        with self.assertRaises(ValueError):
            batches.start(self.runner, dict(self.req, token=p["token"]))
        with self.assertRaises(ValueError):
            batches.start(self.runner, dict(self.req, token=""))
        self.assertEqual(len(self.db.jobs), 0)
        r = self.start()
        self.assertEqual(r["rows"][0]["profile"], v2["id"])
        self.assertEqual(self.start()["id"], r["id"])
        self.assertEqual(len(self.db.jobs), 2)
        self.assertEqual(batches.history(self.db, "别处"), [])
        with self.assertRaises(ValueError):
            batches.snapshot(self.db, "别处", r["id"])
        self.assertFalse(batches.plan(self.db, dict(self.req, project="别处"))["ready"])

    def test_swapped_candidate_or_model_cannot_be_delivered(self):
        group = self.start()
        self.finish(group["rows"][0], 2)
        self.finish(group["rows"][1])
        first = self.db.jobs[group["rows"][0]["job"]]
        take = self.db.items[first["ids"][0]]
        for field, value in (("seed", 999), ("model", "other"), ("batch", "e" * 20), ("variant", 2)):
            with self.subTest(field=field), patch.dict(take, {field: value}):
                self.assertFalse(verify(self.db)["ok"])
                with self.assertRaises(ValueError):
                    batches.export(self.db, group["project"], group["id"], {})
        first["ids"].reverse()
        self.assertFalse(verify(self.db)["ok"])
        with self.assertRaises(ValueError):
            batches.export(self.db, group["project"], group["id"], {})

    def test_save_failure_does_not_publish_half_a_script(self):
        save = self.db.save_job

        def fault(j):
            if self.db.jobs:
                raise OSError("full")
            save(j)

        with patch.object(self.db, "save_job", side_effect=fault):
            with self.assertRaises((OSError, ValueError)):
                self.start()
        self.assertFalse(self.db.jobs)
        self.assertTrue(self.runner.q.empty())
        self.assertFalse(list(self.db.job_folder.glob("*.json")))

    def test_partial_retry_and_export_survive_restore(self):
        b = self.start()
        project = self.req["project"]
        uid = b["id"]
        self.finish(b["rows"][0])
        self.finish(b["rows"][1])
        with self.assertRaises(ValueError):
            batches.export(self.db, project, uid, {})
        self.actor(self.ref, previous=self.actor1["id"])
        retried = batches.retry(self.runner, project, uid)
        r = retried["rows"][0]
        j = self.db.jobs[r["job"]]
        self.assertEqual(
            (j["count"], j["seed"], j["speech"]["profile"]["id"]), (1, 101, self.actor1["id"])
        )
        self.assertEqual(len(self.db.jobs), 3)
        with self.assertRaises(ValueError):
            self.runner.retry(b["rows"][0]["job"])
        self.finish(r)
        detail = batches.snapshot(self.db, project, uid)
        self.assertEqual(detail["done"], 3)
        ids = detail["rows"][0]["ids"]
        with self.assertRaises(ValueError):
            batches.export(self.db, project, uid, {"port_1": detail["rows"][1]["ids"][0]})
        chosen = {"port_1": ids[1]}
        pkg = batches.export(self.db, project, uid, chosen)
        self.assertEqual(pkg, batches.export(self.db, project, uid, chosen))
        with ZipFile(pkg["path"]) as z:
            self.assertEqual(z.read("audio/port_1.wav"), self.db.source(ids[1]).read_bytes())
            self.assertIn("前面是重镇。", z.read("subtitles/port_1.srt").decode())
            self.assertNotIn(self.ref["prompt"], z.read("manifest.json").decode())
            self.assertEqual(json.loads(z.read("manifest.json"))["lines"][0]["item_id"], ids[1])
            self.assertEqual(len(z.namelist()), 5)
        self.assertTrue(verify(self.db)["ok"], verify(self.db))
        make_backup(self.db.root, self.root / "copy")
        restore(self.root / "copy", self.root / "new")
        db = Studio(self.root / "new")
        self.assertEqual(batches.snapshot(db, project, uid)["rows"][0]["ids"], ids)
        versions = batches.snapshot(db, project, uid)["deliveries"]
        self.assertEqual(versions[0]["id"], pkg["id"])
        self.assertEqual(versions[0]["choices"]["port_1"], ids[1])
        self.assertEqual(batches.export(db, project, uid, chosen)["sha256"], pkg["sha256"])
        from pathlib import Path

        Path(pkg["path"]).write_bytes(b"fake")
        self.assertFalse(verify(self.db)["ok"])

    def test_cancel_skips_completed_and_retries_only_missing(self):
        b = self.start()
        self.finish(b["rows"][1])
        c = batches.cancel(self.runner, "港口", b["id"])
        self.assertEqual([r["status"] for r in c["rows"]], ["cancelled", "done"])
        r = batches.retry(self.runner, "港口", b["id"])
        self.assertEqual(r["rows"][1]["job"], b["rows"][1]["job"])
        self.assertEqual(r["done"], 1)
