"""An evaluation is relative to fixed samples in one project, never an identity probability."""

import json
from unittest import TestCase
from unittest.mock import patch

import numpy as np

from app import voice_batches
from app.model_catalog import CLONE
from app.store import Studio
from app.transfer import make_backup, restore, verify
from tests import test_voice_batches as fixtures
from tests.test_voice_refs import VoiceFixture


class RelativeMeasurements(TestCase):
    def measure(self, target, peers, active=2):
        from app.voice_scores import compare

        return compare(target, {"a": [1, 0], **peers}, "a", active)

    def test_distance_is_compared_to_other_roles_and_short_takes_never_claim_a_match(self):
        exact = self.measure([3, 0], {"b": [0, 4]})
        self.assertEqual(exact["status"], "closest")
        self.assertAlmostEqual(exact["score"], 1)
        self.assertAlmostEqual(exact["gap"], 1)
        other = self.measure([0, 1], {"c": [0, -1], "b": [0, 2]})
        self.assertEqual(other["nearest"], "b")
        self.assertEqual(other["status"], "other")
        self.assertLess(other["gap"], 0)
        self.assertEqual(self.measure([1, 1], {"b": [0, 1]})["status"], "close")
        self.assertEqual(self.measure([1, 0], {"b": [1, 0]})["status"], "shared")
        self.assertEqual(self.measure([1, 0], {})["status"], "alone")
        self.assertEqual(self.measure([1, 0], {"b": [0, 1]}, 0.3)["status"], "short")
        self.assertEqual(self.measure([-1, -1], {"b": [0, 1]})["status"], "close")
        self.assertEqual(self.measure([0, -1], {"b": [0, 1]})["status"], "drift")

    def test_isolated_initial_sound_is_flagged_separately_from_voice_identity(self):
        from app.voice_scores import early_burst

        main = np.sin(np.arange(24000) / 26) * 0.32
        normal = np.r_[np.zeros(6000), main]
        self.assertFalse(early_burst(normal))
        self.assertFalse(early_burst(main))
        self.assertFalse(early_burst(np.zeros(350)))
        noisy = normal.copy()
        noisy[:620] = main[:620] * 0.08
        self.assertTrue(early_burst(noisy))
        self.assertFalse(early_burst(noisy * 0.001))

    def test_rejects_invalid_vectors_without_fabricated_scores(self):
        from app.voice_scores import compare

        for v in ([0, 0], [float("nan"), 1], [float("inf"), 1], [1, 2, 3]):
            with self.subTest(v=v), self.assertRaises(ValueError):
                compare(v, {"a": [1, 0]}, "a", 3)

    def test_long_samples_span_beginning_middle_and_end_without_materializing_by_duration(self):
        from app.voice_scores import windows

        x = np.arange(60 * 24000)
        parts = windows(x)
        self.assertEqual(len(parts), 3)
        self.assertEqual(parts[0][0], 0)
        self.assertIn(30 * 24000, parts[1])
        self.assertEqual(parts[-1][-1], len(x) - 1)
        self.assertLessEqual(sum(len(p) for p in parts), 20 * 24000)


class AssessmentTests(VoiceFixture):
    def setUp(self):
        super().setUp()
        self.package(CLONE)
        self.ref = self.design_ref()
        self.actor1 = self.actor(self.ref)
        self.write(5)
        other = self.design_ref(label="守夜人")
        self.actor2 = self.actor(other, name="守夜人")
        self.req = dict(project="港口", script="编号,角色,台词\nb,船长,出发！\nc,守夜人,收到。")
        self.batch = fixtures.BatchTests.start(self)
        for r in self.batch["rows"]:
            fixtures.BatchTests.finish(self, r)
        self.batch = voice_batches.snapshot(self.db, "港口", self.batch["id"])
        self.uid = self.batch["rows"][0]["ids"][0]
        self.scope = dict(project="港口", batch=self.batch["id"])

    def test_requires_own_project_matching_inputs_and_idle_worker(self):
        self.assertTrue(hasattr(self.manager, "assess"))
        for data in [
            dict(project="其他", item=self.uid),
            dict(self.scope, item=self.uid),
            dict(self.scope, extra="x"),
            dict(project="港口", item="../test"),
            {},
        ]:
            with self.subTest(data=data), self.assertRaises(ValueError):
                self.manager.assess(data)
        self.runner.probing = True
        with self.assertRaises(ValueError):
            self.manager.assess(self.scope)
        self.runner.probing = False
        self.db.source(self.uid).write_bytes(b"changed")
        with self.assertRaises(ValueError):
            self.manager.assess(self.scope)
        self.assertFalse(self.runner.probing)

    def test_backed_up_report_anchors_old_version_skips_self_and_never_exports_vectors(self):
        self.assertTrue(hasattr(self.manager, "assess"))
        v2 = self.actor(self.design_ref(seed=88), previous=self.actor1["id"])
        self.assertIsNone(self.manager.assess(dict(self.scope, saved=True))["report"])

        def fake_engine(plan, files, info):
            from app.voice_scores import score

            def embed(arr):
                return [0, 1] if len(arr) == 5 * 24000 else [1, 0]

            return score(plan, files, embed)

        with patch("app.voice_assessment.evaluate", side_effect=fake_engine):
            result = self.manager.assess(self.scope)
            report = result["report"]
            self.assertFalse(result["cached"])
            rows = report["rows"]
            self.assertEqual(len(rows), 2)
            self.assertEqual(rows[0]["id"], self.uid)
            self.assertEqual(rows[0]["profile"], self.actor1["id"])
            self.assertEqual(rows[0]["nearest"], self.actor2["id"])
            self.assertEqual(rows[0]["status"], "short")
            self.assertNotIn(v2["id"], [r["nearest"] for r in rows])
            self.assertNotIn(str(self.root), json.dumps(report))
            self.assertNotIn("embedding", json.dumps(report))
            self.assertNotIn(self.ref["prompt"], json.dumps(report, ensure_ascii=False))
            self.assertNotIn("出发", json.dumps(report, ensure_ascii=False))
            one = self.manager.assess(dict(project="港口", item=self.uid))["report"]
            self.assertEqual(one["rows"], [rows[0]])
        self.assertTrue(self.manager.assess(self.scope)["cached"])
        self.assertEqual(verify(self.db)["voice_assessments"], 2)
        make_backup(self.db.root, self.root / "copy")
        restore(self.root / "copy", self.root / "new")
        new = Studio(self.root / "new")
        self.assertTrue(verify(new)["ok"], verify(new))
        self.assertEqual(verify(new)["voice_assessments"], 2)
        path = next((new.root / "projects").glob("*/voice-assessments/*/record.json"))
        path.write_text("{}")
        self.assertFalse(verify(new)["ok"])

    def test_archived_report_available_after_restore_without_model_files(self):
        from app.voice_scores import score

        with patch(
            "app.voice_assessment.evaluate",
            side_effect=lambda p, f, i: score(p, f, lambda _: np.array([1, 0])),
        ):
            expected = self.manager.assess(self.scope)["report"]
        with patch("app.models.MODELS", self.root / "uninstalled"):
            result = self.manager.assess(dict(self.scope, saved=True))
            self.assertEqual(result["report"], expected)
            self.assertTrue(result["cached"])
            with self.assertRaises(ValueError):
                self.manager.assess(dict(project="港口", item=self.uid))

    def test_audio_mutation_invalidates_a_cached_report_and_does_not_rewrite_it(self):
        self.assertTrue(hasattr(self.manager, "assess"))
        from app.voice_scores import score

        with patch(
            "app.voice_assessment.evaluate",
            side_effect=lambda p, f, i: score(p, f, lambda _: np.array([1, 0])),
        ):
            self.manager.assess(self.scope)
        path = next((self.db.root / "projects").glob("*/voice-assessments/*/record.json"))
        saved = path.read_bytes()
        self.db.source(self.uid).write_bytes(b"invalid")
        with self.assertRaises(ValueError):
            self.manager.assess(self.scope)
        self.assertEqual(saved, path.read_bytes())

    def test_runner_is_released_after_failed_computation_no_partial_receipt(self):
        self.assertTrue(hasattr(self.manager, "assess"))
        with patch("app.voice_assessment.evaluate", side_effect=ValueError("unavailable")):
            with self.assertRaises(ValueError):
                self.manager.assess(self.scope)
        self.assertFalse(self.runner.probing)
        self.assertEqual(verify(self.db)["voice_assessments"], 0)
