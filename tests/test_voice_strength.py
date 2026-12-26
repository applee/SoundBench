"""Actor-specific pairs, reproducible replacements, and blind review evidence."""

import json
from copy import deepcopy

import numpy as np

from app import acting, audition, speech, voice_batches, voice_protection
from tests.test_voice_direction import DirectorFixture


class StrengthTests(DirectorFixture):
    def pair(self):
        data = deepcopy(self.data)
        data.update(audition=True, seed=2**32 - 1)
        data["beats"][1]["contrast"] = "steady"
        return data

    def test_reproducible_pair_including_odd_retry_and_wrap(self):
        j = self.runner.submit(self.pair())
        original = self.db.jobs[j["id"]]
        frozen = deepcopy(original["speech"])
        audition.expand(original, {"status": "other"})
        self.assertEqual([audition.take_seed(original, i) for i in range(4)], [2**32 - 1] * 2 + [0, 0])
        for i in range(4):
            beats = audition.recipe(original, i)["beats"]
            self.assertEqual(beats[0], frozen["beats"][0])
            self.assertEqual(beats[1]["protection"], ["identity", "steady"][i % 2])
        self.assertEqual(original["speech"], frozen)
        original.update(done=1, ids=["a" * 20], status="error")
        retry = self.runner.prepare_retry(j["id"])
        self.assertEqual(retry["seed"], j["seed"])
        self.assertEqual([audition.take_seed(retry, i) for i in range(3)], [j["seed"], 0, 0])
        self.assertEqual(audition.recipe(retry, 0), audition.recipe(original, 1))
        speech.check_job(retry, self.first["project_id"], {self.first["id"]: self.first})

    def test_protection_values_and_profile_preset(self):
        class Guide:
            def extract_speaker_embedding(self, x):
                return np.array([0.0, 1.0])

        for mode, ratio in [
            ("identity", 0),
            ("steady", 0.125),
            ("balanced", 0.25),
            ("forward", 0.375),
            ("open", 0.5),
        ]:
            v = voice_protection.SpeakerView(
                Guide(), np.array([1.0, 0.0]), mode
            ).extract_speaker_embedding(None)
            self.assertAlmostEqual(v[1] / v.sum(), ratio)
            self.assertAlmostEqual(float(np.linalg.norm(v)), 1.0)
        data = self.pair()
        preset = acting.save(
            self.db,
            dict(name="近距离发令", **{k: data[k] for k in ("project", "profile", "prompt", "beats")}),
        )
        self.assertEqual(preset["steps"][1]["contrast"], "steady")
        self.assertNotIn("text", preset["steps"][1])
        self.assertIn(preset, speech.bank(self.db, "港口")["directions"])

    def test_whole_line_and_batch(self):
        data = self.pair()
        del data["beats"]
        data.update(performance=self.guide_id, protection="natural", contrast="forward")
        job = self.runner.prepare(data)
        self.assertEqual(audition.recipe(job, 1)["protection"], "forward")
        self.assertEqual(audition.recipe(job, 1)["contrast"], "natural")
        spec = dict(job["speech"], task="voice", prompt=data["prompt"])
        self.assertEqual(speech.prepare(self.first, spec)["speech"], job["speech"])
        req = dict(project=data.pop("project"), script=json.dumps(dict(data, line_id="call")))
        plan = voice_batches.plan(self.db, req)
        self.assertTrue(plan["ready"], plan["errors"])
        self.assertEqual(plan["rows"][0]["contrast"], "forward")
        group = voice_batches.start(self.runner, dict(req, token=plan["token"]))
        j = self.db.jobs[group["rows"][0]["job"]]
        j.update(status="cancelled", ids=["b" * 20], done=1)
        retry = self.runner.prepare_retry(j["id"])
        self.runner.enqueue_script([retry])
        self.assertEqual(voice_batches.snapshot(self.db, "港口", group["id"])["done"], 1)

    def test_rejects_invalid_pairs_and_keeps_original_only_beats(self):
        for value in ("identity", "whatever", 5, False, None):
            data = self.pair()
            data["beats"][1]["contrast"] = value
            with self.assertRaises(ValueError):
                speech.plan(self.db, data)
        with self.assertRaises(ValueError):
            self.runner.prepare(dict(self.pair(), audition=False))
        data = self.pair()
        data["beats"][0]["contrast"] = "steady"
        with self.assertRaises(ValueError):
            self.runner.prepare(data)
        data = self.pair()
        data["beats"][0].update(performance=self.guide_id, protection="balanced")
        j = self.runner.prepare(data)
        self.assertEqual(audition.recipe(j, 1)["beats"][0]["protection"], "balanced")
