"""A bad rehearsal or a local outburst should be visible before choosing a take."""

import json
from unittest.mock import patch

from app import voice_scores
from app.transfer import verify
from tests.test_voice_direction import DirectorFixture


class RehearsalTests(DirectorFixture):
    def test_guides_compare_to_own_version_in_one_project_and_cache_without_changing_audio(self):
        self.write(6)
        second = self.actor(self.design_ref(label="高音"), name="副手")
        scope = dict(project="港口", guides=[self.guide_id])
        self.assertIsNone(self.manager.assess(dict(scope, saved=True))["report"])

        def evaluate(plan, files, info):
            return voice_scores.score(
                plan, files, lambda samples: [1, 0] if len(samples) == 4 * 24000 else [0, 1]
            )

        with patch("app.voice_assessment.evaluate", side_effect=evaluate):
            report = self.manager.assess(scope)["report"]
        verdict = report["rows"][0]
        self.assertEqual(verdict["id"], self.guide_id)
        self.assertEqual(verdict["status"], "other")
        self.assertEqual(verdict["nearest"], second["id"])
        self.assertEqual(verdict["profile"], self.first["id"])
        self.assertNotIn(self.guide["prompt"], json.dumps(report, ensure_ascii=False))
        self.assertNotIn(str(self.root), json.dumps(report))
        self.assertTrue(self.manager.assess(scope)["cached"])
        self.assertFalse(self.db.items or self.db.jobs)
        self.assertTrue(verify(self.db)["ok"], verify(self.db))

    def test_cannot_compare_unknown_or_mixed_scopes(self):
        for extra in [
            dict(guides=[]),
            dict(guides=[self.first["reference"]["id"]]),
            dict(guides=[self.guide_id], item=self.guide_id),
            dict(guides=[self.guide_id] * 2),
            dict(guides=[self.guide_id], project="另一组"),
        ]:
            with self.subTest(extra=extra), self.assertRaises(ValueError):
                self.manager.assess(dict({"project": "港口", "saved": True}, **extra))

    def test_a_strong_first_phrase_cannot_mask_a_second_voice_in_the_report(self):
        from app.records import digest

        # Distinct thought-out durations let the local test encoder distinguish the speakers.
        self.write(6)
        other = self.root / "peer.wav"
        other.write_bytes(self.tone.read_bytes())
        self.write(4)
        take = self.root / "take.wav"
        self.write(3)
        take.write_bytes(self.tone.read_bytes())
        self.write(4)
        refs = {
            "a": dict(name="正", sha256=digest(self.tone)),
            "b": dict(name="副", sha256=digest(other)),
        }
        spans = [dict(start_frame=0, end_frame=43200), dict(start_frame=48000, end_frame=72000)]
        item = dict(id="line", sha256=digest(take), profile="a", segments=spans)
        plan = dict(items=[item], cast=["a", "b"], references=refs)
        files = dict(refs={"a": self.tone, "b": other}, items={"line": take})

        def embed(x):
            return [0, 1] if len(x) in (6 * 24000, 24000) else [1, 0]

        row = voice_scores.score(plan, files, embed)[0]
        self.assertEqual(row["status"], "closest")
        self.assertEqual([s["status"] for s in row.get("segments", [])], ["closest", "other"])
        self.assertEqual(row["segments"][1]["start_frame"], 48000)
        self.assertEqual(row["segments"][1]["nearest"], "b")
        self.assertTrue(voice_scores.needs_retry(row))
        spans[1]["end_frame"] += 1
        with self.assertRaises(ValueError):
            voice_scores.score(plan, files, embed)

    def test_too_short_low_information_or_shared_anchors_are_not_fixed_by_repeated_sampling(self):
        for status in ["short", "alone", "shared", "preset", "closest"]:
            self.assertFalse(voice_scores.needs_retry({"status": status}))
        self.assertTrue(voice_scores.needs_retry({"status": "closest", "early_burst": True}))
        self.assertTrue(voice_scores.needs_retry({"status": "close"}))

    def test_single_rehearsal_can_reuse_a_group_check_until_the_project_cast_changes(self):
        from app.model_catalog import CLONE, builtin

        self.write(6)
        probe = dict(revision=builtin(CLONE).revision, sample="/api/model-manager/sample/" + "b" * 20)
        with (
            patch.object(self.manager, "probe", return_value=probe),
            patch.object(self.manager, "sample", return_value=self.tone),
        ):
            extra = self.manager.rehearse(
                dict(
                    project="港口",
                    profile=self.first["id"],
                    emotion="急切",
                    prompt="快！赶紧把帆升起来！",
                    seed=71,
                )
            )
        scope = dict(project="港口", guides=[self.guide_id])
        with patch(
            "app.voice_assessment.evaluate",
            side_effect=lambda p, f, i: voice_scores.score(p, f, lambda x: [1, 0]),
        ):
            all_guides = self.manager.assess(dict(scope, guides=[extra["id"], self.guide_id]))["report"]
        cached = self.manager.assess(dict(scope, saved=True))
        self.assertTrue(cached["cached"])
        self.assertEqual(
            cached["report"]["rows"], [r for r in all_guides["rows"] if r["id"] == self.guide_id]
        )
        self.assertEqual(cached["report"]["plan"]["scope"], {"guides": [self.guide_id]})
        self.assertEqual(verify(self.db)["voice_assessments"], 1)
        self.actor(self.design_ref(label="另一个"), name="另一个")
        self.assertIsNone(self.manager.assess(dict(scope, saved=True))["report"])
