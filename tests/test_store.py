"""Exercise the library on disposable data without a server or model process."""

import io
import json
import struct
import unittest
import wave
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from tempfile import TemporaryDirectory

from app.store import COMMON, Studio


class StudioTests(unittest.TestCase):
    def setUp(self):
        workspace = TemporaryDirectory()
        self.addCleanup(workspace.cleanup)
        self.root = Path(workspace.name)
        self.studio = Studio(self.root)
        self.original = self.root / "original.wav"
        with wave.open(str(self.original), "wb") as out:
            out.setparams((2, 2, 44100, 0, "NONE", "not compressed"))
            out.writeframes(struct.pack("<hh", -5000, 2500) * 4410)
        self.item = self.studio.add(
            self.original,
            {
                "title": "衣袖",
                "project": "甲",
                "prompt": "衣袖擦过",
                "caption": "A dry cloth swish",
                "seed": 321,
            },
        )
        self.ident = self.item["id"]
        self.source = self.studio.source(self.ident)

    def test_link_update_restart_and_unlink(self):
        before = self.studio.snapshot()
        self.assertEqual(self.studio.snapshot(before["version"]), {"version": before["version"]})
        self.studio.update(
            {
                "id": self.ident,
                "title": "短衣袖",
                "favorite": True,
                "projects": ["乙", "甲", "乙", "丙"],
            }
        )
        changed = self.studio.snapshot(before["version"])
        self.assertEqual(len(changed["items"]), 1)
        self.assertEqual(changed["projects"], ["甲", "乙", "丙"])
        restart = Studio(self.root)
        self.assertEqual(restart.snapshot()["items"], changed["items"])
        self.assertEqual(restart.snapshot()["projects"], changed["projects"])
        item = restart.get(self.ident)
        self.assertEqual(item["title"], "短衣袖")
        self.assertTrue(item["favorite"])
        self.assertEqual(item["projects"], ["乙", "丙"])
        self.assertEqual(restart.source(self.ident), self.source)
        self.assertEqual(len(list(restart.library.glob("*.wav"))), 1)
        moved = restart.update({"id": self.ident, "project": "乙"})
        self.assertEqual(moved["projects"], ["丙"])
        restart.update({"id": self.ident, "project": "", "projects": [], "favorite": False})
        item = Studio(self.root).get(self.ident)
        self.assertEqual((item["project"], item["projects"], item["favorite"]), ("", [], False))

    def test_preview_export_restart_and_name_collision(self):
        original = self.original.read_bytes()
        source = self.source.read_bytes()
        settings = {
            "start": 0.02,
            "end": 0.08,
            "channels": 1,
            "rate": 48000,
            "normalize": True,
            "fade_in": 3,
            "fade_out": 6,
        }
        request = {"id": self.ident, "project": "乙", "name": "擦过.wav", "settings": settings}
        preview = self.studio.preview(request)
        self.assertFalse(self.studio.history)
        self.assertFalse(list(self.studio.runtime.iterdir()))
        with wave.open(io.BytesIO(preview), "rb") as w:
            self.assertEqual(w.getparams()[:4], (1, 2, 48000, 2880))
        first = self.studio.export(request)
        self.assertEqual(Path(first["path"]), self.root / "exports" / "乙" / "擦过.wav")
        self.assertEqual(Path(first["path"]).read_bytes(), preview)
        meta_path = Path(first["metadata"])
        meta_bytes = meta_path.read_bytes()
        saved = json.loads(meta_bytes)
        self.assertEqual(saved["source"]["seed"], 321)
        self.assertEqual(saved["source"]["caption"], "A dry cloth swish")
        self.assertEqual(saved["source"]["project"], "甲")
        self.assertTrue(saved["settings"]["normalize"])
        self.assertAlmostEqual(saved["settings"]["duration"], 0.06)
        second = Studio(self.root).export({**request, "settings": {"gain_db": -6}})
        self.assertEqual(second["name"], "擦过-2.wav")
        self.assertNotEqual(Path(second["path"]).read_bytes(), preview)
        self.assertEqual(Path(first["path"]).read_bytes(), preview)
        self.assertEqual(meta_path.read_bytes(), meta_bytes)
        self.assertEqual(self.original.read_bytes(), original)
        self.assertEqual(self.source.read_bytes(), source)
        state = Studio(self.root).snapshot()
        self.assertEqual(state["warnings"], [])
        self.assertEqual(state["items"][0]["project"], "甲")
        self.assertEqual({row["id"] for row in state["history"]}, {first["id"], second["id"]})
        self.assertTrue(all(row["item_id"] == self.ident for row in state["history"]))

    def test_concurrent_exports_preserve_existing_orphan_metadata(self):
        folder = self.studio.exports / COMMON
        folder.mkdir(exist_ok=True)
        orphan = folder / "衣袖.json"
        orphan.write_text('{"source": "reserved"}', encoding="utf-8")
        req = {"id": self.ident, "project": "", "name": "衣袖"}
        with ThreadPoolExecutor(max_workers=3) as pool:
            records = list(pool.map(self.studio.export, [req] * 3))
        self.assertEqual(
            {entry["name"] for entry in records}, {"衣袖-2.wav", "衣袖-3.wav", "衣袖-4.wav"}
        )
        self.assertEqual(json.loads(orphan.read_bytes()), {"source": "reserved"})
        self.assertEqual(len(Studio(self.root).snapshot()["history"]), 3)

    def test_path_names_ids_and_invalid_parameters(self):
        for bad in (
            "..",
            "../outside",
            "/absolute-path",
            "a/b",
            "a\\b",
            "abc:",
            ".hidden",
            "x.",
            "bad\x00name",
            "a" * 69,
        ):
            for key in ("project", "name"):
                with self.subTest(key=key, value=bad), self.assertRaises(ValueError):
                    self.studio.export({"id": self.ident, key: bad})
        for bad in ("全部项目", "全部素材", "新建项目"):
            with self.assertRaises(ValueError):
                self.studio.enroll(bad)
        for bad in ("../../original", self.ident + ".wav", 1, None):
            with self.assertRaises(ValueError):
                self.studio.source(bad)
        for bad in ({"favorite": 1}, {"projects": "乙"}, {"projects": ["../"]}, {"title": "   "}):
            with self.assertRaises(ValueError):
                self.studio.update({"id": self.ident, **bad})
        with self.assertRaises(ValueError):
            self.studio.export({"id": self.ident, "settings": {"end": -0.1}})
        self.assertFalse(list(self.studio.exports.rglob("*.wav")))
        self.assertFalse(list(self.studio.exports.rglob("*.json")))
        self.assertEqual(Studio(self.root).get(self.ident), self.item)

    def test_symlinks_rejected(self):
        other = self.root / "unrelated"
        other.mkdir()
        (self.studio.exports / "乙").symlink_to(other, target_is_directory=True)
        with self.assertRaises(ValueError):
            self.studio.export({"id": self.ident, "project": "乙"})
        self.assertFalse(list(other.iterdir()))
        self.source.unlink()
        self.source.symlink_to(self.original)
        with self.assertRaises(ValueError):
            self.studio.preview({"id": self.ident})
        external = self.root / "linked-studio"
        external.mkdir()
        (external / "library").symlink_to(other, target_is_directory=True)
        with self.assertRaises(ValueError):
            Studio(external)

    def test_partial_metadata_does_not_hide_valid_record(self):
        (self.studio.library / "partial.json").write_text("{", encoding="utf-8")
        (self.studio.library / "orphan.json").write_text('{"id":"orphan"}', encoding="utf-8")
        state = Studio(self.root).snapshot()
        self.assertEqual([row["id"] for row in state["items"]], [self.ident])
        self.assertEqual(len(state["warnings"]), 2)
