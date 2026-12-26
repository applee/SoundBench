import contextlib
import io
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import soundbench_client as app


class SetupTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.settings = self.root / "soundbench.json"
        self.settings.write_text(json.dumps(dict(url="http://127.0.0.1:8897/mcp")))
        self.client = app.Client(self.settings)
        self.token = "sb_" + "4" * 20 + "_" + "x" * 43

    def test_pairing_has_no_bearer_and_no_console_secrets(self):
        leak = io.StringIO()

        def reply(msg):
            if msg["action"] == "begin":
                return dict(code="ABCD-WXYZ", secret="private-polling", expires=2000000000)
            self.assertEqual(msg, dict(action="poll", secret="private-polling"))
            return dict(state="approved", token=self.token)

        with (
            contextlib.redirect_stdout(leak),
            contextlib.redirect_stderr(leak),
            patch.object(self.client, "pair_request", side_effect=reply),
            patch("time.sleep"),
        ):
            self.client.pair("测试机")
        self.assertEqual(self.client.token(), self.token)
        self.assertNotIn(self.token, leak.getvalue())
        self.assertNotIn("private-polling", leak.getvalue())
        self.assertIn("ABCD-WXYZ", leak.getvalue())
        if os.name == "posix":
            self.assertEqual(self.client.key.stat().st_mode & 0o777, 0o600)

    def test_cancel_keeps_old_device(self):
        self.client.key.write_text(self.token)
        self.client.key.chmod(0o600)
        with (
            patch.object(
                self.client,
                "pair_request",
                side_effect=[
                    dict(code="ABCD-WXYZ", secret="poll", expires=2000000000),
                    dict(state="denied"),
                ],
            ),
            patch("time.sleep"),
            contextlib.redirect_stderr(io.StringIO()),
        ):
            with self.assertRaises(ValueError):
                self.client.pair("旧电脑", renew=True)
        self.assertEqual(self.client.token(), self.token)

    def test_other_mcp_registration_rejected(self):
        from soundbench_install import check_registration

        with self.assertRaises(ValueError):
            check_registration(
                dict(enabled=True, transport=dict(type="stdio", command="other", args=[])),
                self.root,
                False,
            )
        with self.assertRaises(ValueError):
            check_registration(
                dict(enabled=True, transport=dict(type="streamable_http")), self.root, True
            )

    def test_no_install_over_other_host(self):
        from soundbench_install import stage

        dest = self.root / "approved"
        stage(self.settings, dest)
        self.settings.write_text(json.dumps(dict(url="http://127.0.0.1:9998/mcp")))
        with self.assertRaises(ValueError):
            stage(self.settings, dest)
        self.assertEqual(
            json.loads((dest / "soundbench.json").read_text())["url"], "http://127.0.0.1:8897/mcp"
        )

    def test_no_implicit_token_during_pair(self):
        def respond(*args, **kw):
            self.assertNotIn("Authorization", kw["headers"])
            self.assertEqual(args[:2], ("POST", "/pair"))

        with (
            patch("http.client.HTTPConnection.request", side_effect=respond),
            patch("http.client.HTTPConnection.getresponse") as resp,
        ):
            resp.return_value.status = 403
            with self.assertRaisesRegex(ValueError, "配对"):
                self.client.pair_request(dict(action="begin", label="new"))

    def test_pinned_kit_rejects_http_or_environment_url(self):
        (self.root / "soundbench.crt").write_text("placeholder")
        with patch.dict(os.environ, SOUNDBENCH_URL="http://127.0.0.1:1234/mcp"):
            for url in ["http://127.0.0.1:8897/mcp", ""]:
                self.settings.write_text(json.dumps(dict(url=url, certificate="soundbench.crt")))
                with self.assertRaises(ValueError):
                    app.Client(self.settings)
                with self.assertRaises(ValueError):
                    app.installer.identity(self.settings)

    def test_shared_host_never_implicitly_switches_device(self):
        service = app.installer
        with (
            patch.object(service, "clients_root", return_value=self.root / "clients"),
            patch.dict(os.environ, SOUNDBENCH_TOKEN=self.token),
        ):
            a = service.stage(self.settings, service.folder("soundbench"))
            self.assertEqual(service.select_profile(self.settings), a)
            b = service.stage(self.settings, service.folder("Review"))
            with self.assertRaisesRegex(ValueError, "--profile"):
                service.select_profile(self.settings)
            self.assertEqual(service.select_profile(b), b)
            with self.assertRaisesRegex(ValueError, "凭据"):
                app.Client(b).token()
            with self.assertRaisesRegex(ValueError, "大小写"):
                service.folder("review")
            with patch.object(service, "cli", return_value='[{"name":"Review"}]'):
                with self.assertRaisesRegex(ValueError, "大小写"):
                    service.registered("review")

    def test_reinstall_and_uninstall_preserve_credentials_and_custom_files(self):
        service = app.installer
        dest = self.root / "clients" / "work"
        with (
            patch.object(service, "clients_root", return_value=dest.parent),
            patch.object(service, "registered", return_value=None),
            contextlib.redirect_stdout(io.StringIO()),
        ):
            service.stage(self.settings, dest)
            private = dest / "soundbench.token"
            private.write_text(self.token)
            service.stage(self.settings, dest)
            service.uninstall("work")
            self.assertFalse((dest / service.PROGRAMS[0]).exists())
            self.assertEqual(private.read_text(), self.token)
            service.stage(self.settings, dest)
            self.assertTrue((dest / service.PROGRAMS[0]).is_file())
            (dest / "soundbench.json").write_bytes(self.settings.read_bytes())
            with self.assertRaises(ValueError):
                service.uninstall("work")
            with self.assertRaises(ValueError):
                service.stage(self.settings, dest)
            self.assertTrue((dest / service.PROGRAMS[0]).is_file())
