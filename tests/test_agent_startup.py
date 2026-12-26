"""Opt-in login settings and isolated login dry runs. Never use a live LaunchAgents directory."""

import argparse
import json
import os
import plistlib
import stat
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

from app import agent_startup as startup


class StartupTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.folder = Path(temp.name).resolve()
        self.path = self.folder / "Library" / "LaunchAgents" / (startup.LABEL + ".plist")
        data = self.folder / "My Studio"
        studio = data / "workspace"
        actors = data / "台词"
        for root, mark in ((studio, "a"), (actors, "b")):
            for part in ("library", "projects", "runtime/agents"):
                (root / part).mkdir(parents=True)
            (root / "workspace.json").write_text(
                json.dumps({"id": mark * 20, "app": "SoundBench", "schema": 1})
            )
        self.linked = studio / "runtime/agents/libraries.json"
        self.linked.write_text(
            json.dumps(
                {
                    "c" * 20: dict(path=str(actors), port=29401, workspace="b" * 20),
                    "d" * 20: dict(path=str(self.folder / "read-only"), port=None),
                }
            )
        )
        tls = studio / "runtime/agents/tls"
        (tls / "192.168.4.23").mkdir(parents=True)
        self.cert = tls / "192.168.4.23/server.crt"
        self.cert.write_bytes(b"public")
        (self.cert.parent / "server.key").write_bytes(b"private-marker")
        (tls / "discovery.json").write_text(json.dumps(dict(identity_host="192.168.4.23")))
        (data / "models").mkdir()
        self.data = data
        self.studio = studio
        self.info = dict(active=True, tls=True, discovery=True, host="192.168.4.23", port=29300)
        self.request = Mock(return_value=self.info)
        for mocked in (
            patch.dict(os.environ, {"HOME": str(self.folder)}),
            patch.object(startup, "_path", return_value=self.path),
            patch.object(startup.sys, "platform", "darwin"),
            patch.object(startup, "DATA", data),
            patch.object(startup, "HOME", studio),
            patch.object(startup, "MODELS", data / "models"),
            patch.object(startup, "PORT", 29301),
            patch.object(startup, "runtime", return_value=sys.executable),
            patch.object(startup, "_interface", return_value="en1"),
            patch.object(startup, "_network", return_value=("192.168.4.23", "192.168.4.0/24")),
        ):
            mocked.start()
            self.addCleanup(mocked.stop)

    def action(self, what):
        parser = argparse.ArgumentParser()
        startup.register(parser.add_subparsers(dest="operation"))
        args = parser.parse_args(["autostart", what])
        return startup.run(args, self.request)

    def test_login_explicit_only_and_reversible(self):
        self.assertFalse(self.action("status")["enabled"])
        self.assertFalse(self.path.exists())
        for option in ("active", "tls", "discovery"):
            with patch.dict(self.info, {option: False}), self.assertRaises(ValueError):
                self.action("enable")
            self.assertFalse(self.path.exists())
        with patch.dict(os.environ, {"SOUNDBENCH_TOKEN": "hidden-marker"}):
            self.assertTrue(self.action("enable")["enabled"])
        body = self.path.read_bytes()
        plist = plistlib.loads(body)
        self.assertEqual(stat.S_IMODE(self.path.stat().st_mode), 0o600)
        self.assertEqual(plist["Label"], startup.LABEL)
        self.assertTrue(plist["RunAtLoad"])
        self.assertFalse(plist.get("KeepAlive"))
        self.assertNotIn(b"private-marker", body)
        self.assertNotIn(b"hidden-marker", body)
        self.assertEqual(plist["EnvironmentVariables"]["SOUNDBENCH_MODELS"], str(self.data / "models"))
        if Path("/usr/bin/plutil").exists():
            subprocess.run(
                ["/usr/bin/plutil", "-lint", str(self.path)], check=True, capture_output=True
            )
        self.assertTrue(self.action("enable")["enabled"])
        self.assertEqual(self.path.read_bytes(), body)
        self.assertFalse(self.action("disable")["enabled"])
        self.assertFalse(self.path.exists())
        self.assertFalse(self.action("disable")["enabled"])

    @unittest.skipUnless(sys.platform == "darwin", "macOS login program")
    def test_login_program_uses_installed_paths_with_spaces(self):
        # Launch only a dummy entry point in an isolated fixture. Do not contact launchd.
        checkout = self.folder / "Local checkout"
        app = checkout / "app"
        app.mkdir(parents=True)
        (app / "__init__.py").touch()
        (app / "agent_startup.py").write_text(
            "import os\nassert 'SOUNDBENCH_TOKEN' not in os.environ\n"
            "print(os.environ['SOUNDBENCH_HOME'])\n"
        )
        with patch.object(startup, "BASE", checkout):
            self.action("enable")
        plist = plistlib.loads(self.path.read_bytes())
        env = dict(os.environ, **plist["EnvironmentVariables"])
        env["SOUNDBENCH_TOKEN"] = "never-pass-this"
        result = subprocess.run(
            plist["ProgramArguments"],
            env=env,
            cwd=plist["WorkingDirectory"],
            timeout=5,
            capture_output=True,
            text=True,
            check=True,
        )
        self.assertEqual(result.stdout.strip(), str(self.studio))

    def test_network_must_still_match_after_all_local_starts(self):
        self.action("enable")
        with (
            patch.object(startup.subprocess, "run") as run,
            patch.object(startup, "_network", side_effect=[("192.168.4.111", "192.168.4.0/24"), None]),
            self.assertRaises(ValueError),
        ):
            startup.restore()
        self.assertEqual(len(run.call_args_list), 2)
        for call in run.call_args_list:
            self.assertEqual(call.args[0], [str(startup.BASE / "service"), "start"])

    def test_foreign_plist_not_overwritten_or_removed(self):
        self.path.parent.mkdir(parents=True)
        self.path.write_bytes(plistlib.dumps(dict(Label="foreign")))
        for op in ("enable", "disable"):
            with self.assertRaises(ValueError):
                self.action(op)
        target = self.folder / "foreign"
        self.path.rename(target)
        self.path.symlink_to(target)
        with self.assertRaises(ValueError):
            self.action("disable")
        self.assertTrue(self.path.is_symlink())
        self.assertTrue(target.exists())

    def test_restore_validates_identity_network_and_start_order(self):
        self.action("enable")
        with patch.object(startup.subprocess, "run") as run:
            with (
                patch.object(startup, "_network", return_value=("192.168.8.1", "192.168.8.0/24")),
                self.assertRaises(ValueError),
            ):
                startup.restore()
            run.assert_not_called()
            with patch.object(
                startup, "_network", side_effect=[("192.168.4.111", "192.168.4.0/24")] * 2
            ):
                startup.restore()
            self.assertEqual(len(run.call_args_list), 3)
            first, second, third = run.call_args_list
            self.assertEqual(first.kwargs["env"]["SOUNDBENCH_HOME"], str(self.studio))
            self.assertEqual(second.kwargs["env"]["SOUNDBENCH_PORT"], "29401")
            self.assertIn("192.168.4.111", third.args[0])
            self.assertIn("29300", third.args[0])
            self.assertIn("--discovery", third.args[0])
            self.assertIn("--self-signed", third.args[0])
            run.reset_mock()
            self.cert.write_bytes(b"changed")
            with self.assertRaises(ValueError):
                startup.restore()
            run.assert_not_called()
            self.cert.write_bytes(b"public")
            self.linked.write_text("{}")
            with self.assertRaises(ValueError):
                startup.restore()
            run.assert_not_called()
            self.action("disable")
            with self.assertRaises(ValueError):
                startup.restore()
            run.assert_not_called()

    def test_network_mask(self):
        with (
            patch.object(startup, "_network", self.real_network),
            patch.object(startup, "address", return_value="192.168.4.23"),
            patch.object(
                startup.subprocess,
                "run",
                return_value=SimpleNamespace(
                    stdout=" inet 192.168.4.23 netmask 0xffffff00 broadcast 192.168.4.255\n"
                ),
            ),
        ):
            self.assertEqual(startup._network("en1"), ("192.168.4.23", "192.168.4.0/24"))

    real_network = staticmethod(startup._network)
