import json
import tempfile
import threading
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from unittest.mock import patch

from app.agents import Agents
from app.jobs import Runner
from app.store import Studio
from tests import test_models


class JobTests(unittest.TestCase):
    setup_model = test_models.ModelTests.setup_model

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.db = Studio(self.root)
        self.data = self.root / "models"
        self.data.mkdir()
        self.enterContext(patch("app.models.MODELS", self.data))
        self.enterContext(patch("app.models.runtime_issue", lambda: ""))
        for slug in ("medium", "small-music", "small-sfx"):
            self.setup_model(slug)
        with patch("app.jobs.threading.Thread.start"):
            self.runner = Runner(self.db)
        self.db.enroll("Demo")
        self.db.enroll("Elsewhere")
        self.api = Agents(self.runner)
        self.a = self.api.keys.issue("a", ["Demo", "Elsewhere"], scope="generate", max_pending=3)
        self.b = self.api.keys.issue("b", ["Demo"], scope="generate")
        self.req = dict(prompt="metal sword impact", seed=42, request_id="hit-01")

    def call(self, tool, grant=None, project="Demo", **kw):
        return self.api.call(
            (grant or self.a)["token"], "soundbench_" + tool, dict(project=project, **kw)
        )

    def test_duplicate_requests_share_a_job_even_after_reopening(self):
        start = threading.Barrier(6)

        def submit(_):
            start.wait(5)
            return self.call("generate_sfx", **self.req)

        with ThreadPoolExecutor(max_workers=6) as pool:
            jobs = list(pool.map(submit, range(6)))
        self.assertEqual(len(self.db.jobs), 1)
        self.assertEqual(len({r["id"] for r in jobs}), 1)
        self.assertEqual(sum(not r["replayed"] for r in jobs), 1)
        item = jobs[0]
        self.assertEqual(item["status"], "queued")
        for more in [dict(prompt="different"), dict(project="Elsewhere")]:
            with self.assertRaisesRegex(ValueError, "request_id"):
                self.call("generate_sfx", **{**self.req, **more})
        self.assertNotEqual(item["id"], self.call("generate_sfx", self.b, **self.req)["id"])
        self.assertNotIn(self.a["token"], json.dumps(self.db.jobs))
        with patch("app.jobs.threading.Thread.start"):
            self.api = Agents(Runner(Studio(self.root)))
        again = self.call("generate_sfx", **self.req)
        self.assertTrue(again["replayed"])
        self.assertEqual(again["id"], item["id"])
        self.assertEqual(again["status"], "error")
        self.assertNotIn(str(self.root), json.dumps(again))
        self.assertEqual(self.api.runner.q.qsize(), 0)

    def test_project_and_client_ownership_cancel_and_retry(self):
        job = self.call("generate_sfx", **self.req)
        self.assertFalse(self.call("list_jobs", self.b)["jobs"])
        for op in ("get_job", "cancel_job", "retry_job"):
            for other in [dict(grant=self.b), dict(project="Elsewhere")]:
                with self.assertRaises(ValueError):
                    self.call(
                        op,
                        id=job["id"],
                        **other,
                        **({"request_id": "more"} if op == "retry_job" else {}),
                    )
        self.assertEqual(self.call("cancel_job", id=job["id"])["status"], "cancelled")
        retry = self.call("retry_job", id=job["id"], request_id="r1")
        self.assertNotEqual(retry["id"], job["id"])
        self.assertEqual(retry["retry_of"], job["id"])
        self.assertEqual(self.call("retry_job", id=job["id"], request_id="r1")["id"], retry["id"])
        with self.assertRaises(ValueError):
            self.call("retry_job", id=job["id"], request_id="r2")
        self.assertEqual(self.call("get_job", id=retry["id"])["done"], 0)

    def test_atomic_batch_invalid_parameters_and_per_client_capacity(self):
        rows = [dict(prompt="drum", kind="sfx"), dict(prompt="strings", kind="music", duration=5)]
        for bad in (
            {},
            dict(kind="sfx", project="Elsewhere", prompt="test"),
            dict(kind="sfx", prompt="bad", duration=-1),
        ):
            with self.assertRaises(ValueError):
                self.call("batch_generate", rows=rows + [bad], request_id="batch")
        self.assertFalse(self.db.jobs)
        batch = self.call("batch_generate", rows=rows, request_id="batch")
        self.assertEqual([r["task"] for r in batch["jobs"]], ["sfx", "music"])
        self.assertTrue(self.call("batch_generate", rows=rows, request_id="batch")["replayed"])
        with self.assertRaises(ValueError):
            self.call("batch_generate", rows=rows, request_id="batch2")
        self.assertEqual(len(self.db.jobs), 2)
        self.call("generate_sfx", **self.req)
        with self.assertRaises(ValueError):
            self.call("generate_music", request_id="full", prompt="orchestral")
        self.call("generate_music", self.b, request_id="other", prompt="orchestral")
        self.assertEqual(len(self.db.jobs), 4)

    def test_queue_rotation_preserves_order_for_each_client(self):
        for k in ("a1", "a2", "a3"):
            self.call("generate_sfx", request_id=k, prompt=k)
        self.runner.submit(dict(project="Demo", prompt="local"))
        self.call("generate_sfx", self.b, request_id="b1", prompt="b1")
        prompts = [self.runner.q.get_nowait()["prompt"] for _ in range(5)]
        self.assertEqual(prompts, ["a1", "local", "b1", "a2", "a3"])

    def test_model_affinity_never_bypasses_two_turns_or_reorders_a_client(self):
        def put(client, model, i):
            self.runner.q.put(dict(agent=dict(client=client), model=model, id=i))

        put("a", "speech", 1)
        put("b", "music", 2)
        put("c", "speech", 3)
        put("c", "speech", 4)
        put("a", "speech", 5)
        ordered = [self.runner.q.get_nowait()["id"] for _ in range(5)]
        self.assertEqual(ordered[:3], [1, 3, 2])
        self.assertLess(ordered.index(3), ordered.index(4))
        self.assertLess(ordered.index(1), ordered.index(5))

    def test_two_workspaces_share_an_interruptible_inference_slot(self):
        with patch("app.jobs.threading.Thread.start"):
            one = Runner(self.db, device_root=self.root)
            other = Runner(self.db, device_root=self.root)
        cancelled = {"status": "cancelled"}
        with one.device():
            with self.assertRaisesRegex(ValueError, "工作区"):
                with other.device():
                    self.fail("concurrent device ownership")
            with other.device(cancelled) as acquired:
                self.assertFalse(acquired)
        with other.device() as acquired:
            self.assertTrue(acquired)
