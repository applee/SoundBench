"""Rehearse with the original character and keep acting guides pinned independently."""

import wave
from copy import deepcopy
from unittest.mock import patch

from app import speech, voice_batches, voice_refs
from app.model_catalog import CLONE, builtin
from app.transfer import verify
from tests.test_voice_refs import VoiceFixture


class ActingTests(VoiceFixture):
    def setUp(self):
        super().setUp()
        self.package(CLONE)
        self.root_ref = self.design_ref()
        self.v1 = self.actor(self.root_ref)
        self.lead = dict(
            project="港口",
            profile=self.v1["id"],
            emotion="激昂",
            seed=31,
            prompt="水手们，快来帮忙！把绳子拉紧！",
        )
        self.line = dict(
            project="港口",
            profile=self.v1["id"],
            task="voice",
            scene="技能",
            prompt="快开船！",
            seed=43,
        )

    def rehearse(self, **kw):
        self.write(5)

        def probe(slug, slot, *, sample):
            self.assertEqual(slug, CLONE)
            self.assertEqual(sample["speech"]["profile"], self.v1)
            self.assertNotIn("performance", sample["speech"])
            self.assertEqual(sample["caption"], kw.get("prompt", self.lead["prompt"]))
            return dict(
                revision=builtin(CLONE).revision, sample="/api/model-manager/sample/" + "f" * 20
            )

        with (
            patch.object(self.manager, "probe", side_effect=probe),
            patch.object(self.manager, "sample", return_value=self.tone),
        ):
            return self.manager.rehearse(dict(self.lead, **kw))

    def test_rehearsal_pins_base_and_selects_different_wav_without_changing_the_actor(self):
        bank = speech.bank(self.db, "港口")
        self.assertIn("rehearsals", bank)
        self.assertIn("激昂", bank["rehearsals"])
        guide = self.rehearse()
        bank = speech.bank(self.db, "港口")
        self.assertEqual(bank["references"], [self.root_ref])
        self.assertEqual(bank["performances"], [guide])
        self.assertEqual(bank["profiles"], [self.v1])
        self.assertEqual(guide["source_sha256"], self.root_ref["sha256"])
        self.assertEqual(guide["profile"], self.v1["id"])
        self.assertEqual(guide["prompt"], self.lead["prompt"])
        self.assertNotEqual(guide["sha256"], self.root_ref["sha256"])
        job = self.runner.submit(dict(self.line, performance=guide["id"]))
        meta = job["speech"]
        self.assertEqual(meta["profile"], self.v1)
        self.assertEqual(meta["emotion"], "激昂")
        self.assertEqual(meta["instruct"], "")
        self.assertEqual(meta["performance"]["sha256"], guide["sha256"])
        self.assertNotIn(guide["prompt"], str(job))
        path, prompt = voice_refs.for_render(self.db.root, meta)
        self.assertEqual(prompt, self.lead["prompt"])
        self.assertEqual(path, voice_refs.audio(self.db, "港口", guide["id"]))
        self.assertEqual(
            voice_refs.for_render(self.db.root, speech.plan(self.db, self.line)["speech"])[1],
            self.root_ref["prompt"],
        )
        self.runner.cancel(job["id"])
        self.rehearse(seed=32)
        self.assertEqual(self.runner.retry(job["id"])["speech"], meta)
        self.assertTrue(verify(self.db)["ok"])

    def test_exposed_tail_gets_silence_without_rewriting_the_guide_or_original_samples(self):
        guide = self.rehearse()
        path = voice_refs.audio(self.db, "港口", guide["id"])
        with wave.open(str(self.tone), "rb") as source, wave.open(str(path), "rb") as stored:
            count = source.getnframes()
            self.assertEqual(stored.readframes(count), source.readframes(count))
            self.assertEqual(stored.readframes(5000), bytes(3840 * 2))
        self.assertEqual(guide["tail_pad_ms"], 160)
        self.assertEqual(guide["script"], self.lead["prompt"])
        self.assertEqual(self.root_ref["duration"], 4.0)
        self.assertTrue(verify(self.db)["ok"])

    def test_cannot_replace_frozen_rehearsal_or_silently_fall_back(self):
        guide = self.rehearse()
        job = self.runner.submit(dict(self.line, performance=guide["id"]))
        self.runner.cancel(job["id"])
        voice_refs.audio(self.db, "港口", guide["id"]).write_bytes(b"")
        with self.assertRaises(ValueError):
            self.runner.retry(job["id"])
        with self.assertRaises(ValueError):
            speech.plan(self.db, dict(self.line, performance=guide["id"]))
        self.assertFalse(verify(self.db)["ok"])
        self.assertEqual(speech.plan(self.db, self.line)["caption"], "快开船！")

    def test_version_project_and_emotion_mismatches_are_rejected(self):
        guide = self.rehearse()
        new = self.actor(self.root_ref, previous=self.v1["id"])
        preset = speech.save(self.db, dict(project="港口", name="水手", speaker="ryan"))
        for kw in [
            dict(profile=new["id"]),
            dict(profile=preset["id"]),
            dict(project="城门"),
            dict(emotion="低落"),
            dict(pace="从容"),
            dict(direction="更快"),
            dict(performance=guide),
        ]:
            with self.subTest(kw=kw), self.assertRaises(ValueError):
                speech.plan(self.db, {**self.line, "performance": guide["id"], **kw})
        with self.assertRaises(ValueError):
            self.actor(guide, name="别名")
        with self.assertRaises(ValueError):
            self.manager.rehearse(dict(self.lead, profile=preset["id"]))
        with self.assertRaises(ValueError):
            self.manager.rehearse(dict(self.lead, emotion="随样声"))
        with self.assertRaises(ValueError):
            self.manager.rehearse(dict(self.lead, prompt="a\nb"))
        with self.assertRaises(ValueError):
            self.manager.rehearse(dict(self.lead, extra="file"))
        self.assertNotIn("performance", speech.plan(self.db, self.line)["speech"])

    def test_find_by_emotion_reading_and_guide_without_indexing_the_warmup_line(self):
        from tests.test_voice_batches import BatchTests

        guide = self.rehearse()
        self.req = dict(project="港口", script="编号,角色,台词,情绪,读音\np,船长,降帆！,激昂,降=jiang4")
        batch = BatchTests.start(self)
        BatchTests.finish(self, batch["rows"][0])
        for term in ["激昂", guide["id"], "降=jiang4", "降帆", "匠帆"]:
            self.assertEqual(self.db.search(q=term, usage="voice")["total"], 1, term)
        self.assertEqual(self.db.search(q="绳子", usage="voice")["total"], 0)
        self.assertTrue(verify(self.db)["ok"])

    def test_batch_emotion_is_unambiguous_and_rehearsal_is_frozen(self):
        guide = self.rehearse()
        req = dict(project="港口", script="编号,角色,台词,情绪,读音\np,船长,降帆！,激昂,降=jiang4")
        plan = voice_batches.plan(self.db, req)
        self.assertTrue(plan["ready"], plan["errors"])
        row = plan["rows"][0]
        self.assertEqual(row["performance"], guide["id"])
        self.assertEqual(row["emotion"], "激昂")
        self.assertEqual(row["caption"], "匠帆！")
        self.rehearse(seed=41)
        self.assertFalse(voice_batches.plan(self.db, req)["ready"])
        with self.assertRaises(ValueError):
            voice_batches.start(self.runner, dict(req, token=plan["token"]))
        req.update(script=f"编号,角色,台词,表演样声,读音\np,船长,降帆！,{guide['id']},降=jiang4")
        token = voice_batches.plan(self.db, req)["token"]
        batch = voice_batches.start(self.runner, dict(req, token=token))
        job = self.db.jobs[batch["rows"][0]["job"]]
        self.assertEqual(job["speech"]["performance"]["id"], guide["id"])
        self.assertEqual(batch["rows"][0]["emotion"], "激昂")
        self.assertNotIn(guide["prompt"], str(batch))
        altered = deepcopy(job)
        altered["speech"]["performance"]["profile"] = "f" * 20
        with self.assertRaises(ValueError):
            speech.check_job(altered, self.v1["project_id"], {self.v1["id"]: self.v1})
