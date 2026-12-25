"""All test speech is a synthetic tone. No online service or weights needed."""

import json
import tempfile
import unittest
import wave
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import numpy as np

from app import speech, speech_engine, voice_refs
from app.jobs import Runner
from app.model_catalog import CLONE, DESIGN, LOCK, builtin
from app.model_manager import Manager
from app.records import digest
from app.store import Studio
from app.transfer import require_clean, verify
from tests.test_packages import materialize


class VoiceFixture(unittest.TestCase):
    def setUp(self):
        td = tempfile.TemporaryDirectory()
        self.addCleanup(td.cleanup)
        self.root = Path(td.name)
        (self.root / "ws").mkdir()
        self.db = Studio(self.root / "ws")
        self.weights = self.root / "models"
        self.weights.mkdir()
        for target, value in (
            ("app.models.MODELS", self.weights),
            ("app.models.runtime_issue", lambda: ""),
            ("app.jobs.threading.Thread.start", lambda _: None),
        ):
            p = patch(target, value)
            p.start()
            self.addCleanup(p.stop)
        self.runner = Runner(self.db)
        self.manager = Manager(self.db, self.runner)
        self.tone = self.root / "tone.wav"
        self.write(4)
        self.design = dict(
            project="港口",
            label="低音候选",
            style="中低音，稳重清晰",
            prompt="清晨，山谷里起了雾。大家小心脚下的路。",
            seed=43,
        )

    def write(self, seconds, rate=24000, silent=False):
        with wave.open(str(self.tone), "wb") as w:
            w.setparams((1, 2, rate, 0, "NONE", "NONE"))
            w.writeframes(
                (np.sin(np.arange(round(rate * seconds)) / 19) * (0 if silent else 3120))
                .astype("<i2")
                .tobytes()
            )

    def package(self, slug):
        pkg = builtin(slug)
        meta = dict(
            model_type="qwen3_tts",
            tts_model_size="1b7",
            tts_model_type="base" if slug == CLONE else "voice_design",
            speaker_encoder_config={"enc_dim": 1024},
            talker_config={},
            tokenizer_type="qwen3_tts_tokenizer_12hz",
            quantization={"bits": 8},
        )
        files = {f.path: b"sample" for f in pkg.files}
        files["config.json"] = json.dumps(meta).encode()
        folder = materialize(self.weights / pkg.folder, files)
        p = patch.dict(
            LOCK[slug],
            files={k: dict(size=len(blob), sha256=digest(folder / k)) for k, blob in files.items()},
        )
        p.start()
        self.addCleanup(p.stop)
        return folder

    def design_ref(self, **extra):
        result = dict(revision=builtin(DESIGN).revision, sample="/api/model-manager/sample/" + "a" * 20)
        with (
            patch.object(self.manager, "probe", return_value=result) as probe,
            patch.object(self.manager, "sample", return_value=self.tone),
        ):
            data = dict(self.design, **extra)
            row = self.manager.design_voice(data)
            self.assertEqual(probe.call_args.args[0], DESIGN)
            self.assertEqual(probe.call_args.kwargs["sample"]["seed"], data["seed"])
            return row

    def actor(self, ref, **extra):
        return speech.save(
            self.db,
            dict(
                dict(project="港口", name="船长", reference=ref["id"], readings={"重镇": "众镇"}),
                **extra,
            ),
        )


class ReferenceTests(VoiceFixture):
    def test_design_is_a_portable_project_record_not_a_cache_path(self):
        s = self.design_ref()
        self.assertEqual(s["origin"], "design")
        self.assertEqual(s["seed"], 43)
        self.assertEqual(s["sha256"], digest(self.tone))
        self.assertNotIn(str(self.root), json.dumps(s))
        self.tone.unlink()
        self.assertEqual(digest(voice_refs.audio(self.db, "港口", s["id"])), s["sha256"])
        self.assertEqual(speech.bank(self.db, "港口")["references"], [s])
        self.assertEqual(speech.bank(self.db, "其他")["references"], [])
        self.assertFalse(self.db.jobs or self.db.items)
        require_clean(self.db)
        self.assertEqual(verify(self.db)["voice_references"], 1)

    def test_one_missing_sample_does_not_hide_other_speakers(self):
        missing = self.design_ref()
        self.actor(missing)
        other = self.design_ref(seed=98)
        self.actor(other, name="引航员")
        voice_refs.audio(self.db, "港口", missing["id"]).unlink()
        bank = speech.bank(self.db, "港口")
        self.assertEqual(bank["references"], [other])
        self.assertEqual(len(bank["profiles"]), 2)
        self.assertIn(missing["id"], bank["reference_errors"])
        self.assertFalse(verify(self.db)["ok"])

    def test_strict_scope_no_external_paths_or_forged_profiles(self):
        s = self.design_ref()
        for other in (
            dict(reference=s),
            dict(reference="../file"),
            dict(speaker="ryan"),
            dict(project="隔壁", name="甲"),
            dict(reference="a" * 20),
        ):
            with self.assertRaises(ValueError):
                self.actor(s, **other)
        self.assertEqual(speech.profiles(self.db, "港口"), [])
        for kwargs in (
            dict(prompt=""),
            dict(style=""),
            dict(prompt="甲\n乙"),
            dict(seed=-1),
            dict(ref_audio="/unknown"),
        ):
            with self.assertRaises(ValueError):
                self.manager.design_voice(dict(self.design, **kwargs))

    def test_existing_material_requires_rights_and_transcript(self):
        self.write(5, 44100)
        item = self.db.add(self.tone, dict(title="声音", project="港口"))
        data = dict(
            project="港口",
            item=item["id"],
            label="自制样声",
            prompt="听见了吗？",
            rights="自制录音，可用于本项目配音",
            consent=True,
        )
        for kwargs in (
            dict(consent=False),
            dict(consent=1),
            dict(rights=""),
            dict(prompt=""),
            dict(project="另一个"),
            dict(source="xx.wav"),
        ):
            with self.assertRaises(ValueError):
                voice_refs.from_item(self.db, dict(data, **kwargs))
        row = voice_refs.from_item(self.db, data)
        with wave.open(str(voice_refs.audio(self.db, "港口", row["id"])), "rb") as r:
            self.assertEqual((r.getframerate(), r.getnframes(), r.getnchannels()), (24000, 120000, 1))
        self.assertEqual(digest(self.db.source(item["id"])), item["sha256"])
        self.assertEqual(row["origin"], "library")
        require_clean(self.db)

    def test_short_long_and_silent_references_are_not_published(self):
        for seconds, muted in ((1, False), (21, False), (5, True)):
            self.write(seconds, silent=muted)
            with self.assertRaises(ValueError):
                self.design_ref()
        self.assertEqual(speech.bank(self.db, "港口")["references"], [])

    def test_clone_requires_the_bound_model_and_exact_reference(self):
        self.package(CLONE)
        ref = self.design_ref()
        p = self.actor(ref)
        req = dict(project="港口", task="voice", profile=p["id"], prompt="前面是重镇。", seed=77)
        self.assertEqual(p["speaker"], "reference")
        self.assertEqual(p["reference"]["sha256"], ref["sha256"])
        for fields in (
            dict(emotion="愤怒"),
            dict(pace="急促"),
            dict(direction="大喊"),
            dict(model="qwen3-tts-customvoice"),
        ):
            with self.assertRaises(ValueError):
                self.runner.submit(dict(req, **fields))
        job = self.runner.submit(req)
        self.assertEqual(job["model"], builtin(CLONE).repo)
        self.assertEqual(job["caption"], "前面是众镇。")
        self.assertEqual(job["speech"]["instruct"], "")
        self.runner.cancel(job["id"])
        self.actor(self.design_ref(seed=99), previous=p["id"])
        retry = self.runner.retry(job["id"])
        self.assertEqual(retry["speech"]["profile"], p)
        self.runner.cancel(retry["id"])
        path = voice_refs.audio(self.db, "港口", ref["id"])
        path.write_bytes(path.read_bytes() + b"extra")
        with self.assertRaises(ValueError):
            self.runner.retry(job["id"])
        with self.assertRaises(ValueError):
            self.runner.submit(req)
        self.assertFalse(verify(self.db)["ok"])

    def test_engine_selects_correct_mlx_method_and_keeps_reference_private(self):
        ref = self.design_ref()
        actor = self.actor(ref)
        spec = speech.prepare(actor, dict(task="voice", prompt="雾散了。\n出发。"))
        source = voice_refs.resolve(self.db.root, actor)
        calls = []

        def generate(**kw):
            calls.append(kw)
            yield SimpleNamespace(audio=np.sin(np.arange(8000) / 20), sample_rate=24000, token_count=5)

        engine = SimpleNamespace(generate=generate, generate_voice_design=generate)
        dest = self.root / "demo.wav"
        info = speech_engine.render(engine, spec["speech"], 1, dest, lambda n: None, reference=source)
        self.assertEqual(len(calls), 2)
        self.assertEqual(calls[1]["ref_text"], ref["prompt"])
        self.assertEqual(calls[0]["lang_code"], "chinese")
        self.assertNotIn("instruct", calls[0])
        self.assertNotIn(str(self.root), json.dumps(info))
        self.assertEqual(info["sampling"]["repetition_penalty"], 1.5)
        speech_engine.render(
            engine, voice_refs.design_spec(self.design)["speech"], 2, dest, lambda n: None, design=True
        )
        self.assertEqual(calls[2]["instruct"], self.design["style"])
        self.assertNotIn("speaker", calls[2])
