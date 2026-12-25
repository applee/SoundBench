"""Exercise directed dialogue with local tones and a deterministic speaker encoder."""

import json
import wave
from copy import deepcopy
from types import SimpleNamespace
from unittest.mock import patch

import numpy as np

from app import speech, speech_engine, speech_output, voice_batches, voice_refs
from app.model_catalog import CLONE, builtin
from tests.test_voice_refs import VoiceFixture


class DirectorFixture(VoiceFixture):
    def setUp(self):
        super().setUp()
        self.package(CLONE)
        self.first = self.actor(self.design_ref())
        self.write(5)
        probe = dict(revision=builtin(CLONE).revision, sample="/api/model-manager/sample/" + "a" * 20)
        with (
            patch.object(self.manager, "probe", return_value=probe),
            patch.object(self.manager, "sample", return_value=self.tone),
        ):
            self.guide = self.manager.rehearse(
                dict(
                    project="港口",
                    profile=self.first["id"],
                    emotion="发令",
                    prompt="起锚！众人听令！扬帆，起航！",
                    seed=61,
                )
            )
        self.guide_id = self.guide["id"]
        self.data = dict(
            project="港口",
            task="voice",
            profile=self.first["id"],
            prompt="守住重镇！随我迎敌！",
            seed=73,
            beats=[
                dict(text="守住重镇！", pause_ms=125),
                dict(
                    text="随我迎敌！", performance=self.guide_id, protection="identity", stress="迎敌"
                ),
            ],
        )


class DirectorTests(DirectorFixture):
    def test_builtin_battle_rehearsals_speak_only_the_example_and_bind_to_the_original(self):
        spec = builtin(CLONE)
        probe = dict(revision=spec.revision, sample="/api/model-manager/sample/" + "a" * 20)
        with (
            patch.object(self.manager, "probe", return_value=probe) as call,
            patch.object(self.manager, "sample", return_value=self.tone),
        ):
            for mood in ("蓄力怒喝", "震声军令"):
                row = self.manager.rehearse(
                    dict(project="港口", profile=self.first["id"], emotion=mood)
                )
                self.assertNotIn(mood, row["prompt"])
                self.assertEqual(row["prompt"], voice_refs.REHEARSALS[mood])
                self.assertEqual(row["source_sha256"], self.first["reference"]["sha256"])
                self.assertEqual(call.call_args.kwargs["sample"]["prompt"], row["prompt"])

    def test_freezes_per_beat_guides_preserves_caption_text_and_literal_readings(self):
        job = self.runner.prepare(self.data)
        self.assertEqual(job["prompt"], "守住重镇！随我迎敌！")
        self.assertEqual(job["caption"], "守住众镇！随我，迎敌！")
        meta = job["speech"]
        self.assertNotIn("performance", meta["beats"][0])
        guide = meta["beats"][1]["performance"]
        self.assertEqual(guide["sha256"], self.guide["sha256"])
        self.assertEqual(guide["profile"], self.first["id"])
        self.assertNotIn(self.guide["prompt"], json.dumps(meta, ensure_ascii=False))
        self.assertEqual(meta["segments"][1]["spoken"], "随我，迎敌！")
        self.assertIn("发令", speech.search_terms({"speech": meta}))
        speech.check_job(job, self.first["project_id"], {self.first["id"]: self.first})
        original, sources = voice_refs.render_sources(self.db.root, meta)
        self.assertEqual(sources[self.guide_id][1], self.guide["prompt"])
        self.assertNotEqual(original[0], sources[self.guide_id][0])
        # Record and sample binding must survive retries, including a non-first cue.
        sources[self.guide_id][0].write_bytes(b"damaged")
        with self.assertRaises(ValueError):
            voice_refs.for_render(self.db.root, meta)

    def test_single_line_protection_and_batch_beat_json_are_pinned(self):
        single = dict(self.data, performance=self.guide_id, protection="balanced")
        del single["beats"]
        self.assertEqual(speech.plan(self.db, single)["speech"]["protection"], "balanced")
        self.assertEqual(self.runner.prepare(single)["speech"]["protection"], "balanced")
        req = dict(
            project="港口", script=json.dumps(dict(self.data, line_id="a", count=2), ensure_ascii=False)
        )
        # Project belongs to the script as a whole.
        record = json.loads(req["script"])
        del record["project"]
        req["script"] = json.dumps(record)
        plan = voice_batches.plan(self.db, req)
        self.assertTrue(plan["ready"], plan["errors"])
        row = plan["rows"][0]
        self.assertEqual(row["segments"], 2)
        self.assertEqual(row["beats"][1]["stress"], "迎敌")
        batch = voice_batches.start(self.runner, dict(req, token=plan["token"]))
        task = self.db.jobs[batch["rows"][0]["job"]]
        self.assertEqual(task["speech"], self.runner.prepare(self.data)["speech"])

    def test_search_exposes_only_effective_strategies_and_marks_directed_dialogue(self):
        segmented = speech.search_terms(self.runner.prepare(self.data))
        self.assertIn("分句表演", segmented)
        self.assertIn("声线优先", segmented)
        self.assertNotIn("自然表演", segmented)
        plain = {k: v for k, v in self.data.items() if k != "beats"}
        self.assertNotIn("自然表演", speech.search_terms(self.runner.prepare(plain)))
        natural = self.runner.prepare(dict(plain, performance=self.guide_id))
        self.assertIn("自然表演", speech.search_terms(natural))
        self.assertIn(self.guide_id, speech.search_terms(natural))

    def test_beats_do_not_allow_silent_fallback_or_foreign_references(self):
        other = self.actor(self.design_ref(label="其他"), name="副手")
        for values in [
            {"task": "narration"},
            {"profile": other["id"]},
            {"prompt": "不同的字幕！"},
            {"performance": self.guide_id},
            {"beats": []},
            {"beats": {"text": 1}},
            {"beats": [None]},
            {"beats": [{"text": self.data["prompt"], "protection": "identity"}]},
        ]:
            with self.subTest(values=values), self.assertRaises(ValueError):
                speech.plan(self.db, dict(self.data, **values))
        for patch_data in [
            {"stress": "并不存在"},
            {"pause_ms": 1},
            {"protection": "unknown"},
            {"performance": self.guide},
            {"instruct": "大声"},
            {"pause_ms": -1},
            {"text": "随我迎敌？"},
        ]:
            data = deepcopy(self.data)
            data["beats"][1].update(patch_data)
            with self.subTest(patch_data=patch_data), self.assertRaises(ValueError):
                speech.plan(self.db, data)
        for overrides in [
            dict(protection="identity"),
            dict(protection="unknown", performance=self.guide_id),
        ]:
            single = dict(self.data, **overrides)
            del single["beats"]
            with self.assertRaises(ValueError):
                speech.plan(self.db, single)

    def test_render_uses_different_conditioning_and_exact_silence_without_touching_shared_model(self):
        job = self.runner.prepare(self.data)

        class Model:
            def extract_speaker_embedding(self, samples):
                return np.array([1.0, 0.0]) if len(samples) == 96000 else np.array([0.0, 1.0])

            def generate(self, ref_audio, **kwargs):
                with wave.open(ref_audio, "rb") as source:
                    size = source.getnframes()
                v = self.extract_speaker_embedding(np.zeros(size))
                # Audio encodes both the active codec guide and the speaker input.
                hz = (320 if size == 96000 else 640) + v[1] * 150
                yield SimpleNamespace(
                    audio=np.sin(np.arange(24000) * 2 * np.pi * hz / 24000) * 0.24,
                    sample_rate=24000,
                    token_count=14,
                )

        m = Model()
        original, refs = voice_refs.render_sources(self.db.root, job["speech"])
        path = self.root / "render.wav"
        rendered = speech_engine.render(
            m,
            job["speech"],
            73,
            path,
            lambda _: None,
            reference=original,
            sources=refs,
            array=np.asarray,
        )
        self.assertEqual(rendered["segments"][1]["start_frame"], 27000)
        self.assertEqual(rendered["segments"][1]["end_frame"], 51000)
        with wave.open(str(path), "rb") as audio:
            x = np.frombuffer(audio.readframes(audio.getnframes()), "<i2")
        self.assertFalse(x[24000:27000].any())
        self.assertEqual(np.argmax(abs(np.fft.rfft(x[:24000]))), 320)
        self.assertEqual(np.argmax(abs(np.fft.rfft(x[27000:]))), 640)
        self.assertEqual(m.extract_speaker_embedding([]).tolist(), [0, 1])
        item = dict(
            job,
            speech=rendered,
            channels=1,
            type="voice",
            project_id=self.first["project_id"],
            sample_rate=24000,
            duration=2.125,
        )
        speech_output.validate(item)
        self.assertIn("00:00:01,125 --> 00:00:02,125\n随我迎敌！", speech_output.subtitles(item))
        rendered["beats"][0]["pause_ms"] = 0
        with self.assertRaises(ValueError):
            speech_output.validate(item)

    def test_protection_does_not_silently_use_a_backend_that_ignores_the_encoder(self):
        data = {k: v for k, v in self.data.items() if k != "beats"}
        recipe = speech.plan(self.db, dict(data, performance=self.guide_id, protection="identity"))[
            "speech"
        ]

        class NoConditioning:
            def generate(self, **kwargs):
                yield SimpleNamespace(audio=np.cos(np.arange(6000)), sample_rate=24000, token_count=4)

        original, refs = voice_refs.render_sources(self.db.root, recipe)
        path = self.root / "unsupported.wav"
        with self.assertRaises(ValueError):
            speech_engine.render(
                NoConditioning(),
                recipe,
                1,
                path,
                lambda _: None,
                reference=original,
                sources=refs,
                array=np.asarray,
            )
        self.assertFalse(path.exists())

    def test_presets_keep_timing_and_actor_version_but_never_reuse_a_different_script(self):
        from app import acting
        from app.store import Studio
        from app.transfer import make_backup, restore, verify

        data = dict(
            project="港口",
            name="呼应",
            profile=self.first["id"],
            beats=self.data["beats"],
            prompt=self.data["prompt"],
        )
        self.assertEqual(speech.bank(self.db, "港口").get("directions"), [])
        record = acting.save(self.db, data)
        self.assertEqual(acting.save(self.db, data), record)
        self.assertEqual(record["steps"][0]["pause_ms"], 125)
        self.assertEqual(record["steps"][1]["performance"]["id"], self.guide_id)
        self.assertNotIn("迎敌", json.dumps(record, ensure_ascii=False))
        self.assertEqual(speech.bank(self.db, "港口")["directions"], [record])
        self.assertEqual(speech.bank(self.db, "别处")["directions"], [])
        with self.assertRaises(ValueError):
            acting.save(
                self.db,
                dict(data, profile=self.actor(self.design_ref(label="更新"), name="副手")["id"]),
            )
        make_backup(self.db.root, self.root / "copy")
        restore(self.root / "copy", self.root / "new")
        db = Studio(self.root / "new")
        self.assertEqual(speech.bank(db, "港口")["directions"], [record])
        self.assertEqual(verify(db)["voice_directions"], 1)
        path = next((db.root / "projects").glob("*/voice-directions/*.json"))
        path.write_text("{}")
        self.assertFalse(verify(db)["ok"])
