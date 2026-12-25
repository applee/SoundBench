import io
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch
from urllib.error import HTTPError

from app import model_download as net
from tests.test_packages import fake_package


class Response(io.BytesIO):
    def __init__(self, raw, status=200, headers=None):
        super().__init__(raw)
        self.status = status
        self.headers = {"Content-Length": str(len(raw)), **(headers or {})}


class NetworkTests(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = Path(tmp.name) / "file.part"
        self.pkg, files = fake_package()
        self.f = self.pkg.files[1]
        self.data = files[self.f.path]
        self.events = []

    def get(self):
        return net.receive(self.pkg, self.f, self.path, lambda: None, self.events.append)

    def test_resume_checks_range_and_ignores_mismatched_response(self):
        self.path.write_bytes(self.data[:77])
        with patch.object(
            net,
            "open_public",
            return_value=Response(self.data[77:], 206, {"Content-Range": "bytes 77-4095/4096"}),
        ) as opened:
            self.get()
            self.assertEqual(opened.call_args.args[1], 77)
        self.assertEqual(self.path.read_bytes(), self.data)
        self.path.write_bytes(b"x" * 77)
        with patch.object(net, "open_public", return_value=Response(self.data, 200)):
            self.get()
        self.assertEqual(self.path.read_bytes(), self.data)
        for invalid in ["bytes 75-4095/4096", "bytes 77-4095/5555", "bytes 77-220/4096", ""]:
            self.path.write_bytes(self.data[:77])
            with (
                patch.object(
                    net,
                    "open_public",
                    return_value=Response(self.data[77:], 206, {"Content-Range": invalid}),
                ),
                self.assertRaises(ValueError),
            ):
                self.get()
            self.assertEqual(self.path.read_bytes(), self.data[:77])

    def test_truncation_preserves_bytes_for_explicit_retry(self):
        with (
            patch.object(
                net,
                "open_public",
                return_value=Response(self.data[:17], headers={"Content-Length": "4096"}),
            ),
            self.assertRaises(ValueError),
        ):
            self.get()
        self.assertEqual(self.path.stat().st_size, 17)
        with (
            patch.object(net, "open_public", return_value=Response(self.data + b"x")) as get,
            self.assertRaises(ValueError),
        ):
            self.get()
        self.assertEqual(get.call_count, 1)
        self.assertEqual(self.path.stat().st_size, 17)

    def test_public_origin_policy_and_private_redirect_errors(self):
        for url in [
            "http://huggingface.co/x",
            "https://huggingface.co.invalid/x",
            "https://fakehf.co/path",
            "https://127.0.0.1/",
            "https://user:pw@huggingface.co/",
            "file:///tmp",
            "https://hf.co:444/a",
        ]:
            with self.assertRaises(ValueError):
                net.check_url(url)
        for url in ["https://huggingface.co/a", "https://cas-bridge.xethub.hf.co/x"]:
            net.check_url(url)
        err = HTTPError("https://huggingface.co/private?secret", 401, "reason", {}, None)
        with patch.object(net.client, "open", side_effect=err), self.assertRaises(ValueError) as actual:
            self.get()
        self.assertNotIn("secret", str(actual.exception))
        self.assertIn("401", str(actual.exception))

    def test_refuses_linked_partial(self):
        victim = self.path.parent / "unrelated"
        victim.write_bytes(b"keep")
        self.path.symlink_to(victim)
        with (
            patch.object(net, "open_public", return_value=Response(self.data)),
            self.assertRaises(ValueError),
        ):
            self.get()
        self.assertEqual(victim.read_bytes(), b"keep")
