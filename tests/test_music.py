import io
import tempfile
import unittest
import wave
from pathlib import Path

import numpy as np
from scipy.io import wavfile

from app.records import digest
from app.store import Studio
from app.transfer import make_backup, restore, verify


def samples(data):
    with wave.open(io.BytesIO(data), "rb") as f:
        return np.frombuffer(f.readframes(f.getnframes()), "<i2").reshape(-1, f.getnchannels())


class MusicTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.ws = self.root / "studio"
        self.ws.mkdir()
        self.db = Studio(self.ws)
        self.rate = 8000
        rng = np.arange(4 * self.rate)
        x = (np.sin(rng * 0.005) * 14000 + np.cos(rng * 0.001) * 8000).astype(np.int16)
        self.x = np.column_stack([x, -x])
        p = self.root / "song.wav"
        wavfile.write(p, self.rate, self.x)
        self.item = self.db.add(p, dict(title="Embers", type="music", project="A", projects=["B"]))
        self.asset = self.item["id"]
        self.ctx = dict(id=self.asset, project="A")
        self.config = dict(start=0.5, end=3.5, bpm=80, meter="4/4", crossfade_ms=100, notes="one bar")
        self.m = self.db.music

    def req(self, **changes):
        return {**self.ctx, "settings": {**self.config, **changes}}

    def test_music_slice_is_exact_without_blend_and_keeps_beat_with_preroll(self):
        for part, begin, end in [("intro", 0, 4000), ("loop", 4000, 28000), ("outro", 28000, 32000)]:
            out = samples(self.m.preview(dict(self.req(crossfade_ms=0), part=part)))
            np.testing.assert_array_equal(out, self.x[begin:end])
        plan = self.m.plan(self.req())
        self.assertEqual(plan["loop_frames"], 24000)
        self.assertAlmostEqual(plan["bars"], 1)
        self.assertEqual(plan["method"], "pre")
        x = samples(self.m.preview(dict(self.req(), part="loop")))
        np.testing.assert_array_equal(x[0], self.x[4000])
        np.testing.assert_array_equal(x[-1], self.x[3999])
        out = samples(self.m.preview(dict(self.req(), part="outro")))
        np.testing.assert_array_equal(out[0], x[0])
        seam = samples(self.m.preview(dict(self.req(), part="seam")))
        np.testing.assert_array_equal(seam[len(seam) // 2 - 1 : len(seam) // 2 + 1], x[[-1, 0]])
        self.assertEqual(self.m.history(self.asset, "A")["exports"], [])
        self.assertEqual(digest(self.db.source(self.asset)), self.item["sha256"])

    def test_postroll_and_full_track_overlap_report_real_length(self):
        plan = self.m.plan(self.req(start=0))
        self.assertEqual(plan["method"], "post")
        x = samples(self.m.preview(dict(self.req(start=0), part="loop")))
        np.testing.assert_array_equal(x[0], self.x[28000])
        np.testing.assert_array_equal(x[-1], self.x[27999])
        req = self.req(start=0, end=4)
        plan = self.m.plan(req)
        self.assertEqual(plan["method"], "overlap")
        self.assertEqual(plan["loop_frames"], 31200)
        x = samples(self.m.preview(dict(req, part="loop")))
        self.assertEqual(len(x), 31200)
        np.testing.assert_array_equal(x[[0, -1]], self.x[[800, 799]])
        package = self.m.export(req)
        self.assertEqual(set(package["parts"]), {"loop"})
        with self.assertRaises(ValueError):
            self.m.preview(dict(req, part="intro"))

    def test_isolation_backup_and_tamper_checks(self):
        s = self.m.save(dict(self.req(), expected=""))
        self.assertEqual(s["settings"]["notes"], "one bar")
        with self.assertRaises(ValueError):
            self.m.save(dict(self.req(start=0), expected=""))
        pkg = self.m.export(self.req(gain_db=-6.0206))
        self.assertEqual(set(pkg["parts"]), {"intro", "loop", "outro"})
        self.assertEqual(pkg["source"]["sha256"], self.item["sha256"])
        self.assertEqual(pkg["parts"]["loop"]["frames"], 24000)
        p = self.m.file(self.asset, "A", pkg["version"], "loop")
        self.assertEqual(digest(p), pkg["parts"]["loop"]["sha256"])
        self.assertLessEqual(np.max(np.abs(samples(p.read_bytes()))), 11001)
        self.assertEqual(self.m.history(self.asset, "B")["exports"], [])
        with self.assertRaises(ValueError):
            self.m.file(self.asset, "B", pkg["version"], "intro")
        for bad in ("foo", "../manifest", "manifest.json", "../../test"):
            with self.assertRaises(ValueError):
                self.m.file(self.asset, "A", pkg["version"], bad)
        make_backup(self.ws, self.root / "snapshot")
        restore(self.root / "snapshot", self.root / "restored")
        db = Studio(self.root / "restored")
        view = db.music.history(self.asset, "A")
        self.assertEqual(view["settings"]["notes"], "one bar")
        self.assertEqual(view["exports"][0]["version"], pkg["version"])
        p.write_bytes(b"damaged")
        self.assertFalse(verify(self.db)["ok"])
        self.assertTrue(verify(db)["ok"])
        self.assertFalse(verify(Studio(self.ws))["ok"])

    def test_invalid_regions_and_concurrent_project_isolation(self):
        for change in [
            dict(end=0.5),
            dict(end=4.01),
            dict(start=-0.1),
            dict(start=float("nan")),
            dict(start=1, end=1.01),
            dict(bpm=-1),
            dict(crossfade_ms=1600),
            dict(meter="other"),
            dict(gain_db=30),
            dict(output="../bad.wav"),
        ]:
            with self.subTest(change=change), self.assertRaises(ValueError):
                self.m.export(self.req(**change))
        with self.assertRaises(ValueError):
            self.m.plan(dict(self.req(), project="C"))
        self.assertFalse(self.m.history(self.asset, "A")["exports"])
        self.db.source(self.asset).write_bytes(b"broken")
        with self.assertRaises(ValueError):
            self.m.export(self.req())

    def test_detach_and_reattach_preserves_prior_music_cues(self):
        self.m.save(self.req())
        rec = self.m.export(self.req())
        self.db.update(dict(id=self.asset, project="B", projects=[]))
        self.assertTrue(verify(Studio(self.ws))["ok"])
        with self.assertRaises(ValueError):
            self.m.history(self.asset, "A")
        with self.assertRaises(ValueError):
            self.m.file(self.asset, "A", rec["version"], "loop")
        self.db.update(dict(id=self.asset, project="B", projects=["A"]))
        self.assertEqual(self.m.history(self.asset, "A")["exports"][0]["version"], rec["version"])

    def test_unset_tempo_roundtrips_without_reviving_generated_bpm(self):
        item = self.db.add(
            self.root / "song.wav",
            dict(title="Free", type="music", project="A", music=dict(bpm=92, meter="6/8")),
        )
        ctx = dict(id=item["id"], project="A")
        self.assertIsNotNone(self.m.plan(ctx)["bars"])
        self.m.save(dict(ctx, settings=dict(bpm=None)))
        reopened = Studio(self.ws).music
        settings = reopened.history(item["id"], "A")["settings"]
        plan = reopened.plan(dict(ctx, settings=settings))
        self.assertIsNone(plan["bars"])
        self.assertEqual(plan["settings"]["meter"], "6/8")

    def test_search_accepts_full_model_id_recorded_on_asset(self):
        model = "studio/" + "long-music-model-" * 6
        item = self.db.add(self.root / "song.wav", dict(title="Long id", project="A", model=model))
        self.assertEqual([i["id"] for i in self.db.search(model=model)["items"]], [item["id"]])

    def test_long_audio_survives_reload_search_and_export(self):
        p = self.root / "long.wav"
        wavfile.write(p, 8000, np.full(153 * 8000, 1200, dtype=np.int16))
        item = self.db.add(
            p,
            dict(
                title="Under a pale moon",
                type="music",
                project="B",
                model="local-instrument",
                music=dict(meter="6/8", bpm=92),
            ),
        )
        db = Studio(self.ws)
        result = db.search(project="B", usage="music", q="local-instrument 92")
        self.assertEqual([i["id"] for i in result["items"]], [item["id"]])
        self.assertEqual(db.search(q="moon", model="local-instrument")["total"], 1)
        self.assertEqual(db.search(q="moon", model="other")["total"], 0)
        out = db.music.export(
            dict(id=item["id"], project="B", settings=dict(start=5, end=150, crossfade_ms=400))
        )
        self.assertEqual(out["parts"]["loop"]["frames"], 145 * 8000)
        self.assertTrue(verify(Studio(self.ws))["ok"])
