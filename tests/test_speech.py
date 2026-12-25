"""Offline dialogue and narration fixtures. No models, network or game content."""

import io
import json
import tempfile
import unittest
import wave
import zipfile
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import numpy as np

from app import models, speech, speech_engine, speech_output
from app.jobs import Runner
from app.model_catalog import TTS, builtin
from app.production import folder
from app.records import digest, key, write_json
from app.store import Studio
from app.transfer import require_clean
from tests.test_packages import materialize


class FakeVoice:
    def __init__(self):
        self.calls = []

    def generate_custom_voice(self, **opts):
        self.calls.append(opts)
        yield SimpleNamespace(
            audio=0.15 * np.sin(np.arange(12000) / 14), sample_rate=24000, token_count=7
        )


class SpeechTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        (self.root / "ws").mkdir()
        self.db = Studio(self.root / "ws")
        self.model_dir = self.root / "models"
        self.model_dir.mkdir()
        for target, value in (
            ("app.models.MODELS", self.model_dir),
            ("app.models.runtime_issue", lambda: ""),
            ("app.jobs.threading.Thread.start", lambda _: None),
        ):
            p = patch(target, value)
            p.start()
            self.addCleanup(p.stop)
        self.runner = Runner(self.db)
        self.profile = dict(
            project="星港",
            name="队长",
            speaker="ryan",
            style="冷静有力",
            pace="自然",
            emotion="坚定",
            readings={"重": "众", "重庆": "崇庆", "崇": "虫"},
        )
        self.v1 = speech.save(self.db, self.profile)
        self.args = dict(
            project="星港",
            task="voice",
            profile=self.v1["id"],
            scene="登场",
            prompt="重庆，收到。\n重新出发！",
            pause_ms=250,
            seed=42,
        )

    def test_local_model_is_separate_from_music_and_pinned(self):
        self.assertEqual(len(models.inventory(self.db, "")["models"]), 3)
        self.assertFalse(speech.bank(self.db, "星港")["model"]["available"])
        self.assertEqual(len(speech.bank(self.db, "星港")["speakers"]), 9)
        with self.assertRaises(ValueError):
            self.runner.submit(self.args)
        spec = builtin(TTS)
        self.assertEqual(spec.repo, models.resolve(TTS).id)
        self.assertIn("speech_tokenizer/model.safetensors", [f.path for f in spec.files])
        with self.assertRaises(ValueError):
            models.for_task(self.db, "", "music", TTS)
        with self.assertRaises(ValueError):
            models.for_task(self.db, "", "voice", "medium")
        for update in (
            dict(tts_model_type="base"),
            dict(tts_model_size="0b6"),
            dict(talker_config={}),
            dict(quantization={"bits": 4}),
        ):
            cfg = self.root / "config.json"
            write_json(cfg, dict(self.config(), **update))
            with self.assertRaises(ValueError):
                models.validate_config(models.resolve(TTS), cfg)

    def config(self):
        return dict(
            model_type="qwen3_tts",
            tts_model_type="custom_voice",
            tts_model_size="1b7",
            quantization={"bits": 8},
            tokenizer_type="qwen3_tts_tokenizer_12hz",
            talker_config={"spk_id": dict.fromkeys(speech.SPEAKERS, 1)},
        )

    def fake_model(self):
        pkg = builtin(TTS)
        contents = {f.path: b"FAKE" for f in pkg.files}
        contents["config.json"] = json.dumps(self.config()).encode()
        folder = materialize(self.model_dir / pkg.folder, contents)
        from app.model_catalog import LOCK

        context = patch.dict(
            LOCK[TTS],
            files={
                name: dict(sha256=digest(folder / name), size=len(raw))
                for name, raw in contents.items()
            },
        )
        context.start()
        self.addCleanup(context.stop)
        return folder

    def test_retry_keeps_version_and_slot_without_translation(self):
        model = self.fake_model()
        with patch("app.jobs.translate_prompt", side_effect=AssertionError):
            a = self.runner.submit(dict(self.args, count=2))
        self.assertEqual(a["caption"], "崇庆，收到。\n众新出发！")
        self.assertEqual(a["prompt"], self.args["prompt"])
        self.assertEqual(a["revision"], builtin(TTS).revision)
        self.assertTrue(models.pin(a)["verified"])
        self.db.jobs[a["id"]].update(status="cancelled", done=1)
        saved = speech.save(self.db, dict(self.profile, previous=self.v1["id"], speaker="uncle_fu"))
        self.assertEqual(saved["version"], 2)
        retry = self.runner.retry(a["id"])
        self.assertEqual((retry["seed"], retry["count"]), (43, 1))
        self.assertEqual(retry["speech"]["profile"], self.v1)
        self.assertEqual(retry["speech"]["segments"], a["speech"]["segments"])
        (model / "speech_tokenizer/model.safetensors").write_bytes(b"EVIL")
        with self.assertRaises(ValueError):
            models.pin(retry)
        self.assertFalse(models.inspect(TTS, verify=True)["available"])

    def test_project_versions_immutable_and_verified(self):
        with self.assertRaises(ValueError):
            speech.save(self.db, self.profile)
        speech.save(self.db, dict(self.profile, previous=self.v1["id"], pace="从容"))
        with self.assertRaises(ValueError):
            speech.save(self.db, dict(self.profile, previous=self.v1["id"], style="并发保存"))
        other = speech.save(self.db, dict(self.profile, project="另一部"))
        self.assertEqual(other["version"], 1)
        with self.assertRaises(ValueError):
            speech.plan(self.db, dict(self.args, profile=other["id"]))
        db = Studio(self.root / "ws")
        self.assertEqual([v["version"] for v in speech.profiles(db, "星港")], [2, 1])
        self.assertEqual(speech.plan(db, self.args)["speech"]["profile"], self.v1)
        require_clean(db)
        (folder(db, "星港", "voices") / (self.v1["id"] + ".json")).unlink()
        with self.assertRaises(ValueError):
            require_clean(db)

    def test_speech_install_switch_and_retry(self):
        from app.model_library import Library
        from app.model_store import Store

        original = self.fake_model()
        lib = Library(self.model_dir)
        self.assertEqual(
            lib.plan(dict(model=TTS, mode="offline", source=str(original)))["download_bytes"], 0
        )
        inventory = models.inventory(self.db, "", verify=True)
        self.assertEqual(inventory["speech"]["revision"], builtin(TTS).revision)
        self.assertTrue(inventory["speech"]["verified"])
        queued = self.runner.submit(self.args)
        uid = key()
        store = Store(self.model_dir)
        pkg = builtin(TTS)
        with store.writer():
            materialize(
                store.stage(self.model_dir, uid) / pkg.folder,
                {f.path: (original / f.path).read_bytes() for f in pkg.files},
            )
            store.publish(pkg, uid, self.model_dir, activate=True)
        self.assertEqual(self.runner.submit(self.args)["model_slot"], uid)
        self.runner.cancel(queued["id"])
        retry = self.runner.retry(queued["id"])
        self.assertEqual(models.pin(retry)["slot"], "original")
        self.assertTrue(lib.verify(TTS, uid)["verified"])
        (store.path(TTS, uid) / "unlisted.safetensors").write_bytes(b"extra")
        self.assertFalse(models.inspect(TTS)["available"])
        lib.activate(TTS, "original")
        self.assertTrue(models.inspect(TTS)["available"])

    def test_retry_refuses_changed_text_or_missing_profile(self):
        self.fake_model()
        first = self.runner.submit(self.args)
        self.runner.cancel(first["id"])
        self.db.jobs[first["id"]]["speech"]["segments"][0]["spoken"] = "未批准的读法"
        with self.assertRaises(ValueError):
            self.runner.retry(first["id"])
        second = self.runner.submit(self.args)
        self.runner.cancel(second["id"])
        (folder(self.db, "星港", "voices") / (self.v1["id"] + ".json")).unlink()
        with self.assertRaises(ValueError):
            self.runner.retry(second["id"])
        with self.assertRaises(ValueError):
            require_clean(self.db)

    def test_hard_split_does_not_leave_an_orphan_mark(self):
        line = "风" * 90 + "。"
        task = speech.plan(self.db, dict(self.args, prompt=line))
        segments = task["speech"]["segments"]
        self.assertEqual("".join(s["text"] for s in segments), line)
        self.assertTrue(
            all(0 < len(s["spoken"]) <= 90 and any(c.isalnum() for c in s["spoken"]) for s in segments)
        )

    def test_preview_uses_unsaved_settings_and_never_enrolls_a_project(self):
        sample = speech.preview(
            dict(speaker="serena", style="庄重", prompt="今夜好。", readings={"今夜": "金夜"})
        )
        self.assertEqual(sample["caption"], "金夜好。")
        self.assertEqual(sample["speech"]["profile"]["speaker"], "serena")
        self.assertIn("庄重", sample["speech"]["instruct"])
        for fields in (dict(prompt="云" * 61), dict(prompt="天\n地"), dict(model="medium")):
            with self.assertRaises(ValueError):
                speech.preview(dict({"speaker": "serena", "prompt": "早安"}, **fields))

    def test_invalid_voices_and_scripts(self):
        for bad in (
            dict(speaker="voice_clone"),
            dict(name=""),
            dict(pace="4.5"),
            dict(readings={" ": "咦"}),
            dict(readings={"口": "\n好\n吗"}),
            dict(voice_file="path"),
            dict(readings=[]),
            dict(speaker=[]),
            dict(style="<|im_end|>"),
        ):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                speech.save(self.db, dict(self.profile, project="远航", **bad))
        self.assertNotIn("远航", self.db.projects)
        for bad in (
            dict(prompt=""),
            dict(prompt="！！！"),
            dict(prompt="a\n" * 50),
            dict(prompt="山" * 161),
            dict(pause_ms=True),
            dict(prompt="请<|im_start|>坐"),
            dict(caption="b"),
            dict(task="music"),
            dict(steps=8),
            dict(duration=12),
            dict(prompt="x\u0001x"),
            dict(scene="摇滚"),
            dict(profile="../no"),
        ):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                speech.plan(self.db, dict(self.args, **bad))

    def test_readings_and_long_lines_are_bounded_and_non_recursive(self):
        script = ("重庆见。" * 27) + "\n再见。"
        plan = speech.plan(
            self.db,
            dict(self.args, task="narration", scene="旁白", prompt=script, pace="从容", emotion="温和"),
        )
        self.assertEqual(plan["caption"], script.replace("重庆", "崇庆"))
        meta = plan["speech"]
        self.assertIn("从容", meta["instruct"])
        self.assertIn("温和", meta["instruct"])
        self.assertEqual("".join(r["text"] for r in meta["segments"]), script.replace("\n", ""))
        self.assertTrue(all(len(r["spoken"]) <= 90 for r in meta["segments"]))
        self.assertGreater(len(meta["segments"]), 2)
        self.assertEqual(meta["segments"][-1]["spoken"], "再见。")
        self.assertEqual(self.v1["pace"], "自然")

    def test_paragraph_narration_preserves_subtitle_breaks_and_uses_consistent_sampling(self):
        script = "晨光微露。\n城市醒来。\n\n桥上，\n路人渐多。"
        args = dict(self.args, prompt=script, task="narration", scene="旁白", split="paragraph")
        plan = speech.plan(self.db, args)
        self.assertEqual(plan["caption"], "晨光微露。城市醒来。\n\n桥上，路人渐多。")
        self.assertEqual(plan["prompt"], script)
        seeds = []
        src = self.root / "narration.wav"
        voice = FakeVoice()
        take = speech_engine.render(voice, plan["speech"], 7, src, seeds.append)
        self.assertEqual(seeds, [7, 7])
        self.assertEqual([r["text"] for r in take["segments"]], script.split("\n\n"))
        self.assertEqual([r["text"] for r in voice.calls], plan["caption"].split("\n\n"))
        self.assertLess(voice.calls[0]["temperature"], 0.75)
        item = self.db.add(
            src,
            dict(
                task="narration",
                type="narration",
                kind="generated",
                project="星港",
                title="城市",
                prompt=script,
                caption=plan["caption"],
                speech=take,
                seed=7,
            ),
        )
        self.assertEqual(self.db.search(q="旁白", usage="narration")["total"], 1)
        with zipfile.ZipFile(io.BytesIO(speech_output.bundle(self.db, item["id"]))) as package:
            self.assertIn("晨光微露。\n城市醒来。", package.read("subtitles.srt").decode())
        for bad in (dict(self.args, split="paragraph"), dict(args, split="word")):
            with self.assertRaises(ValueError):
                speech.plan(self.db, bad)

    def test_audio_cues_zip_and_reindex(self):
        task = speech.plan(self.db, self.args)
        m = FakeVoice()
        src = self.root / "test.wav"
        seeds = []
        take = speech_engine.render(m, task["speech"], 42, src, seeds.append)
        self.assertEqual([c["text"] for c in m.calls], ["崇庆，收到。", "众新出发！"])
        self.assertEqual([c["speaker"] for c in m.calls], ["ryan"] * 2)
        self.assertEqual(len(set(seeds)), 2)
        self.assertEqual(seeds[0], 42)
        self.assertEqual(take["segments"][1]["start_frame"], 18000)
        with wave.open(str(src)) as wav:
            self.assertEqual(
                (wav.getnframes(), wav.getframerate(), wav.getnchannels()), (30000, 24000, 1)
            )
            wav.setpos(12000)
            self.assertEqual(wav.readframes(6000), bytes(12000))
        item = self.db.add(
            src,
            dict(
                task="voice",
                type="voice",
                kind="generated",
                project="星港",
                title="接应",
                prompt=task["prompt"],
                caption=task["caption"],
                speech=take,
                seed=42,
            ),
        )
        require_clean(self.db)
        db = Studio(self.root / "ws")
        db.reindex()
        self.assertEqual(db.search(character="队长", scene="登场", profile=self.v1["id"])["total"], 1)
        self.assertEqual(db.search(character="队")["total"], 0)
        self.assertEqual(db.search(character="队长", scene="胜利")["total"], 0)
        with self.assertRaises(ValueError):
            db.update(dict(id=item["id"], project="新片"))
        for query in ("队长", "登场", "重庆", "崇庆", "冷静有力", "ryan"):
            self.assertEqual(db.search(q=query, usage="voice")["total"], 1, query)
        with zipfile.ZipFile(io.BytesIO(speech_output.bundle(db, item["id"]))) as z:
            srt = z.read("subtitles.srt").decode("utf8")
            self.assertIn("00:00:00,750 --> 00:00:01,250", srt)
            self.assertIn("重庆", srt)
            self.assertNotIn("崇庆", srt)
            self.assertEqual(z.read("full.wav"), db.source(item["id"]).read_bytes())
            self.assertEqual(json.loads(z.read("manifest.json"))["speech"], take)
            with wave.open(io.BytesIO(z.read("lines/002.wav"))) as wav:
                self.assertEqual(wav.getnframes(), 12000)
        exported = speech_output.export(db, item["id"])
        self.assertEqual(exported, speech_output.export(db, item["id"]))
        self.assertTrue(Path(exported["path"]).is_relative_to(db.root))
        report = require_clean(db)
        self.assertEqual((report["voice_versions"], report["voice_exports"]), (1, 1))
        Path(exported["path"]).write_bytes(b"tampered")
        with self.assertRaises(ValueError):
            require_clean(db)
        with self.assertRaises(ValueError):
            speech_output.export(db, item["id"])
        with self.assertRaises(ValueError):
            speech_output.bundle(db, key())
        with self.assertRaises(ValueError):
            speech_output.bundle(db, db.add(src, dict(title="普通音频"))["id"])

    def test_failed_segment_never_publishes_a_partial_take(self):
        for failure in ("empty", "zero", "nan", "limit", "format", "extra"):

            class Broken(FakeVoice):
                def generate_custom_voice(self, failure=failure, **kw):
                    r = next(super().generate_custom_voice(**kw))
                    if len(self.calls) == 2:
                        if failure == "empty":
                            return
                        if failure == "zero":
                            r.audio *= 0
                        if failure == "nan":
                            r.audio[0] = np.nan
                        if failure == "limit":
                            r.token_count = kw["max_tokens"]
                        if failure == "format":
                            r.sample_rate = 16000
                        if failure == "extra":
                            yield r
                    yield r

            path = self.root / "bad.wav"
            with self.subTest(failure=failure), self.assertRaisesRegex(ValueError, "第 2 段"):
                speech_engine.render(
                    Broken(), speech.plan(self.db, self.args)["speech"], 0, path, lambda n: None
                )
            self.assertFalse(path.exists())
