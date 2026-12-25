import threading
from unittest.mock import patch

from app import model_download
from app.model_transfers import Transfers
from app.production import seal, unseal
from tests.test_model_library import LibraryTest, materialize


class TransferTests(LibraryTest):
    def setUp(self):
        super().setUp()
        self.calls = []
        self.queue = Transfers(self.lib, lambda: self.calls.append("changed"))
        self.addCleanup(self.queue.close)
        self.request = dict(mode="offline", model=self.slug, source=str(self.src), activate=True)
        materialize(self.src, self.files)

    def start(self, req=None):
        req = req or self.request
        return self.queue.start(dict(req, token=self.lib.plan(req)["token"]))["id"]

    def done(self, job, status="done"):
        self.queue.thread.join(4)
        result = self.queue.get(job)
        self.assertEqual(result["status"], status, msg=result)
        return result

    def test_offline_copy_activation_and_verified_rollback(self):
        materialize(self.local, self.files)
        with patch.object(model_download, "latest", return_value=self.new):
            self.lib.check(self.slug)
        materialize(self.src, self.changed)
        req = dict(self.request, revision=self.new.revision)
        job = self.start(req)
        item = self.done(job)
        self.assertEqual(item["completed"], self.pkg.size)
        self.assertEqual(self.calls, ["changed"])
        self.assertEqual(self.lib.store.selected(self.slug), job)
        self.assertEqual(self.lib.verify(self.slug, job)["revision"], self.new.revision)
        self.lib.activate(self.slug, "original")
        self.assertEqual(self.lib.store.selected(self.slug), "original")
        src = self.src / "model.safetensors"
        self.assertEqual(src.read_bytes(), self.changed[src.name])
        path = self.lib.store.path(self.slug, job) / src.name
        self.assertNotEqual(path.stat().st_ino, src.stat().st_ino)
        path.write_bytes(b"g" * 4096)
        self.assertEqual(src.read_bytes(), self.changed[src.name])
        with self.assertRaises(ValueError):
            self.lib.activate(self.slug, job)
        self.assertEqual(self.lib.store.selected(self.slug), "original")
        self.net.assert_not_called()

    def test_no_activity_without_current_plan_or_disk_space(self):
        plan = self.lib.plan(self.request)
        for req in [
            self.request,
            dict(self.request, token="bad"),
            dict(self.request, activate=False, token=plan["token"]),
        ]:
            with self.assertRaisesRegex(ValueError, "预览"):
                self.queue.start(req)
        with patch("app.model_library.free_bytes", return_value=1):
            with self.assertRaisesRegex(ValueError, "空间"):
                self.start()
        self.assertEqual(self.queue.jobs(), [])

    def test_only_damaged_file_is_downloaded_retry_then_reactivate(self):
        materialize(self.local, self.files)
        wrong = self.local / "model.safetensors"
        wrong.write_bytes(b"f" * 4096)

        def receive(pkg, spec, path, check, progress):
            self.assertEqual(spec.path, wrong.name)
            path.write_bytes(wrong.read_bytes())

        with patch.object(model_download, "receive", side_effect=receive) as downloader:
            job = self.start(dict(model=self.slug, activate=True))
            self.assertIn("摘要", self.done(job, "failed")["error"])
            self.assertEqual(downloader.call_count, 1)
        self.assertEqual(self.lib.store.selected(self.slug), "original")

        def valid(pkg, spec, path, check, progress):
            self.assertFalse(path.exists())
            path.write_bytes(self.files[spec.path])

        with patch.object(model_download, "receive", side_effect=valid):
            self.queue.resume(job)
            self.done(job)
        self.assertEqual(self.lib.store.selected(self.slug), job)
        self.assertEqual(wrong.read_bytes(), b"f" * 4096)
        with self.assertRaises(ValueError):
            self.queue.cancel(job)

    def test_pause_restart_resume_and_refuse_competing_writer(self):
        materialize(self.root / self.alt.folder, self.others)
        fl = threading.Event()
        go = threading.Event()

        def first(pkg, spec, path, check, progress):
            path.write_bytes(self.files[spec.path][:91])
            progress(91)
            fl.set()
            go.wait(4)
            check()
            raise AssertionError("pause ignored")

        req = dict(model=self.slug)
        with patch.object(model_download, "receive", side_effect=first):
            job = self.start(req)
            self.assertTrue(fl.wait(3))
            try:
                with self.assertRaises(ValueError):
                    self.start()
                with self.assertRaises(ValueError):
                    self.lib.store.set_target("")
                self.queue.pause(job)
            finally:
                go.set()
            self.done(job, "paused")
        self.assertEqual(self.lib.store.selected(self.slug), "original")
        file = self.root / ".soundbench" / "transfers" / (job + ".json")
        seal(file, dict(unseal(file), status="running"))
        self.queue = Transfers(self.lib, lambda: None)
        self.assertEqual(self.queue.get(job)["status"], "paused")
        self.net.assert_not_called()

        def second(pkg, spec, path, check, progress):
            self.assertEqual(path.read_bytes(), self.files[spec.path][:91])
            with path.open("ab") as out:
                out.write(self.files[spec.path][91:])

        with patch.object(model_download, "receive", side_effect=second):
            self.queue.resume(job)
            self.done(job)
        self.assertEqual(self.lib.store.selected(self.slug), "original")
        self.lib.activate(self.slug, job)

    def test_cancel_removes_only_owned_partial(self):
        def cut(pkg, spec, path, check, progress):
            path.write_bytes(b"abc")
            raise ValueError("interrupted")

        with patch.object(model_download, "receive", side_effect=cut):
            job = self.start(dict(model=self.slug))
            self.done(job, "failed")
        work = self.root / ".soundbench" / "incoming" / job
        self.assertTrue(work.exists())
        self.queue.cancel(job)
        self.assertFalse(work.exists())
        self.assertTrue(self.src.exists())
        self.assertEqual(self.queue.get(job)["status"], "cancelled")
        with self.assertRaises(ValueError):
            self.queue.resume(job)

    def test_power_loss_between_publish_and_pointer_save_can_resume_offline(self):
        store = self.lib.store
        with patch.object(store, "_save", side_effect=OSError("journal interrupted")):
            job = self.start()
            self.done(job, "failed")
        self.assertEqual(store.selected(self.slug), "original")
        # Simulate a crash at the rename boundary even if ordinary failures roll back.
        loc = self.root / ".soundbench"
        temp, final = loc / "incoming" / job, loc / "packages" / job
        if temp.is_dir():
            temp.rename(final)
        self.queue.resume(job)
        self.done(job)
        self.assertEqual(store.selected(self.slug), job)
        self.assertTrue(self.lib.verify(self.slug, job)["verified"])
        self.net.assert_not_called()

    def test_incompatible_update_is_never_activated(self):
        import hashlib

        from app.model_catalog import File, Package

        raw = self.changed["config.json"].replace(b"44100", b"22050")
        self.changed["config.json"] = raw
        bad = Package(
            self.slug,
            self.new.revision,
            (File("config.json", len(raw), hashlib.sha256(raw).hexdigest()), *self.new.files[1:]),
        )
        with patch.object(model_download, "latest", return_value=bad):
            self.lib.check(self.slug)
        materialize(self.src, self.changed)
        job = self.start(dict(self.request, revision=bad.revision))
        self.assertIn("配置", self.done(job, "failed")["error"])
        self.assertEqual(self.lib.store.selected(self.slug), "original")

    def test_manifest_damage_and_hidden_files_never_enter_inference(self):
        from app import models
        from app.records import read_json, write_json

        job = self.start()
        self.done(job)
        folder = self.lib.store.path(self.slug, job)
        (folder / "not-installed.safetensors").write_bytes(b"unexpected")
        with self.assertRaises(ValueError):
            self.lib.verify(self.slug, job)
        self.assertNotIn("snapshot", models.inspect(self.slug, slot=job))
        (folder / "not-installed.safetensors").unlink()
        path = folder.parent / (folder.name + ".manifest.json")
        data = read_json(path)
        data["siblings"][1]["lfs"]["sha256"] = "f" * 64
        write_json(path, data)
        with self.assertRaises(ValueError):
            self.lib.verify(self.slug, job)
        self.assertNotIn("snapshot", models.inspect(self.slug, slot=job))

    def test_broken_history_is_isolated_and_kept_for_diagnosis(self):
        job = self.start()
        self.done(job)
        path = self.root / ".soundbench" / "transfers" / "aaaaaaaaaaaaaaaaaaaa.json"
        path.write_text("{")
        warnings = []
        self.assertEqual([j["id"] for j in self.queue.jobs(warnings)], [job])
        self.assertIn(path.name, warnings[0])
        self.assertEqual(path.read_text(), "{")
        with self.assertRaises(ValueError):
            self.queue.resume(path.stem)

    def test_pause_progress_and_retry_never_replace_lost_local_files_with_network(self):
        req = dict(model=self.slug, mode="download")
        materialize(self.root / self.alt.folder, self.others)

        def missing(*args):
            (self.root / self.alt.folder / "t5gemma-b-b-ul2" / "tokenizer.model").unlink()
            path = args[2]
            path.write_bytes(self.files[args[1].path])

        with patch.object(model_download, "receive", side_effect=missing) as dl:
            job = self.start(req)
            self.done(job, "failed")
            self.queue.resume(job)
            self.done(job, "failed")
            self.assertEqual(dl.call_count, 1)
        self.assertEqual(self.lib.store.selected(self.slug), "original")

    def test_repair_is_pinned_to_the_installed_revision_after_restart(self):
        from app.model_library import Library

        with patch.object(model_download, "latest", return_value=self.new):
            self.lib.check(self.slug)
        materialize(self.src, self.changed)
        uid = self.start(dict(self.request, revision=self.new.revision))
        self.done(uid)
        folder = self.lib.store.path(self.slug, uid)
        (folder / "model.safetensors").unlink()
        restart = Library(self.root)
        plan = restart.plan(dict(model=self.slug, revision=self.new.revision))
        self.assertEqual(plan["download_bytes"], len(self.changed["model.safetensors"]))
        self.assertEqual(plan["revision"], self.new.revision)
        self.net.assert_not_called()

    def test_mac_copy_path_and_streaming_fallback_produce_independent_files(self):
        import subprocess
        import sys

        from app.model_transfers import _copy
        from tests.test_packages import fake_package

        spec = fake_package(size=9 * 1024**2)[0].files[1]
        src = self.src / spec.path
        src.write_bytes(b"b" * spec.size)
        for attempt in ("native", "fallback"):
            with self.subTest(attempt=attempt):
                target = self.base / (attempt + ".part")
                events = []
                with patch(
                    "app.model_transfers.subprocess.run",
                    wraps=subprocess.run,
                    side_effect=OSError("unavailable") if attempt == "fallback" else None,
                ) as cp:
                    _copy(spec, str(self.src), target, lambda: None, events.append)
                if sys.platform == "darwin":
                    cp.assert_called_once()
                    if attempt == "native":
                        self.assertEqual(events, [spec.size])
                    else:
                        self.assertGreater(len(events), 1)
                self.assertEqual(spec.verify(target), spec.sha256)
                self.assertNotEqual(src.stat().st_ino, target.stat().st_ino)
                with target.open("rb+") as f:
                    f.write(b"new")
                self.assertEqual(spec.verify(src), spec.sha256)
