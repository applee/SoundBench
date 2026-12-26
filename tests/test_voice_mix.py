"""Speech against real library tracks, never promote a mix to a voice reference."""

import wave
from io import BytesIO

import numpy as np

from app.production import folder
from app.records import digest
from tests.test_voice_edits import EditFixture


def read_pcm(data):
    with wave.open(BytesIO(data), "rb") as f:
        assert f.getframerate() == 48000 and f.getsampwidth() == 2
        return np.frombuffer(f.readframes(f.getnframes()), "<i2").reshape(-1, f.getnchannels())


class MixTests(EditFixture):
    def setUp(self):
        super().setUp()
        self.write(7, 44100)
        self.music = self.db.add(self.tone, dict(title="军鼓", project="", type="music"))
        self.write(2, 48000)
        self.fx = self.db.add(self.tone, dict(title="剑", project="港口", type="game"))
        self.plan = dict(
            self.req,
            name="合击",
            voice_at_ms=320,
            tail_ms=280,
            voice_db=0,
            duck_db=8,
            layers=[
                dict(id=self.music["id"], role="music", gain_db=-8, start_ms=33),
                dict(id=self.fx["id"], role="effect", at_ms=870, gain_db=0),
            ],
        )

    def test_same_timeline_and_gain_with_attack_release_and_mono(self):
        from app import voice_mix as vm

        paths = folder(self.db, "港口", "voice-mixes")
        values = {m: read_pcm(vm.preview(self.db, self.plan, m)).astype(float) for m in vm.MODES}
        self.assertFalse(paths.exists())
        self.assertEqual(set(values), {"dry", "mix", "direct", "bed", "mono"})
        self.assertEqual(values["dry"].shape, (len(self.orig) * 2 + 600 * 48, 2))
        self.assertTrue((values["dry"][: 320 * 48] == 0).all())
        self.assertEqual(values["mono"].shape[1], 1)
        np.testing.assert_allclose(values["mono"][:, 0], values["mix"].mean(axis=1), atol=1)
        np.testing.assert_allclose(values["direct"], values["dry"] + values["bed"], atol=1)
        np.testing.assert_array_equal(values["mix"][: 180 * 48], values["bed"][: 180 * 48])
        np.testing.assert_array_equal(values["mix"][-60 * 48 :], values["bed"][-60 * 48 :])
        active = slice(505 * 48, 670 * 48)
        np.testing.assert_allclose(
            (values["mix"] - values["dry"])[active], (values["bed"] * 10 ** (-8 / 20))[active], atol=2
        )
        off = vm.preview(self.db, dict(self.plan, duck_db=0), "mix")
        self.assertEqual(off, vm.preview(self.db, self.plan, "direct"))

    def test_extra_headroom_snapshot_recall_and_audit(self):
        from app import voice_mix as vm

        before = len(self.db.items)
        plan = dict(self.plan, voice_db=12, layers=[dict(self.plan["layers"][0], gain_db=12)] * 3)
        rec = vm.save(self.db, plan)
        self.assertGreater(rec["stats"]["attenuation_db"], 0)
        self.assertGreater(rec["stats"]["mix_margin_db"], rec["stats"]["direct_margin_db"])
        self.assertEqual(rec["stats"]["duration_ms"], round(len(self.orig) / 24) + 600)
        self.assertEqual(vm.history(self.db, "港口", self.base["id"]), [rec])
        self.assertEqual(rec["recipe"]["layers"][0]["start_ms"], 33)
        for mode in vm.MODES:
            path = vm.media(self.db, "港口", rec["version"], mode)
            self.assertEqual(digest(path), rec["files"][mode])
            self.assertEqual(vm.preview(self.db, rec["recipe"], mode), path.read_bytes())
            self.assertLess(np.abs(read_pcm(path.read_bytes()).astype(int)).max(), 29600)
        self.assertEqual(len(self.db.items), before)
        self.assertEqual(vm.verify(self.db), ([], 1))
        with self.assertRaises(ValueError):
            vm.media(self.db, "", rec["version"], "mix")
        path.write_bytes(b"incomplete")
        with self.assertRaises(ValueError):
            vm.media(self.db, "港口", rec["version"], mode)
        self.assertTrue(vm.verify(self.db)[0])
        self.assertEqual(digest(self.db.source(self.req["id"])), self.base["sha256"])

    def test_template_history_and_picker_do_not_cross_projects(self):
        from app import voice_mix as vm

        rec = vm.save(self.db, self.plan)
        self.assertEqual(vm.history(self.db, "港口"), [rec])
        self.assertEqual(vm.history(self.db, ""), [])
        self.assertEqual(vm.history(self.db, "港口", self.make(47)["id"]), [])
        for project, track in [("", self.music), ("港口", self.fx)]:
            rows = self.db.search(project=project, usage="background")["items"]
            self.assertEqual([r["id"] for r in rows], [track["id"]])

    def test_project_bounds_and_sources(self):
        from app import voice_mix as vm

        other = self.db.add(self.tone, dict(title="城门", project="关隘"))
        fx = self.plan["layers"][1]
        for changes in (
            dict(id=self.fx["id"]),
            dict(project="关隘"),
            dict(layers=[]),
            dict(layers=[fx] * 7),
            dict(duck_db=-1),
            dict(voice_at_ms=1.5),
            dict(tail_ms=99999999),
            dict(voice_db=float("nan")),
            *[
                dict(layers=[dict(fx, **changes)])
                for changes in (
                    dict(id=other["id"]),
                    dict(id=self.req["id"]),
                    dict(role="voice"),
                    dict(at_ms=6000),
                    dict(start_ms=2000),
                    dict(gain_db=True),
                    dict(path="out.wav"),
                )
            ],
        ):
            with self.subTest(changes=changes), self.assertRaises(ValueError):
                vm.save(self.db, dict(self.plan, **changes))
        self.assertEqual(vm.history(self.db, "港口", self.base["id"]), [])
        with self.assertRaises(ValueError):
            vm.preview(self.db, self.plan, "../file")
        rec = vm.save(self.db, self.plan)
        self.db.source(fx["id"]).write_bytes(b"changed")
        with self.assertRaises(ValueError):
            vm.preview(self.db, self.plan, "mix")
        self.assertTrue(vm.verify(self.db)[0])
        self.assertTrue(vm.media(self.db, "港口", rec["version"], "mix").is_file())
