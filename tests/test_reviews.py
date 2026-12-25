"""Media packet boundaries, projects, byte ranges and timestamped notes."""

import io
import json
import struct
from pathlib import Path

from app.reviews import stream_range
from app.store import Studio
from app.transfer import make_backup, restore, verify
from tests.test_production import ProductionCase


class ReviewTests(ProductionCase):
    def packet(self, **kwargs):
        video = b"\0\0\0\x18ftypisom" + bytes(40)
        track = self.audio.read_bytes()
        desc = {
            "project": "A",
            "clip": "scene09",
            "title": "Stairs",
            "ext": "mp4",
            "fps": 60,
            "video_size": len(video),
            "tracks": [{"label": "Live", "size": len(track)}],
            **kwargs,
        }
        data = json.dumps(desc).encode()
        return struct.pack(">I", len(data)) + data + video + track

    def test_video_project_markers_notes_and_backup(self):
        self.db.annotate(
            self.a, "A", {"events": [{"clip": "scene09", "cue": "hit", "time": 0.03, "frame": 2}]}
        )
        self.db.annotate(self.b, "A", {"beds": ["scene09"]})
        r = self.db.reviews
        packet = self.packet()
        clip = r.receive(io.BytesIO(packet), len(packet))
        uid = clip["id"]
        self.assertEqual(clip["tracks"][0]["label"], "Live")
        self.assertEqual(len(r.list("A")), 1)
        self.assertEqual(len(r.list("B")), 0)
        self.assertEqual(r.detail(uid)["events"][0]["id"], self.a)
        self.assertEqual(r.detail(uid)["beds"][0]["id"], self.b)
        self.assertEqual(r.media(uid, "0")[0].read_bytes(), self.audio.read_bytes())
        self.assertEqual(r.media(uid, "video")[1], "video/mp4")
        r.note({"id": uid, "track": 0, "time": 0.03, "status": "revise", "text": "softer"})
        with self.assertRaises(ValueError):
            r.note({"id": uid, "time": 0.01, "track": 8})
        details = Studio(self.workspace).reviews.detail(uid)
        self.assertEqual(details["notes"][0]["text"], "softer")
        self.assertEqual(details["status"], "revise")
        self.assertIn("scene09", self.db.summary()["clips"])
        with self.assertRaises(ValueError):
            r.receive(io.BytesIO(packet), len(packet))
        make_backup(self.workspace, self.temp / "backup")
        restore(self.temp / "backup", self.temp / "restored")
        copy = Studio(self.temp / "restored")
        self.assertEqual(copy.reviews.detail(uid), details)
        r.media(uid, "video")[0].write_bytes(b"bad")
        self.assertFalse(verify(self.db)["ok"])

    def test_range_and_failed_upload(self):
        self.assertEqual(stream_range("bytes=3-9", 9), (3, 8))
        self.assertEqual(stream_range("bytes=2-", 30), (2, 29))
        self.assertEqual(stream_range("bytes=-4", 18), (14, 17))
        for bad in ["bytes=1-3,8-9", "bytes=3-1", "bytes=20-", "bytes=-0", "1-4", "bytes=2-z"]:
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                stream_range(bad, 12)
        for packet in (
            self.packet(video_size=240),
            self.packet(ext="../../x"),
            self.packet(project="none"),
            self.packet()[:-5],
            self.packet(tracks=[]),
        ):
            with self.assertRaises(ValueError):
                self.db.reviews.receive(io.BytesIO(packet), len(packet))
        self.assertEqual(self.db.reviews.list(), [])
        self.assertEqual(len(list(Path(self.workspace).rglob("*.mp4"))), 0)
