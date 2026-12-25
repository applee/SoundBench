"""Registry, offline availability, snapshot isolation and real job bookkeeping without MLX."""

import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from app import models
from app.jobs import Runner
from app.records import digest, write_json
from app.store import Studio
from app.transfer import require_clean


class ModelTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.db = Studio(self.root)
        self.data = self.root / "models"
        self.data.mkdir()
        for target, value in (
            ("app.models.MODELS", self.data),
            ("app.models.runtime_issue", lambda: ""),
            ("app.jobs.threading.Thread.start", lambda _: None),
        ):
            p = patch(target, value)
            p.start()
            self.addCleanup(p.stop)
        self.runner = Runner(self.db)
        self.req = dict(
            prompt="Dawn over a plain",
            task="music",
            duration=96,
            project="Demo",
            bpm=96,
            meter="4/4",
            structure="loop",
            seed=0,
            count=3,
        )
        for slug in ("medium", "small-sfx", "small-music"):
            self.setup_model(slug)

    def setup_model(self, slug):
        model = models.resolve(slug)
        folder = self.data / model.directory
        for rel in models.FILES:
            p = folder / rel
            p.parent.mkdir(exist_ok=True, parents=True)
            p.write_bytes(slug.encode())
        write_json(
            folder / "config.json",
            dict(
                model_type="stable_audio_3",
                sample_rate=44100,
                sample_size=44100 * model.max_seconds,
                audio_channels=2,
            ),
        )
        write_json(
            self.data / (folder.name + ".manifest.json"),
            dict(
                id=model.id,
                sha="b" * 40,
                siblings=[
                    dict(
                        rfilename="model.safetensors",
                        size=len(slug),
                        lfs=dict(sha256=digest(folder / "model.safetensors")),
                    )
                ],
            ),
        )
        return folder

    def test_switch_does_not_retarget_old_queue_or_retry(self):
        from app.model_store import Store
        from tests.test_packages import fake_package, materialize

        a = self.runner.submit(self.req)
        self.assertEqual(a["model_slot"], "original")
        pkg, contents = fake_package(rev="e")
        store = Store(self.data)
        uid = "3" * 20
        with store.writer():
            materialize(store.stage(self.data, uid) / pkg.folder, contents)
            store.publish(pkg, uid, self.data)
            store.activate(pkg.slug, uid)
        self.assertEqual(models.pin(a)["slot"], "original")
        self.assertEqual(self.runner.submit(self.req)["model_slot"], uid)
        self.runner.cancel(a["id"])
        retried = self.runner.retry(a["id"])
        self.assertEqual(retried["model_slot"], "original")
        self.assertEqual(models.pin(retried)["revision"], a["revision"])

    def test_registry_availability_content_and_capabilities(self):
        report = models.inventory(self.db, "", verify=True)
        self.assertEqual(len(report["models"]), 3)
        self.assertEqual(report["defaults"]["sfx"], models.resolve("medium").id)
        self.assertEqual(report["defaults"]["music"], models.resolve("small-music").id)
        self.assertTrue(all(r["available"] and r["verified"] for r in report["models"]))
        for slug in ("../../untrusted", "auto", "https://example.org/foo", [], None):
            with self.assertRaises(ValueError):
                models.resolve(slug)
        d = self.data / models.resolve("small-music").directory
        (d / "model.safetensors").write_bytes(b"x" * 11)
        self.assertFalse(models.inspect("small-music", verify=True)["available"])
        (d / "model.safetensors").unlink()
        self.assertIn("model.safetensors", models.inspect("small-music")["reason"])
        self.assertEqual(
            models.inventory(self.db, "")["defaults"]["music"], models.resolve("medium").id
        )
        (d / "model.safetensors").symlink_to(self.root / "workspace.json")
        self.assertFalse(models.inspect("small-music")["available"])

    def test_incompatible_request_no_silent_fallback(self):
        for d in (
            dict(model="small-sfx"),
            dict(model="small-music", duration=121),
            dict(task="voice"),
            dict(model="medium", duration=381),
            dict(lyrics="test"),
            dict(bpm=0),
            dict(bpm=True),
            dict(meter="5/3"),
            dict(structure="unknown"),
            dict(task="sfx", duration=2),
            dict(duration=1),
        ):
            with self.subTest(d=d), self.assertRaises(ValueError):
                self.runner.submit({**self.req, **d})
        self.assertEqual(self.db.jobs, {})
        self.assertEqual(self.db.projects, [])
        models.set_default(self.db, dict(project="Demo", task="music", model="small-music"))
        (self.data / "stable-audio-3-small-music" / "config.json").unlink()
        with self.assertRaises(ValueError):
            self.runner.submit(self.req)
        self.assertEqual(self.db.jobs, {})

    def test_pin_project_defaults_and_queued_caption(self):
        a = self.runner.submit(self.req)
        self.assertEqual(a["model"], models.resolve("small-music").id)
        self.assertIn("96 BPM", a["caption"])
        self.assertIn("4/4", a["caption"])
        self.assertEqual(a["prompt"], self.req["prompt"])
        self.assertEqual(a["revision"], "b" * 40)
        models.set_default(self.db, dict(project="Demo", task="music", model="medium"))
        b = self.runner.submit(dict(self.req, duration=300))
        self.assertNotEqual(a["model"], b["model"])
        self.assertEqual(self.runner.lookup(a["id"]), a)
        self.assertEqual(self.runner.submit(dict(self.req, project="Other"))["model"], a["model"])
        self.assertEqual(self.runner.submit(dict(prompt="Snap"))["task"], "sfx")
        self.assertEqual(models.inventory(Studio(self.root), "Demo")["defaults"]["music"], b["model"])
        self.assertEqual(models.pin(a)["revision"], "b" * 40)
        f = self.data / "stable-audio-3-small-music" / "config.json"
        f.write_bytes(f.read_bytes() + b" ")
        with self.assertRaisesRegex(ValueError, "变化"):
            models.pin(a)
        require_clean(Studio(self.root))

    def test_first_load_checks_bytes_and_next_batch_revalidates_metadata(self):
        a = self.runner.submit(self.req)
        with patch("app.models.digest", wraps=digest) as calls:
            first = models.pin(a)
            self.assertEqual(calls.call_count, len(models.FILES))
            cache = dict(snapshot=first["snapshot"], hashes=first["hashes"])
            self.assertEqual(models.pin(a, cache)["hashes"], first["hashes"])
            self.assertEqual(calls.call_count, len(models.FILES))
            f = self.data / "stable-audio-3-small-music" / "model.safetensors"
            f.write_bytes(b"wrong-music")
            with self.assertRaises(ValueError):
                models.pin(a, cache)

    def test_retry_only_missing_variants_keeps_snapshot(self):
        a = self.runner.submit(dict(self.req, seed=2**32 - 1))
        live = self.db.jobs[a["id"]]
        with self.assertRaises(ValueError):
            self.runner.retry(a["id"])
        live.update(done=1, ids=["1" * 20])
        self.runner.cancel(a["id"])
        models.set_default(self.db, dict(project="Demo", task="music", model="medium"))
        b = self.runner.retry(a["id"])
        self.assertEqual((b["count"], b["seed"], b["retry_of"]), (2, 0, a["id"]))
        self.assertEqual(b["caption"], a["caption"])
        self.assertEqual(b["model"], a["model"])
        self.assertEqual(self.runner.lookup(a["id"])["ids"], ["1" * 20])
        live["archived"] = True
        with self.assertRaises(ValueError):
            self.runner.retry(a["id"])
