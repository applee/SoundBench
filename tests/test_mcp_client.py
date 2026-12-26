"""Client stays portable and never sends credentials to a URL supplied by a tool result."""

import hashlib
import io
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

import soundbench_client as app


class PortableClientTests(TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.folder = Path(temp.name)
        self.config = self.folder / "soundbench.json"
        self.key = self.folder / "soundbench.token"
        self.key.write_text("sb_" + "a" * 20 + "_" + "k" * 43 + "\n")
        self.key.chmod(0o600)
        self.config.write_text(json.dumps({"url": "http://127.0.0.1:8897/mcp"}))
        env = patch.dict(os.environ, {}, clear=True)
        env.start()
        self.addCleanup(env.stop)

    def test_never_downgrade_or_follow_user_urls(self):
        for url in (
            "http://192.168.0.1:8897/mcp",
            "https://x:1/mcp?token=dummy",
            "https://me@host:1/mcp",
            "ftp://example.org/mcp",
            "http://localhost/",
            "https://x:1/mcp#test",
        ):
            self.config.write_text(json.dumps(dict(url=url)))
            with self.assertRaises(ValueError):
                app.Client(self.config)

    def test_digest_and_no_clobber(self):
        client = app.Client(self.config)
        target = self.folder / "sample.wav"
        uid = "f" * 20
        data = b"sound"
        h = hashlib.sha256(data).hexdigest()
        with patch.object(client, "request", side_effect=lambda *a: io.BytesIO(data)):
            with self.assertRaises(ValueError):
                client.fetch(uid, "1" * 64, target)
            self.assertFalse(target.exists())
            with self.assertRaises(ValueError):
                client.fetch("../test", h, target)
            client.fetch(uid, h, target)
            self.assertEqual(target.read_bytes(), data)
            with self.assertRaises(FileExistsError):
                client.fetch(uid, h, target)
            self.assertFalse(list(self.folder.glob("*.part")))

    def test_token_file_permissions_and_no_printing(self):
        client = app.Client(self.config)
        self.assertNotIn("sb_", repr(client))
        if os.name == "posix":
            self.key.chmod(0o644)
            with self.assertRaises(ValueError):
                client.token()
