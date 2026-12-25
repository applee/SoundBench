"""Local catalogue and storage. No external downloads or installed weights needed."""

import hashlib
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from app import model_catalog as catalog
from app import models
from app.model_store import Store


def sha(data):
    return hashlib.sha256(data).hexdigest()


def fake_package(slug="small-music", rev="b", size=4096):
    original = catalog.builtin(slug)
    contents = {
        "config.json": json.dumps(
            dict(
                model_type="stable_audio_3",
                sample_rate=44100,
                sample_size=44100 * models.resolve(slug).max_seconds,
                audio_channels=2,
            )
        ).encode(),
        "model.safetensors": (rev.encode() * size),
        "t5gemma-b-b-ul2/model.safetensors": b"same text encoder",
        "t5gemma-b-b-ul2/tokenizer.model": b"tokenizer",
    }
    pkg = catalog.Package(
        slug, rev * 40, tuple(catalog.File(n, len(v), sha(v)) for n, v in contents.items())
    )
    assert original.repo == pkg.repo
    return pkg, contents


def materialize(folder, contents):
    folder.mkdir(exist_ok=True, parents=True)
    for name, raw in contents.items():
        f = folder / name
        f.parent.mkdir(exist_ok=True, parents=True)
        f.write_bytes(raw)
    return folder


class CatalogueTests(unittest.TestCase):
    def test_speech_variants_are_distinct_and_locked(self):
        from app.model_library import details

        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "config.json"
            for slug, kind in (("qwen3-tts-base", "base"), ("qwen3-tts-voicedesign", "voice_design")):
                pkg = catalog.builtin(slug)
                model = models.resolve(slug)
                self.assertEqual(pkg.folder, pkg.repo.split("/")[-1].lower())
                self.assertEqual(model.id, pkg.repo)
                self.assertIn("Qwen3-TTS", details(pkg)["terms"])
                self.assertNotIn("music", model.tasks)
                with self.assertRaises(ValueError):
                    catalog.Package(slug, pkg.revision, pkg.files[:-1])
                cfg = dict(
                    model_type="qwen3_tts",
                    tts_model_type=kind,
                    tts_model_size="1b7",
                    quantization=dict(bits=8),
                    tokenizer_type="qwen3_tts_tokenizer_12hz",
                    talker_config={},
                    speaker_encoder_config={"enc_dim": 1024},
                )
                path.write_text(json.dumps(cfg))
                models.validate_config(model, path)
                path.write_text(json.dumps(dict(cfg, tts_model_type="custom_voice")))
                with self.assertRaises(ValueError):
                    models.validate_config(model, path)
                with self.assertRaises(ValueError):
                    models.for_task(None, "", "sfx", slug)
        self.assertEqual(models.resolve("qwen3-tts-voicedesign").tasks, ("design",))

    def test_known_revisions_only_list_pinned_files(self):
        for slug in (
            "small-music",
            "small-sfx",
            "medium",
            catalog.TTS,
            "qwen3-tts-base",
            "qwen3-tts-voicedesign",
            "translation",
        ):
            pkg = catalog.builtin(slug)
            self.assertEqual(pkg, catalog.unpack(pkg.record()))
            self.assertRegex(pkg.revision, r"^[0-9a-f]{40}$")
            self.assertGreater(pkg.size, 75000000)
            for f in pkg.files:
                self.assertRegex(f.sha256, r"^[0-9a-f]{64}$")
                self.assertTrue(
                    pkg.url(f).startswith(
                        "https://huggingface.co/" + pkg.repo + "/resolve/" + pkg.revision + "/"
                    )
                )
                self.assertNotIn("..", f.path)
        self.assertIn("/opus-mt-zh-en/", pkg.url(pkg.files[0]))
        for name in ("https://example.org", "../models", "tts", None, []):
            with self.assertRaises(ValueError):
                catalog.builtin(name)

    def test_metadata_cannot_redirect_or_introduce_new_files(self):
        p = catalog.builtin("small-music")
        remote = dict(
            id=p.repo,
            sha="b" * 40,
            gated=False,
            private=False,
            siblings=[dict(rfilename=f.path, size=f.size, lfs={"sha256": f.sha256}) for f in p.files],
        )
        remote["siblings"].append(dict(rfilename="../../secret", size=9))
        version = catalog.from_hub(p.slug, remote)
        self.assertEqual(version.revision, "b" * 40)
        self.assertEqual(version.files, p.files)
        for changes in [
            dict(id="other"),
            dict(gated="auto"),
            dict(private=True),
            dict(sha="../bad"),
            dict(siblings=[]),
            dict(siblings=remote["siblings"] * 2),
        ]:
            with self.assertRaises(ValueError):
                catalog.from_hub(p.slug, dict(remote, **changes))
        for field, value in [("size", True), ("size", 2**46), ("lfs", {"sha256": "wrong"})]:
            files = [dict(f) for f in remote["siblings"]]
            files[0][field] = value
            with self.assertRaises(ValueError):
                catalog.from_hub(p.slug, dict(remote, siblings=files))
        record = p.record()
        record["files"][0]["path"] = "../oops"
        with self.assertRaises(ValueError):
            catalog.unpack(record)

    def test_verify_rejects_same_length_edit(self):
        pkg, files = fake_package()
        with tempfile.TemporaryDirectory() as temp:
            folder = materialize(Path(temp) / "a", files)
            for f in pkg.files:
                self.assertEqual(f.verify(folder / f.path), f.sha256)
            p = folder / pkg.files[0].path
            p.write_bytes(b"!" * p.stat().st_size)
            with self.assertRaises(ValueError):
                pkg.files[0].verify(p)


class StorageTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.tmp = Path(tmp.name).resolve()
        self.root = self.tmp / "models"
        patcher = patch.object(models, "MODELS", self.root)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.store = Store(self.root)
        self.pkg, self.raw = fake_package()
        self.model = models.resolve(self.pkg.slug)

    def test_reading_missing_library_does_not_create_files(self):
        self.assertEqual(self.store.selected(self.pkg.slug), "original")
        self.assertEqual(self.model.path, self.root / self.model.directory)
        self.assertFalse(self.root.exists())

    def test_location_confines_writes_and_rejects_symlinks(self):
        p = self.tmp / "other"
        p.mkdir()
        link = self.tmp / "shortcut"
        link.symlink_to(p)
        for bad in ("relative", str(link), str(p / "missing"), str(Path.cwd()), "/"):
            with self.assertRaises(ValueError):
                self.store.set_target(bad)
        self.store.set_target(str(p))
        self.assertEqual(self.store.target(), p)
        with self.store.writer(), self.assertRaises(ValueError):
            with Store(self.root).writer():
                self.fail("conflicting write")
        self.store.set_target(str(self.root))
        self.assertEqual(self.store.target(), self.root)
        self.assertFalse(any(f.is_file() for f in p.iterdir()))

    def test_originals_are_still_present_after_publish_and_switch(self):
        original = materialize(self.root / self.model.directory, self.raw)
        with self.store.writer():
            slot = "8" * 20
            loc = self.store.target()
            staging = self.store.stage(loc, slot)
            materialize(staging / self.model.directory, self.raw)
            self.store.publish(self.pkg, slot, loc)
            self.assertEqual(self.model.path, original)
            self.store.activate(self.pkg.slug, slot)
            self.assertNotEqual(self.model.path, original)
            self.assertTrue(models.inspect(self.model.id, verify=True)["verified"])
            self.assertEqual(models.inspect(self.model.id)["slot"], slot)
            self.store.activate(self.pkg.slug, "original")
        self.assertEqual(self.model.path, original)
        self.assertTrue((self.store.path(self.pkg.slug, slot) / "config.json").exists())
        for name, raw in self.raw.items():
            self.assertEqual((original / name).read_bytes(), raw)
        with self.assertRaises(ValueError):
            self.store.path("small-sfx", slot)
