"""Only the selected line reaches the model. Edited takes remain verifiable PCM."""

import json
import wave
from copy import deepcopy
from io import BytesIO
from types import SimpleNamespace
from zipfile import ZipFile

import numpy as np

from app import audition, speech_engine, speech_output, voice_refs
from app.records import digest
from tests.test_voice_direction import DirectorFixture


def pcm(path):
    with wave.open(str(path), "rb") as f:
        return np.frombuffer(f.readframes(f.getnframes()), "<i2")


class Tones:
    def __init__(self, offset=0):
        self.calls = []
        self.offset = offset

    def extract_speaker_embedding(self, x):
        return np.array([0.2, 1.0])

    def generate(self, text, **kwargs):
        self.calls.append(text)
        self.extract_speaker_embedding([])
        x = np.sin(np.arange(12000) * np.pi * (360 + self.offset) / 12000) * 0.24
        # Include an internal pause and a quiet consonant that must survive.
        y = np.r_[x, np.zeros(9600), x * 0.04, x]
        yield SimpleNamespace(audio=y, sample_rate=24000, token_count=18)


class EditFixture(DirectorFixture):
    def make(self, offset=0, **args):
        job = self.runner.prepare(dict(self.data, **args))
        path = self.root / "take.wav"
        meta = job["speech"]
        ref, guides = voice_refs.render_sources(self.db.root, meta)
        rendered = speech_engine.render(
            Tones(offset), meta, job["seed"], path, lambda s: None, reference=ref, sources=guides
        )
        return self.db.add(
            path,
            dict(
                project="港口",
                kind="generated",
                type="voice",
                task="voice",
                model=job["model"],
                revision=job["revision"],
                title="前线指令",
                seed=job["seed"],
                speech=rendered,
                prompt=job["prompt"],
                caption=job["caption"],
            ),
        )

    def setUp(self):
        super().setUp()
        self.base = self.make()
        self.req = dict(id=self.base["id"], project="港口")
        self.orig = pcm(self.db.source(self.base["id"]))


class EditTests(EditFixture):
    def test_rerecord_one_segment_and_restore_all_others_exactly(self):
        from app import voice_edit

        for part in (1, 2):
            data = dict(self.req, part=part, seed=811)
            if part == 2:
                data.update(protection="identity", contrast="steady")
            j = voice_edit.prepare_retake(self.runner, data)
            self.assertEqual(j["seed"], 811)
            for index in range(j["count"]):
                m = Tones(50)
                calls = []
                recipe = audition.recipe(j, index)
                source = voice_edit.locked(self.db.root, j, recipe)
                ref, guides = voice_refs.render_sources(self.db.root, recipe)
                path = self.root / "pickup.wav"
                result = speech_engine.render(
                    m,
                    recipe,
                    audition.take_seed(j, index),
                    path,
                    calls.append,
                    reference=ref,
                    sources=guides,
                    pickup=source,
                )
                self.assertEqual(m.calls, [recipe["segments"][part - 1]["spoken"]])
                self.assertEqual(calls, [(811 + (part - 1) * 0x9E3779B9) % (2**32)])
                self.assertEqual(result["edit"]["method"], "retake")
                other = 2 - part
                self.assertEqual(result["segments"][other], self.base["speech"]["segments"][other])
                a = result["segments"][other]["start_frame"]
                b = result["segments"][other]["end_frame"]
                np.testing.assert_array_equal(pcm(path)[a:b], self.orig[a:b])
                self.assertFalse(np.array_equal(pcm(path), self.orig))
                self.assertEqual(digest(self.db.source(self.base["id"])), self.base["sha256"])
                voice_edit.check_result(self.db.root, j, result, index, path)
                altered = deepcopy(result)
                altered["segments"][other]["seed"] += 1
                with self.assertRaises(ValueError):
                    voice_edit.check_result(self.db.root, j, altered, index, path)

    def test_retake_checks_identity_text_revision_and_source_again_on_retry(self):
        from app import voice_edit

        for change in [
            dict(part=0),
            dict(part=3),
            dict(project="陌生"),
            dict(part=True),
            dict(prompt="新台词"),
            dict(part=1, protection="steady"),
            dict(source="/etc/passwd"),
        ]:
            with self.assertRaises(ValueError):
                voice_edit.prepare_retake(self.runner, {**self.req, "part": 2, **change})
        j = voice_edit.prepare_retake(
            self.runner, dict(self.req, part=2, protection="steady", contrast="identity")
        )
        self.runner._enqueue(j)
        j.update(status="error", done=1, ids=["e" * 20])
        retry = self.runner.prepare_retry(j["id"])
        self.assertEqual(retry["retake"], j["retake"])
        self.assertEqual(audition.recipe(retry, 0)["beats"][1]["protection"], "identity")
        forged = deepcopy(retry)
        forged["speech"]["beats"][0]["pause_ms"] = 999
        with self.assertRaises(ValueError):
            voice_edit.locked(self.db.root, forged, forged["speech"])
        self.db.source(self.base["id"]).write_bytes(b"changed")
        with self.assertRaises(ValueError):
            self.runner.prepare_retry(j["id"])

    def test_cross_take_pause_edit_updates_subtitles_and_preserves_pcm(self):
        from app import voice_edit
        from app.store import Studio
        from app.transfer import make_backup, restore, verify

        alt = self.make(30, seed=123)
        info = voice_edit.editor(self.db, self.req)
        self.assertEqual({s["id"] for s in info["candidates"]}, {self.base["id"], alt["id"]})
        self.assertEqual(info["segments"][1]["pauses"][0]["duration_ms"], 400)
        self.assertTrue(info["segments"][1]["peaks"])
        data = dict(
            self.req,
            parts=[
                dict(source=self.base["id"], pause_ms=200),
                dict(source=alt["id"], cuts=[dict(index=0, remove_ms=260)]),
            ],
        )
        preview = voice_edit.compose(self.db, data, preview=True)
        self.assertEqual(len(self.db.items), 2)
        it = voice_edit.compose(self.db, data)
        self.assertEqual(it["parents"], [self.base["id"], alt["id"]])
        self.assertEqual(it["speech"]["edit"]["method"], "compose")
        self.assertNotIn("screening", it["speech"])
        self.assertEqual(self.db.source(it["id"]).read_bytes(), preview)
        first, last = it["speech"]["segments"]
        self.assertEqual(last["seed"], alt["speech"]["segments"][1]["seed"])
        self.assertEqual(last["start_frame"], first["end_frame"] + 4800)
        self.assertEqual(last["end_frame"] - last["start_frame"], 45600 - 6240)
        raw = pcm(self.db.source(it["id"]))
        np.testing.assert_array_equal(raw[:45600], self.orig[:45600])
        self.assertFalse(raw[45600:50400].any())
        y = pcm(self.db.source(alt["id"]))[48600:]
        np.testing.assert_array_equal(raw[50400:], np.r_[y[:12000], np.zeros(3360), y[21600:]])
        with ZipFile(BytesIO(speech_output.bundle(self.db, it["id"]))) as z:
            self.assertIn("00:00:02,100 --> 00:00:03,740", z.read("subtitles.srt").decode())
            self.assertEqual(
                json.loads(z.read("manifest.json"))["speech"]["edit"], it["speech"]["edit"]
            )
        self.assertEqual(digest(self.db.source(self.base["id"])), self.base["sha256"])
        make_backup(self.db.root, self.root / "save")
        restore(self.root / "save", self.root / "copy")
        copy = Studio(self.root / "copy")
        self.assertTrue(verify(copy)["ok"])
        self.assertEqual(copy.get(it["id"])["speech"], it["speech"])
        copy.items[it["id"]]["speech"]["edit"]["parts"][1]["source"]["sha256"] = "0" * 64
        self.assertFalse(verify(copy)["ok"])

    def test_choose_an_edit_for_its_original_batch_line_only(self):
        from app import voice_batches, voice_edit
        from app.transfer import verify
        from tests.test_voice_batches import BatchTests

        text = self.data["prompt"]
        beats = [dict(text=b["text"], pause_ms=b.get("pause_ms", 0)) for b in self.data["beats"]]
        script = "\n".join(
            json.dumps(dict(line_id=k, profile=self.first["id"], beats=beats, prompt=text, seed=48))
            for k in ("a", "b")
        )
        data = dict(project="港口", script=script)
        plan = voice_batches.plan(self.db, data)
        self.assertTrue(plan["ready"], plan.get("errors"))
        batch = voice_batches.start(self.runner, dict(data, token=plan["token"]))
        for row in batch["rows"]:
            BatchTests.finish(self, row, 1)

        def read():
            return voice_batches.snapshot(self.db, "港口", batch["id"])

        a, b = [r["ids"][0] for r in read()["rows"]]

        def edited(base, gap):
            return voice_edit.compose(
                self.db,
                dict(project="港口", id=base, parts=[dict(source=base, pause_ms=gap), dict(source=b)]),
            )

        first = edited(a, 45)
        final = edited(first["id"], 60)
        before = read()
        self.assertEqual(before["takes"], 2)
        self.assertEqual(before["rows"][0]["ids"], [a])
        self.assertEqual({t["id"] for t in before["rows"][0]["edits"]}, {first["id"], final["id"]})
        self.assertFalse(before["rows"][1].get("edits"))

        def pack(pick):
            return voice_batches.export(self.db, "港口", batch["id"], pick)

        with self.assertRaises(ValueError):
            pack({"b": final["id"]})
        with self.assertRaises(ValueError):
            pack({"a": b})
        raw = pack({})
        result = pack({"a": final["id"]})
        self.assertNotEqual(result["id"], raw["id"])
        self.assertEqual(len(read()["deliveries"]), 2)
        with ZipFile(result["path"]) as z:
            entry = json.loads(z.read("manifest.json"))["lines"][0]
            self.assertEqual(entry["edit"], final["speech"]["edit"])
            self.assertEqual(entry["segments"], final["speech"]["segments"])
            self.assertEqual(z.read("audio/a.wav"), self.db.source(final["id"]).read_bytes())
            self.assertEqual(z.read("subtitles/a.srt").decode(), speech_output.subtitles(final))
        self.assertTrue(verify(self.db)["ok"])
        self.db.source(a).write_bytes(b"lost original")
        with self.assertRaises(ValueError):
            pack({"a": final["id"]})

    def test_rejects_wrong_versions_text_and_out_of_bounds_trims(self):
        from app import voice_edit

        other = self.actor(self.design_ref(label="别的"), name="副手")
        wrong = self.make(
            90,
            profile=other["id"],
            beats=[dict(text=b["text"], pause_ms=b.get("pause_ms", 0)) for b in self.data["beats"]],
        )
        self.assertNotIn(
            wrong["id"], [s["id"] for s in voice_edit.editor(self.db, self.req)["candidates"]]
        )
        normal = dict(source=self.base["id"])
        for change in [
            dict(source=wrong["id"]),
            dict(source="../../a"),
            dict(pause_ms=1),
            dict(offset=18),
            dict(cuts=[dict(index=0, remove_ms=390)]),
            dict(cuts=[dict(index=0, remove_ms=-1)]),
            dict(cuts=[dict(index=1, remove_ms=1)]),
            dict(cuts=[dict(index=0, remove_ms=1)] * 2),
        ]:
            with self.subTest(change=change), self.assertRaises(ValueError):
                voice_edit.compose(self.db, dict(self.req, parts=[normal, dict(normal, **change)]))
        self.assertEqual(len(self.db.items), 2)
        with self.assertRaises(ValueError):
            voice_edit.compose(self.db, dict(self.req, parts=[normal, normal]))

    def test_detection_never_shortens_onsets_breath_or_non_silent_audio(self):
        from app import voice_timing as voice_edit

        tone = np.rint(240 * np.sin(np.arange(24000) * 0.25)).astype("<i2")
        self.assertEqual(voice_edit.pauses(tone), [])
        self.assertEqual(voice_edit.pauses(np.zeros(22000, dtype="<i2")), [])
        x = np.r_[np.zeros(6000, dtype="<i2"), tone, np.zeros(6000, dtype="<i2")]
        gaps = voice_edit.pauses(x)
        self.assertEqual(len(gaps), 2)
        self.assertTrue(all(0 < i["max_ms"] <= 150 for i in gaps))
