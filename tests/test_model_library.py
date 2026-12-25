"""Local installation plans and version management run without ML hardware or a network."""

import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from app import model_catalog as catalog
from app import model_download, models
from app.model_library import Library
from tests.test_packages import fake_package, materialize


class LibraryTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.base = Path(tmp.name).resolve()
        self.root = self.base / "models"
        self.pkg, self.files = fake_package()
        self.alt, self.others = fake_package("small-sfx", "c")
        self.new, self.changed = fake_package(rev="d")
        known = {p.slug: p for p in (self.pkg, self.alt)}
        builtin = catalog.builtin
        self.enterContext(
            patch.object(catalog, "builtin", side_effect=lambda slug: known.get(slug) or builtin(slug))
        )
        self.enterContext(patch.object(models, "MODELS", self.root))
        self.net = self.enterContext(
            patch.object(
                model_download, "open_public", side_effect=AssertionError("unexpected network")
            )
        )
        self.lib = Library(self.root)
        self.slug = self.pkg.slug
        self.src = self.base / "media"
        self.local = self.root / self.pkg.folder

    def row(self):
        return next(r for r in self.lib.listing()["models"] if r["slug"] == self.slug)


class PlanTests(LibraryTest):
    def test_open_does_not_create_folders_or_check_hub(self):
        self.assertFalse(self.row()["versions"])
        self.assertGreater(self.lib.listing()["free_bytes"], 0)
        self.assertFalse(self.root.exists())
        self.assertEqual(self.lib.plan(dict(model=self.slug))["download_bytes"], self.pkg.size)
        self.assertFalse(self.root.exists())
        self.net.assert_not_called()

    def test_offline_requires_real_source_no_fallback_no_links(self):
        req = dict(model=self.slug, mode="offline", source=str(self.src))
        for bad in ["", None, "https://example.com", "../"]:
            with self.assertRaises(ValueError):
                self.lib.plan(dict(req, source=bad))
        materialize(self.src, self.files)
        src = self.src / "model.safetensors"
        raw = src.read_bytes()
        plan = self.lib.plan(req)
        self.assertEqual((plan["source_bytes"], plan["download_bytes"]), (self.pkg.size, 0))
        src.write_bytes(b"g" * len(raw))
        with self.assertRaisesRegex(ValueError, "摘要"):
            self.lib.plan(req)
        src.unlink()
        with self.assertRaises(ValueError):
            self.lib.plan(req)
        materialize(self.local, self.files)
        src.symlink_to(self.local / src.name)
        with self.assertRaises(ValueError):
            self.lib.plan(req)
        self.net.assert_not_called()

    def test_only_verified_files_count_for_reuse_and_repair(self):
        materialize(self.root / self.alt.folder, self.others)
        plan = self.lib.plan(dict(model=self.slug))
        self.assertEqual(plan["download_bytes"], 4096)
        self.assertEqual(plan["reuse_bytes"], self.pkg.size - 4096)
        materialize(self.local, self.files)
        self.assertEqual(self.lib.plan(dict(model=self.slug))["download_bytes"], 0)
        self.assertTrue(self.lib.verify(self.slug, "original")["verified"])
        self.assertTrue(self.row()["versions"][0]["verified"])
        (self.local / "model.safetensors").write_bytes(b"e" * 4096)
        self.assertFalse(self.row()["versions"][0]["verified"])
        with self.assertRaises(ValueError):
            self.lib.verify(self.slug, "original")
        self.assertIn("摘要", self.row()["versions"][0]["issue"])
        self.assertEqual(self.lib.plan(dict(model=self.slug))["download_bytes"], 4096)
        self.assertTrue(self.row()["versions"][0]["issue"])

    def test_storage_is_for_future_installs_and_checks_free_space(self):
        materialize(self.local, self.files)
        target = self.base / "more"
        target.mkdir()
        before = self.lib.plan(dict(model=self.slug))
        self.lib.store.set_target(str(target))
        self.assertEqual(self.lib.store.path(self.slug), self.local)
        after = self.lib.plan(dict(model=self.slug))
        self.assertNotEqual(before["token"], after["token"])
        self.assertEqual(after["target"], str(target))
        with patch("app.model_library.free_bytes", return_value=3):
            self.assertFalse(self.lib.plan(dict(model=self.slug))["fits"])
        target.rename(self.base / "removed")
        self.assertTrue(self.lib.listing()["storage_error"])
        with self.assertRaises(ValueError):
            self.lib.plan(dict(model=self.slug))
        self.lib.store.set_target("")
        self.assertFalse(self.lib.listing()["storage_error"])

    def test_explicit_latest_cannot_redirect_builtin_or_auto_activate(self):
        with self.assertRaises(ValueError):
            self.lib.plan(dict(model=self.slug, revision="f" * 40))
        with patch.object(model_download, "latest", return_value=self.new) as network:
            result = self.lib.check(self.slug)
            network.assert_called_once_with(self.slug)
        self.assertEqual(result["revision"], self.new.revision)
        self.assertEqual(self.lib.plan(dict(model=self.slug))["revision"], self.pkg.revision)
        self.assertEqual(
            self.lib.plan(dict(model=self.slug, revision=result["revision"]))["revision"],
            self.new.revision,
        )
        self.assertFalse(self.root.exists())
        self.net.assert_not_called()
