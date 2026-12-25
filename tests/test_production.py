"""Independent mixes, review decisions and reproducible deliveries on synthetic WAVs."""

import io
import json
import tempfile
import unittest
import wave
from pathlib import Path

import numpy as np

from app.records import digest
from app.store import Studio
from app.transfer import make_backup, restore, verify


def sound(path, rate, values):
    pcm = np.asarray(values, dtype="<i2")
    with wave.open(str(path), "wb") as w:
        w.setparams((pcm.shape[1], 2, rate, 0, "NONE", ""))
        w.writeframes(pcm.tobytes())
    return path


def decode(raw):
    with wave.open(io.BytesIO(raw), "rb") as w:
        return w.getframerate(), np.frombuffer(w.readframes(w.getnframes()), dtype="<i2").reshape(
            -1, w.getnchannels()
        )


class ProductionCase(unittest.TestCase):
    def setUp(self):
        t = tempfile.TemporaryDirectory()
        self.addCleanup(t.cleanup)
        self.temp = Path(t.name)
        self.workspace = self.temp / "workspace"
        self.workspace.mkdir()
        self.db = Studio(self.workspace)
        self.audio = self.temp / "source.wav"
        sound(self.audio, 48000, np.tile([2400, -1200], (4800, 1)))
        self.a = self.db.add(self.audio, {"title": "Rain", "project": "A", "projects": ["B"]})["id"]
        self.b = self.db.add(
            sound(self.audio, 24000, np.full((2400, 1), 800)), {"title": "Torch", "project": "A"}
        )["id"]
        self.db.annotate(self.a, "A", {"target": "fx/rain.wav", "rights": "test only"})
        self.db.annotate(self.b, "A", {"target": "fx/torch.wav"})
        self.mix = {"layers": [{"id": self.a}, {"id": self.b, "at": 0.05, "pan": 1}]}
        self.context = {"project": "A", "id": self.a}
        self.p = self.db.production

    def save(self, **kwargs):
        return self.p.save_mix({**self.context, "recipe": self.mix, "note": "warm", **kwargs})

    def approve(self, rec):
        return self.p.decide(
            {**self.context, "version": rec["version"], "status": "approved", "note": "use this"}
        )


class MixTests(ProductionCase):
    def test_sample_timeline_channels_gain_mute_solo_and_start(self):
        original = self.db.source(self.a).read_bytes()
        rate, x = decode(self.p.preview({**self.context, "recipe": self.mix}))
        self.assertEqual((rate, x.shape), (48000, (7200, 2)))
        self.assertEqual(x[400].tolist(), [2400, -1200])
        self.assertEqual(x[3200][0], 2400)
        self.assertGreater(x[3200][1], -550)
        self.assertEqual(x[6000][0], 0)
        self.mix["layers"][0].update(solo=True, start=0.025, length=0.025, gain_db=-6.0206, fade_out=4)
        _, x = decode(self.p.preview({**self.context, "recipe": self.mix}))
        self.assertEqual(len(x), 7200)
        self.assertEqual(x[500].tolist(), [1200, -600])
        self.assertFalse(x[1199:].any())
        self.assertEqual(original, self.db.source(self.a).read_bytes())
        self.assertFalse(self.p.history(self.a, "A")["versions"])
        self.assertEqual(len(self.db.items), 2)

    def test_validation_prevents_untrusted_inputs(self):
        for layer in (
            {"id": self.a, "start": 11},
            {"id": self.a, "mute": True},
            {"id": self.a, "gain_db": float("nan")},
            {"id": self.b, "speed": 0},
            {"id": "../x"},
            {"id": self.b, "command": "never"},
            {"kind": "other"},
        ):
            with self.subTest(layer=layer), self.assertRaises(ValueError):
                self.save(recipe={"layers": [layer]})
        with self.assertRaises(ValueError):
            self.save(project="B")
        self.assertFalse(self.p.history(self.a, "A")["versions"])
        with self.assertRaises(ValueError):
            self.save(recipe={"layers": [{"id": self.a}] * 33})
        with self.assertRaises(ValueError):
            self.save(recipe={"layers": [{"id": self.a}], "duration": 0.01})
        self.db.source(self.a).write_bytes(self.db.source(self.b).read_bytes())
        with self.assertRaisesRegex(ValueError, "摘要"):
            self.save()

    def test_spatial_groups_and_wrapped_layers_reopen(self):
        tone = 2000 * np.sin(np.arange(44100) * 2 * np.pi * 221 / 44100)
        item = self.db.add(
            sound(self.audio, 44100, np.column_stack([tone, tone])), {"title": "Wind", "project": "A"}
        )
        base = {
            "kind": "sample",
            "id": item["id"],
            "start": 0.05,
            "at": 0.01,
            "length": 0.1,
            "fade_in": 2,
            "fade_out": 30,
            "low": 80,
            "high": 2200,
        }
        group = {"duration": 0.14, "drive": 0.4, "room": 0.15, "level": -8, "trim": -4}
        r = self.save(
            recipe={
                "layers": [{**base, "pan": -0.5, "pan_end": 0.45, "width": 0.84, "group": 0}],
                "groups": [group],
                "duration": 0.14,
            }
        )
        self.assertEqual(r["sha256"], self.save(recipe=r["recipe"])["sha256"])
        self.assertEqual(r["stats"]["channels"], 2)
        cycle = self.save(
            recipe={
                "layers": [{**base, "at": 0, "wrap": 0.05, "phase": 0.32}],
                "rate": 24000,
                "loop_peak": 0.83,
            }
        )
        self.assertAlmostEqual(cycle["stats"]["peak_db"], -1.62, places=2)
        for bad in [
            dict(layers=[{**base, "group": 1}], groups=[group]),
            dict(layers=[{**base, "wrap": 2}]),
        ]:
            with self.assertRaises(ValueError):
                self.save(recipe=bad)

    def test_synth_layers_deterministic_and_no_overflow(self):
        layers = [
            {"kind": "body", "freq": 140},
            {"kind": "line", "freq": 210},
            {"kind": "air", "seed": 8, "length": 0.2},
        ]
        recipe = {"duration": 0.2, "gain_db": 12, "layers": layers, "normalize": True}
        first = self.save(recipe=recipe)
        second = self.save(recipe=recipe)
        self.assertEqual(first["sha256"], second["sha256"])
        self.assertGreater(first["stats"]["peak_db"], -0.02)
        self.assertTrue(first["stats"]["reduction_db"] > 9)
        self.assertEqual(first["number"], 1)
        self.assertEqual(second["number"], 2)

    def test_saved_versions_reopen_reject_revert_and_backup(self):
        v1 = self.save()
        original = self.p.wave(self.a, "A", v1["version"]).read_bytes()
        self.assertEqual(original, self.p.preview({**self.context, "recipe": v1["recipe"]}))
        self.approve(v1)
        v2 = self.save(recipe={**self.mix, "gain_db": -6}, parent=v1["version"])
        self.assertNotEqual(v2["sha256"], v1["sha256"])
        self.p.decide(
            {**self.context, "version": v2["version"], "status": "rejected", "note": "too soft"}
        )
        state = self.p.history(self.a, "A")
        self.assertEqual(state["selected"], v1["version"])
        self.assertEqual(state["versions"][0]["status"], "rejected")
        self.approve(v2)
        self.approve(v1)
        self.assertEqual(self.p.history(self.a, "B")["versions"], [])
        self.assertEqual(self.db.detail(self.a, "A")["selected"], v1["version"])
        self.assertEqual(self.db.detail(self.b, "A")["mix_uses"][0]["id"], self.a)
        self.assertEqual(len(self.db.search(project="A")["items"]), 2)
        self.assertEqual(self.p.wave(self.a, "A", v1["version"]).read_bytes(), original)
        self.assertEqual(len(self.db.items), 2)
        self.assertTrue(verify(self.db)["ok"])
        make_backup(self.workspace, self.temp / "backup")
        restore(self.temp / "backup", self.temp / "copy")
        copy = Studio(self.temp / "copy")
        old = copy.production.history(self.a, "A")
        self.assertEqual(old["selected"], v1["version"])
        self.assertEqual(len(old["decisions"]), 4)
        self.assertEqual(copy.production.wave(self.a, "A", v1["version"]).read_bytes(), original)
        copy.production.decide({**self.context, "version": "", "status": "original"})
        self.assertEqual(copy.production.history(self.a, "A")["selected"], "")
        self.assertEqual(self.p.history(self.a, "A")["selected"], v1["version"])
        self.p.wave(self.a, "A", v1["version"]).write_bytes(b"corrupt")
        self.assertFalse(verify(self.db)["ok"])


class DeliveryTests(ProductionCase):
    def test_plan_pin_approved_and_diff(self):
        pack = {"project": "A", "items": [{"id": self.a}, {"id": self.b}]}
        dry = self.p.delivery(pack)
        self.assertFalse(dry["committed"])
        self.assertEqual({v["change"] for v in dry["items"]}, {"added"})
        self.assertEqual(self.p.deliveries("A"), [])
        out = self.p.delivery({**pack, "apply": True, "token": dry["token"]})
        root = Path(out["path"])
        self.assertEqual(digest(root / "audio/fx/rain.wav"), self.db.get(self.a)["sha256"])
        self.assertTrue((root / "manifest.json").is_file())
        self.approve(self.save())
        with self.assertRaisesRegex(ValueError, "预检"):
            self.p.delivery({**pack, "apply": True, "token": dry["token"]})
        updated = self.p.delivery({**pack, "changed_only": True})
        self.assertEqual([v["change"] for v in updated["items"]], ["changed", "same"])
        delta = self.p.delivery(
            {**pack, "changed_only": True, "token": updated["token"], "apply": True}
        )
        actual = Path(delta["path"])
        self.assertFalse((actual / "audio/fx/torch.wav").exists())
        self.assertEqual(digest(actual / "audio/fx/rain.wav"), updated["items"][0]["sha256"])
        rec = json.loads((actual / "manifest.json").read_text())
        self.assertEqual(rec["base"], out["id"])
        self.assertEqual(rec["items"][0]["rights"], "test only")
        self.assertEqual(len(Studio(self.workspace).production.deliveries("A")), 2)
        self.assertTrue(verify(self.db)["ok"])
        (root / "audio/fx/torch.wav").unlink()
        self.assertFalse(verify(self.db)["ok"])

    def test_saved_edit_fallback_and_invalid_paths_never_write(self):
        self.db.annotate(self.a, "A", {"edit": {"end": 0.04}})
        for name in (
            "../x.wav",
            "/x/y.wav",
            "../.a",
            "fx/../../escape.wav",
            "fx\\outside.wav",
            "fx/../x.wav",
            "fx/torch.wav",
            "fx/TORCH.WAV",
            "fx//empty.wav",
            "fx/readme.txt",
        ):
            with self.subTest(name=name), self.assertRaises(ValueError):
                self.p.delivery(
                    {"project": "A", "items": [{"id": self.a, "target": name}, {"id": self.b}]}
                )
        self.assertFalse(self.p.deliveries("A"))
        pack = {"project": "A", "items": [{"id": self.a, "mode": "edit"}]}
        dry = self.p.delivery(pack)
        with self.assertRaises(ValueError):
            self.p.delivery({**pack, "apply": True})
        out = self.p.delivery({**pack, "apply": True, "token": dry["token"]})
        self.assertEqual(
            decode((Path(out["path"]) / "audio/fx/rain.wav").read_bytes())[1].shape, (1920, 2)
        )
        self.assertFalse(self.db.history)
