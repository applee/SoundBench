import base64
import hashlib
import io
import json
import zipfile
from unittest.mock import patch

from app.agents import Agents
from app.speech_output import subtitles
from tests.test_voice_edits import EditFixture


class DeliveryTests(EditFixture):
    def setUp(self):
        super().setUp()
        self.api = Agents(self.runner)
        self.first = self.api.keys.issue("a", ["港口"], scope="generate")
        self.second = self.api.keys.issue("b", ["港口"])
        self.write(6, 48000)
        self.fx = self.db.add(self.tone, dict(title="铜锣", project="港口"))
        self.other = self.db.add(self.tone, dict(title="风", project=""))

    def invoke(self, tool, grant=None, **kw):
        return self.api.call(
            (grant or self.first)["token"], "soundbench_" + tool, dict(project="港口", **kw)
        )

    def unpack(self, ticket):
        data = bytearray()
        while len(data) < ticket["bytes"]:
            packet = self.invoke("read_chunk", download_id=ticket["download_id"], offset=len(data))
            data += base64.b64decode(packet["data"], validate=True)
            self.assertEqual(packet["next_offset"], len(data))
        self.assertTrue(packet["eof"])
        self.assertEqual(hashlib.sha256(data).hexdigest(), ticket["sha256"])
        return bytes(data)

    def test_download_and_bundle_are_portable_and_bound_to_one_client(self):
        ticket = self.invoke("download_asset", id=self.base["id"])
        self.assertNotIn(str(self.db.root), json.dumps(ticket))
        self.assertEqual(self.unpack(ticket), self.db.source(self.base["id"]).read_bytes())
        with self.assertRaises(ValueError):
            self.invoke("read_chunk", self.second, download_id=ticket["download_id"], offset=0)
        bundle = self.invoke("download_bundle", ids=[self.base["id"], self.fx["id"]])
        with zipfile.ZipFile(io.BytesIO(self.unpack(bundle))) as z:
            self.assertIsNone(z.testzip())
            self.assertEqual(
                z.read("subtitles/" + self.base["id"] + ".srt").decode(), subtitles(self.base)
            )
            self.assertNotIn("reference", z.read("manifest.json").decode())
            for row in (self.base, self.fx):
                self.assertEqual(
                    z.read("audio/" + row["id"] + ".wav"), self.db.source(row["id"]).read_bytes()
                )
        with self.assertRaises(ValueError):
            self.invoke("download_bundle", ids=[self.base["id"], self.other["id"]])
        with patch("app.agent_files.time.time", return_value=ticket["expires"] + 1):
            with self.assertRaises(ValueError):
                self.unpack(ticket)
        self.api.keys.revoke(self.first["id"])
        with self.assertRaises(ValueError):
            self.unpack(bundle)

    def test_voice_retake_and_mix_only_use_permitted_sources(self):
        listing = self.invoke("list_voices")
        self.assertIn(self.guide_id, {v["id"] for v in listing["performances"]})
        self.assertNotIn("transcript", json.dumps(listing))
        receipt = self.invoke("retake_voice", id=self.base["id"], part=2, request_id="take-1")
        self.assertEqual(self.db.jobs[receipt["id"]]["retake"]["part"], 2)
        before = set(self.db.items)

        def mix(uid):
            return self.invoke(
                "mix_preview", id=self.base["id"], layers=[dict(role="effect", id=uid)], mode="mono"
            )

        with self.assertRaises(ValueError):
            mix(self.other["id"])
        self.assertEqual(self.unpack(mix(self.fx["id"]))[:4], b"RIFF")
        self.assertEqual(before, set(self.db.items))

    def test_no_arbitrary_paths_or_corrupt_audio(self):
        with self.assertRaises(ValueError):
            self.invoke("download_asset", id="../workspace.json")
        with self.assertRaises(ValueError):
            self.invoke("download_bundle", ids=[self.fx["id"]] * 2)
        self.db.source(self.fx["id"]).write_bytes(b"broken")
        with self.assertRaises(ValueError):
            self.invoke("download_asset", id=self.fx["id"])
