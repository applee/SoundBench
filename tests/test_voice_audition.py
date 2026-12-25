"""Bounded retakes stay part of the same immutable line, including across a retry."""

import json
from copy import deepcopy

from app import speech, voice_batches
from tests.test_voice_direction import DirectorFixture


class CandidateTests(DirectorFixture):
    def setUp(self):
        super().setUp()
        self.single = {k: v for k, v in self.data.items() if k != "beats"}
        self.single.update(performance=self.guide_id, audition=True)
        self.req = dict(
            project="港口",
            name="港湾",
            script=json.dumps(
                dict(
                    line_id="guard",
                    profile=self.first["id"],
                    prompt="守住重镇！",
                    performance=self.guide_id,
                    audition=True,
                    seed=4294967295,
                )
            ),
        )

    def test_plan_reserves_the_maximum_and_rejects_unbounded_work(self):
        plan = voice_batches.plan(self.db, self.req)
        self.assertTrue(plan["ready"], plan["errors"])
        self.assertEqual((plan["takes"], plan["max_takes"]), (2, 4))
        self.assertEqual(plan["guides"], [self.guide_id])
        self.assertTrue(plan["rows"][0]["audition"])
        over = dict(
            self.req,
            script="\n".join(self.req["script"].replace("guard", f"row_{i}") for i in range(33)),
        )
        self.assertFalse(voice_batches.plan(self.db, over)["ready"])
        csv = f"编号,角色,台词,表演样声,声线保护,智能候选\nA,船长,快走！,{self.guide_id},声线优先,是"
        row = voice_batches.plan(self.db, dict(self.req, script=csv))["rows"][0]
        self.assertTrue(row["audition"])
        self.assertEqual(row["protection"], "identity")
        self.assertFalse(self.db.jobs)

    def test_only_genuine_risk_adds_takes_and_retry_limits_carry_across_the_chain(self):
        from app import audition

        plan = voice_batches.plan(self.db, self.req)
        batch = voice_batches.start(self.runner, dict(self.req, token=plan["token"]))
        job = self.db.jobs[batch["rows"][0]["job"]]
        self.assertEqual(job["count"], 2)
        self.assertEqual(audition.recipe(job, 0), job["speech"])
        self.assertEqual(audition.recipe(job, 1)["protection"], "identity")
        audition.expand(job, {"status": "short"})
        self.assertEqual(job["count"], 2)
        job.update(status="error", done=1, ids=["a" * 20])
        retry = self.runner.prepare_retry(job["id"])
        self.runner.enqueue_script([retry])
        self.assertEqual((retry["seed"], retry["count"]), (0, 1))
        self.assertEqual(audition.recipe(retry, 0)["protection"], "identity")
        audition.expand(retry, {"status": "closest", "segments": [{"status": "other"}]})
        self.assertEqual(retry["count"], 3)
        self.assertEqual(audition.recipe(retry, 1)["protection"], "balanced")
        self.assertEqual(audition.recipe(retry, 2)["protection"], "identity")
        audition.expand(retry, {"status": "other"})
        self.assertEqual(retry["count"], 3)
        updated = voice_batches.snapshot(self.db, "港口", batch["id"])
        self.assertEqual(updated["takes"], 4)
        self.assertEqual(updated["done"], 1)
        self.assertEqual(updated["rows"][0]["ids"], ["a" * 20])
        self.assertTrue(updated["rows"][0]["audition"])

    def test_preserves_original_only_beats_and_never_changes_frozen_settings(self):
        from app import audition

        task = self.runner.prepare(dict(self.data, audition=True))
        baseline = deepcopy(task)
        variant = audition.recipe(task, 1)
        self.assertEqual(variant["beats"][0], self.runner.prepare(self.data)["speech"]["beats"][0])
        self.assertEqual(variant["beats"][1]["protection"], "natural")
        self.assertEqual(variant["beats"][1]["stress"], "迎敌")
        self.assertEqual(task, baseline)
        self.assertEqual(task["count"], 2)
        self.assertNotIn(self.guide["prompt"], json.dumps(task, ensure_ascii=False))
        task["audition"]["offset"] = 3
        with self.assertRaises(ValueError):
            speech.check_job(task, self.first["project_id"], {self.first["id"]: self.first})

    def test_standalone_retry_cannot_duplicate_an_automatic_line(self):
        task = self.runner.submit(self.single)
        job = self.db.jobs[task["id"]]
        job.update(status="cancelled", done=1, ids=["c" * 20])
        retry = self.runner.retry(job["id"])
        self.assertEqual(retry["audition"]["offset"], 1)
        self.db.jobs[retry["id"]].update(status="done", done=1, ids=["d" * 20])
        for key in [job["id"], retry["id"]]:
            view = self.runner.lookup(key, include_takes=True)
            self.assertEqual(view["audition_ids"], ["c" * 20, "d" * 20])
            self.assertEqual(len(view["ids"]), 1)
            self.assertNotIn("audition_ids", self.db.jobs[key])
        with self.assertRaises(ValueError):
            self.runner.retry(job["id"])

    def test_cannot_substitute_a_different_screening_or_recipe_at_export(self):
        from app import audition

        job = self.runner.prepare(self.single)
        meta = deepcopy(audition.recipe(job, 1))
        meta["screening"] = dict(
            method=job["audition"]["method"],
            index=1,
            cast=list(job["audition"]["cast"]),
            status="quiet",
            needs_retry=True,
        )
        audition.check_take(job, meta, 1)
        for k, change in (
            ("method", "different"),
            ("index", 0),
            ("cast", []),
            ("status", "invalid"),
            ("needs_retry", False),
        ):
            bad = deepcopy(meta)
            bad["screening"][k] = change
            with self.subTest(change=k), self.assertRaises(ValueError):
                audition.check_take(job, bad, 1)
        with self.assertRaises(ValueError):
            audition.check_take(job, dict(meta, protection="balanced"), 1)

    def test_manual_number_and_unbound_voice_do_not_unexpectedly_run_automatic_generation(self):
        for data in [
            dict(self.single, count=3),
            dict(self.single, task="narration"),
            dict(self.single, audition=1),
            {k: v for k, v in self.single.items() if k != "performance"},
        ]:
            with self.subTest(data=data), self.assertRaises(ValueError):
                self.runner.prepare(data)
        task = self.runner.prepare(dict(self.single, audition=False, count=3))
        self.assertEqual(task["count"], 3)
        self.assertNotIn("audition", task)
