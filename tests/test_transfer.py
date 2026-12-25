"""Verify the real offline CLI. The source tree is checked before AND after import."""

from __future__ import annotations

import hashlib
import json
import os
import shutil
import struct
import subprocess
import sys
import unittest
import wave
from pathlib import Path
from tempfile import TemporaryDirectory

from app.store import Studio


def save(path, value):
    path.write_text(json.dumps(value, ensure_ascii=False), encoding="utf-8")


def tree(path):
    return {
        str(f.relative_to(path)): (f.stat().st_mtime_ns, hashlib.sha256(f.read_bytes()).hexdigest())
        for f in path.rglob("*")
        if f.is_file()
    }


class TransferTests(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.base = Path(tmp.name)
        self.root = self.base / "new workspace"
        self.old = self.base / "v0"
        self.lib = self.old / "library"
        self.lib.mkdir(parents=True)
        save(self.lib / "projects.json", ["舞台 特效", "待制作"])
        self.src, self.dst = "1" * 20, "2" * 20
        for i, asset in enumerate([self.src, self.dst]):
            audio = self.lib / (asset + ".wav")
            with wave.open(str(audio), "wb") as f:
                f.setparams((1, 2, 16000, 0, "NONE", "not compressed"))
                f.writeframes(struct.pack("<hh", 100 + i, -100 - i) * 800)
            save(
                audio.with_suffix(".json"),
                dict(
                    id=asset,
                    created="2025-01-01",
                    duration=0.1,
                    sample_rate=16000,
                    channels=1,
                    peak_db=-50,
                    peaks=[0.003] * 240,
                    project="舞台 特效",
                    projects=[],
                    kind="import" if i else "generated",
                    favorite=bool(i),
                    prompt="" if i else "玉佩落地",
                    caption="" if i else "Jade pendant drops",
                    seed=None if i else 123,
                    title="落地" if i else "玉佩",
                    custom={"keep": 23},
                ),
            )
        self.manifest = self.base / "map.json"
        self.entries = {
            "schema": 1,
            "groups": {"舞台 特效": {"project": "舞台", "collection": "特效"}},
            "items": {
                self.dst: {
                    "parents": [self.src],
                    "refs": ["layers.json"],
                    "type": "game",
                    "data": {"target": "stage/jade.wav", "role": "青衣"},
                }
            },
        }
        save(self.manifest, self.entries)
        self.before = tree(self.old)

    def run_cli(self, *args, ok=True, target=None):
        proc = subprocess.run(
            [sys.executable, "-B", "-m", "app.cli", *map(str, args)],
            capture_output=True,
            text=True,
            timeout=15,
            env={**os.environ, "SOUNDBENCH_HOME": str(target or self.root)},
        )
        if ok:
            self.assertEqual(proc.returncode, 0, proc.stderr[:400] + proc.stdout[:400])
        else:
            self.assertNotEqual(proc.returncode, 0)
        self.assertTrue(proc.stdout.startswith("{"), msg=proc.stderr[:500])
        return json.loads(proc.stdout)

    def migrate(self, *options, **kw):
        return self.run_cli("migrate", self.old, "--manifest", self.manifest, *options, **kw)

    def test_preflight_writes_nothing_then_copies_bytes_and_history(self):
        report = self.migrate()
        self.assertEqual(report["planned"], 2)
        self.assertEqual(report["unknown_fields"], {"custom": 2})
        self.assertFalse(self.root.exists())
        self.assertEqual(tree(self.old), self.before)
        self.assertEqual(self.migrate("--apply")["copied"], 2)
        db = Studio(self.root)
        self.assertEqual(set(db.projects), {"舞台", "待制作"})
        self.assertEqual(db.search(project="舞台", collection="特效")["total"], 2)
        self.assertEqual(db.detail(self.dst)["role"], "青衣")
        self.assertTrue(db.get(self.dst)["favorite"])
        self.assertEqual(db.detail(self.dst)["sources"][0]["seed"], 123)
        self.assertEqual(db.get(self.dst)["prompt"], "")
        for key in (self.src, self.dst):
            self.assertEqual(db.source(key).read_bytes(), (self.lib / (key + ".wav")).read_bytes())
            self.assertNotEqual(db.source(key).stat().st_ino, (self.lib / (key + ".wav")).stat().st_ino)
            archive = self.root / "archive" / "legacy" / "library" / (key + ".json")
            self.assertEqual(archive.read_bytes(), (self.lib / archive.name).read_bytes())
        self.assertEqual(tree(self.old), self.before)

    def test_rerun_is_a_noop_even_after_active_edits(self):
        self.migrate("--apply")
        db = Studio(self.root)
        db.update({"id": self.dst, "title": "更新后"})
        before = tree(self.root)
        result = self.migrate("--apply")
        self.assertEqual((result["unchanged"], result["copied"]), (2, 0))
        self.assertEqual(tree(self.root), before)
        self.assertEqual(Studio(self.root).get(self.dst)["title"], "更新后")
        self.assertEqual(tree(self.old), self.before)

    def test_rejects_source_or_destination_drift_and_changed_manifest(self):
        self.migrate("--apply")
        before = tree(self.root)
        original = self.lib / (self.src + ".wav")
        wav = original.read_bytes()
        original.write_bytes(wav[:-2] + b"zz")
        self.assertIn(self.src, str(self.migrate("--apply", ok=False)["errors"]))
        original.write_bytes(wav)
        self.assertEqual(tree(self.root), before)
        self.entries["items"][self.dst]["parents"] = []
        save(self.manifest, self.entries)
        self.assertTrue(self.migrate("--apply", ok=False)["errors"])
        self.assertEqual(tree(self.root), before)
        self.entries["items"][self.dst]["parents"] = [self.src]
        save(self.manifest, self.entries)
        target = self.root / "library" / original.name
        target.write_bytes(wav[:-2] + b"zz")
        self.assertIn(self.src, str(self.migrate("--apply", ok=False)["errors"]))
        self.assertIn(self.src, str(self.run_cli("verify", ok=False)["errors"]))
        self.assertEqual(target.read_bytes()[-2:], b"zz")

    def test_bad_inputs_never_publish_partial_library(self):
        (self.lib / (self.dst + ".wav")).unlink()
        shutil.copy(self.lib / (self.src + ".json"), self.lib / ("3" * 20 + ".json"))
        (self.lib / ("4" * 20 + ".wav")).symlink_to(self.lib / (self.src + ".wav"))
        report = self.migrate("--apply", ok=False)
        self.assertIn(self.dst, str(report["errors"]))
        self.assertIn("3" * 20, str(report["errors"]))
        self.assertIn("4" * 20, str(report["errors"]))
        self.assertFalse(self.root.exists())

    def test_unknown_sources_cycle_and_wrong_hash_are_blocked(self):
        for changes in ({"parents": ["f" * 20]}, {"parents": [self.dst]}, {"sha256": "a" * 64}):
            with self.subTest(changes=changes):
                self.entries["items"][self.dst] = changes
                save(self.manifest, self.entries)
                self.assertTrue(self.migrate("--apply", ok=False)["errors"])
                self.assertFalse(self.root.exists())

    def test_refuses_nonempty_and_overlapping_targets(self):
        for path in (self.old, self.old / "copy", self.base):
            self.assertTrue(self.migrate("--apply", target=path, ok=False)["errors"])
        self.assertEqual(tree(self.old), self.before)
        self.assertFalse((self.old / "copy").exists())

    def test_evidence_is_a_verified_read_only_copy_restricted_to_this_item(self):
        root = self.base / "evidence"
        root.mkdir()
        f = root / "layers.json"
        content = '{"mix": "stone and water"}'
        f.write_text(content)
        self.entries["context"] = {"evidence": {f.name: hashlib.sha256(content.encode()).hexdigest()}}
        save(self.manifest, self.entries)
        self.migrate("--apply", "--evidence", root)
        f.write_text("replaced")
        db = Studio(self.root)
        self.assertEqual(db.detail(self.dst)["archived_refs"], [0])
        self.assertEqual(db.evidence(self.dst, 0)["text"], content)
        with self.assertRaises(ValueError):
            db.evidence(self.src, 0)
        with self.assertRaises(ValueError):
            db.evidence(self.dst, -1)
        self.assertTrue(self.migrate("--apply", "--evidence", root, ok=False)["errors"])
        self.assertEqual(db.evidence(self.dst, 0)["text"], content)

    def test_evidence_paths_cannot_escape_or_include_unrelated_files(self):
        root = self.base / "evidence"
        root.mkdir()
        f = self.base / "outside.json"
        f.write_text("{}")
        (root / "linked.json").symlink_to(f)
        for name in ("../outside.json", "linked.json", "other.json"):
            self.entries["items"][self.dst]["refs"] = [name] if name != "other.json" else []
            self.entries["context"] = {"evidence": {name: hashlib.sha256(b"{}").hexdigest()}}
            save(self.manifest, self.entries)
            self.assertTrue(self.migrate("--apply", "--evidence", root, ok=False)["errors"])
            self.assertFalse(self.root.exists())

    def test_interrupted_or_archived_jobs_are_preserved_without_reexecution(self):
        state = self.base / "snapshot.json"
        job = dict(
            id="3" * 20,
            title="玉佩",
            project="舞台 特效",
            status="done",
            done=1,
            count=1,
            ids=[self.src],
            prompt="玉佩落地",
            caption="Jade pendant drops",
        )
        save(state, dict(app="SoundBench", items=[{"id": self.src}, {"id": self.dst}], jobs=[job]))
        self.migrate("--state", state, "--apply")
        db = Studio(self.root)
        self.assertEqual(db.summary(compact=True)["job_count"], 1)
        self.assertEqual(db.jobs[job["id"]]["ids"], [self.src])
        self.assertTrue(db.jobs[job["id"]]["archived"])

    def test_verify_detects_loss_of_both_sides_of_a_migrated_pair(self):
        self.run_cli("migrate", self.old, "--apply")
        for suffix in (".json", ".wav"):
            (self.root / "library" / (self.dst + suffix)).unlink()
        report = self.run_cli("verify", ok=False)
        self.assertIn(self.dst, str(report["errors"]))
        self.assertTrue(self.run_cli("backup", self.base / "broken", ok=False)["errors"])
        self.assertFalse((self.base / "broken").exists())

    def test_dry_run_reports_corrupt_project_or_missing_receipt_without_writes(self):
        self.migrate("--apply")
        p = next((self.root / "projects").glob("*/project.json"))
        p.write_text("{")
        before = tree(self.root)
        self.assertTrue(self.migrate(ok=False)["errors"])
        self.assertEqual(tree(self.root), before)

    def test_restore_rebuilds_index_and_preserves_edits_and_exports(self):
        self.migrate("--apply")
        db = Studio(self.root)
        db.annotate(self.src, "舞台", {"edit": {"gain_db": -5}})
        db.export(dict(id=self.dst, name="落地"))
        backup, new = self.base / "copy", self.base / "restored"
        self.run_cli("backup", backup)
        self.assertFalse((backup / "index").exists())
        self.assertFalse((backup / "runtime").exists())
        self.assertTrue(self.run_cli("restore", backup, target=new)["ok"])
        db = Studio(new)
        self.assertEqual(db.search(q="玉佩")["total"], 1)
        self.assertEqual(db.detail(self.src)["edit"], {"gain_db": -5})
        self.assertEqual(db.detail(self.src)["outputs"][0]["id"], self.dst)
        self.assertTrue(Path(next(iter(db.history.values()))["path"]).is_relative_to(new))
        self.assertTrue(self.run_cli("verify", target=new)["ok"])
        self.assertEqual(self.run_cli("reindex", target=new)["items"], 2)
        (backup / "library" / (self.src + ".json")).write_text("{}")
        bad = self.base / "bad"
        self.assertTrue(self.run_cli("restore", backup, target=bad, ok=False)["errors"])
        self.assertFalse(bad.exists())
        self.assertTrue(self.run_cli("restore", backup, target=self.root, ok=False)["errors"])
        self.assertEqual(tree(self.old), self.before)
