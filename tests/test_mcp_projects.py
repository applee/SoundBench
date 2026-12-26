"""No model or game repository required. Only writes to an isolated client and game."""

import argparse
import hashlib
import io
import json
import os
import subprocess
import sys
import tempfile
import unittest
import wave
import zipfile
from contextlib import redirect_stdout
from pathlib import Path
from unittest.mock import patch

import soundbench_projects as p

A, B, C, LIB, JOB = [x * 20 for x in "abcde"]


def digest(data):
    return hashlib.sha256(data).hexdigest()


def audio(i):
    buf = io.BytesIO()
    with wave.open(buf, "wb") as w:
        w.setparams((1, 2, 24000, 0, "NONE", ""))
        w.writeframes(bytes([i, 0]) * 2400)
    return buf.getvalue()


class Fake:
    def __init__(self, folder):
        self.config = folder / "soundbench.json"
        self.calls = []
        self.projects = ["Game"]
        self.data = {k: audio(n) for n, k in enumerate([A, B, C], 1)}
        self.status = "queued"
        self.corrupt = False
        self.unsafe_zip = False
        self.expire = False

    def asset(self, k):
        record = {
            "id": k,
            "title": "../untrusted/title",
            "sha256": digest(self.data[k]),
            "model": "test-model",
            "seed": 1024,
            "prompt": "金属撞击",
            "sample_rate": 24000,
            "task": {A: "sfx", B: "music", C: "narration"}[k],
        }
        if k == C:
            record["segments"] = [{"start_frame": 0, "end_frame": 2400, "text": "前军出阵"}]
        return record

    def bundle(self, ids):
        stream = io.BytesIO()
        rows = []
        with zipfile.ZipFile(stream, "w") as archive:
            for uid in ids:
                fn = "audio/" + uid + ".wav"
                r = dict(id=uid, file=fn, sha256=digest(self.data[uid]))
                archive.writestr(fn, self.data[uid])
                if uid == C:
                    r["subtitles"] = "subtitles/" + uid + ".srt"
                    archive.writestr(r["subtitles"], "1\n00:00:00,000 --> 00:00:00,100\n前军出阵\n\n")
                rows.append(r)
            archive.writestr("manifest.json", json.dumps(dict(schema=1, project="Game", items=rows)))
            if self.unsafe_zip:
                archive.writestr("../outside.wav", b"invalid")
        return stream.getvalue()

    def fetch(self, uid, expected, target):
        if self.expire:
            self.expire = False
            raise ValueError("HTTP 404")
        target.write_bytes(self.raw if not self.corrupt else b"fake")
        return dict(file=str(target), sha256=expected, bytes=len(self.raw))

    def rpc(self, method, params):
        assert method == "tools/call"
        name, a = params["name"].removeprefix("soundbench_"), params["arguments"]
        self.calls.append((name, a.copy()))
        if name == "list_projects":
            d = dict(
                projects=self.projects,
                scope="studio",
                workspaces=[dict(id=LIB, writable=True, available=True, projects=["Game"])],
            )
        elif name == "create_project":
            self.projects.append(a["project"])
            d = dict(created=True, project=a["project"])
        elif name == "search_assets":
            d = dict(total=1, items=[self.asset(A)])
        elif name == "search_library":
            d = dict(items=[dict(self.asset(C), project="Game 2", library=LIB)])
        elif name == "get_job":
            d = dict(id=JOB, status=self.status, ids=[B] if self.status == "done" else [])
        elif name == "get_asset":
            d = self.asset(a["id"])
        elif name.startswith("download_"):
            ids = a["ids"] if "ids" in a else [a["id"]]
            pack = name == "download_bundle" or len(ids) > 1
            self.raw = self.bundle(ids) if pack else self.data[ids[0]]
            d = dict(download_id="f" * 20, sha256=digest(self.raw), bytes=len(self.raw))
        else:
            raise AssertionError(name)
        return dict(structuredContent=d)


class BindingTests(unittest.TestCase):
    def setUp(self):
        scratch = tempfile.TemporaryDirectory()
        self.addCleanup(scratch.cleanup)
        base = Path(scratch.name).resolve()
        self.client_dir = base / "client"
        self.client_dir.mkdir(mode=0o700)
        self.game = base / "MyGame"
        self.game.mkdir()
        self.client = Fake(self.client_dir)
        self.parser = argparse.ArgumentParser()
        p.register(self.parser.add_subparsers(dest="action", required=True))

    def cli(self, *params):
        out = io.StringIO()
        with redirect_stdout(out):
            p.run(self.client, self.parser.parse_args(list(params)))
        return json.loads(out.getvalue())

    def bind(self, *options):
        return self.cli("bind", str(self.game), "--project", "Game", *options)

    def tool(self, task, fail=False, **args):
        msg = dict(
            id=99,
            jsonrpc="2.0",
            method="tools/call",
            params=dict(name="soundbench_local_" + task, arguments=args),
        )
        reply = p.call(self.client, msg)
        self.assertEqual(reply["id"], 99)
        self.assertEqual(reply["result"].get("isError", False), fail, reply)
        if fail:
            return reply["result"]["content"][0]["text"]
        return reply["result"]["structuredContent"]

    def test_bound_repo_and_second_machine(self):
        self.bind("--sfx", "Game Assets/音效")
        public = json.loads((self.game / ".soundbench.json").read_text())
        self.assertEqual(set(public), {"project", "workspace", "output"})
        self.assertEqual(public["output"]["sfx"], "Game Assets/音效")
        self.assertNotIn(str(self.game), json.dumps(public))
        self.bind("--sfx", "Game Assets/音效")
        self.assertEqual(len(self.tool("bindings")["bindings"]), 1)
        self.tool("search", binding="MyGame", q="blade")
        self.assertEqual(self.client.calls[-1][1]["project"], "Game")
        second = self.game.parent / "second"
        second.mkdir()
        self.client = Fake(second)
        self.assertEqual(self.tool("bindings")["bindings"], [])
        self.cli("bind", str(self.game), "--name", "new")
        self.assertEqual(self.tool("bindings")["bindings"][0]["binding"], "new")
        self.cli("unbind", "new")
        self.tool("search", binding="new", fail=True)

    def test_stale_mapping_disabled_until_reapproved(self):
        self.bind()
        file = self.game / ".soundbench.json"
        conf = json.loads(file.read_text())
        conf["output"]["sfx"] = "other"
        file.write_text(json.dumps(conf))
        self.assertFalse(self.tool("bindings")["bindings"][0]["enabled"])
        self.tool("pull", binding="MyGame", id=A, fail=True)
        self.assertFalse((self.game / "other").exists())
        self.cli("bind", str(self.game))
        self.assertTrue(self.tool("bindings")["bindings"][0]["enabled"])
        self.tool("pull", binding="MyGame", id=A)
        self.assertTrue(list((self.game / "other").glob("*.wav")))

    def test_commands_never_create_without_explicit_request(self):
        with self.assertRaises(ValueError):
            self.cli("bind", str(self.game), "--project", "New")
        self.assertFalse((self.game / ".soundbench.json").exists())
        self.cli("bind", str(self.game), "--project", "New", "--create")
        self.assertIn("New", self.client.projects)
        with self.assertRaises(ValueError):
            self.cli("bind", str(self.game), "--project", "Game")
        self.assertEqual(len([x for x in self.client.calls if x[0] == "create_project"]), 1)

    def test_versions_restore_and_integrity(self):
        self.bind("--sfx", "sounds")

        def pull(k):
            return self.tool("pull", binding="MyGame", id=k, name="hit")

        one = pull(A)
        self.assertEqual(one["version"], 1)
        self.assertTrue(pull(A)["reused"])
        two = pull(C)
        self.assertEqual(two["version"], 2)
        self.assertEqual(len(self.tool("history", binding="MyGame", name="hit")["versions"]), 2)
        restored = self.tool("restore", binding="MyGame", name="hit", version=1)
        self.assertEqual(restored["version"], 3)
        for row, k in [(one, A), (two, C), (restored, A)]:
            self.assertEqual((self.game / row["file"]).read_bytes(), self.client.data[k])
            side = json.loads((self.game / row["record"]).read_text())
            self.assertEqual(side["assets"][0]["seed"], 1024)
            self.assertEqual(side["assets"][0]["sha256"], digest(self.client.data[k]))
            self.assertNotIn(str(self.game), json.dumps(side))
        (self.game / two["file"]).write_bytes(b"local edit")
        self.tool("restore", binding="MyGame", name="hit", version=2, fail=True)
        self.assertEqual((self.game / two["file"]).read_bytes(), b"local edit")

    def test_job_wait_and_refresh_ticket(self):
        self.bind("--music", "BGM", "--workspace", LIB)
        r = self.tool("pull", binding="MyGame", job=JOB, wait_seconds=0)
        self.assertEqual(r["status"], "queued")
        self.assertEqual(self.client.calls[-1][1]["workspace"], LIB)
        self.client.status = "done"
        self.client.expire = True
        r = self.tool("pull", binding="MyGame", job=JOB)
        self.assertTrue(r["file"].startswith("BGM/"))
        self.assertEqual((self.game / r["file"]).read_bytes(), self.client.data[B])
        self.assertEqual(sum(name == "download_asset" for name, _ in self.client.calls), 2)

    def test_cross_library_reuse_and_subtitles(self):
        self.bind("--voice", "dialogue")
        r = self.tool("pull", binding="MyGame", id=C, library=LIB)
        self.assertTrue(r["file"].startswith("dialogue/"))
        self.assertIn("前军出阵", (self.game / r["subtitles"]).read_text())
        side = json.loads((self.game / r["record"]).read_text())
        self.assertEqual(side["assets"][0]["project"], "Game 2")
        self.assertEqual(side["assets"][0]["library"], LIB)
        self.assertTrue(any(name == "download_library" for name, _ in self.client.calls))

    def test_verified_zip_and_unexpected_archive_entry(self):
        self.bind()
        r = self.tool("pull", binding="MyGame", ids=[C, A])
        with zipfile.ZipFile(self.game / r["file"]) as z:
            self.assertTrue(z.read("subtitles/" + C + ".srt"))
        self.client.unsafe_zip = True
        self.tool("pull", binding="MyGame", ids=[A, B], fail=True)
        self.assertFalse((self.game / "outside.wav").exists())

    def test_never_trust_path_or_repo_credentials(self):
        for dest in [
            "../other",
            "/tmp",
            "C:/Windows",
            r"D:\media",
            "a//b",
            "a/.git",
            "a/.",
            "c:nul",
            "NUL",
            "a/COM1.txt",
            "a/ ",
        ]:
            with self.subTest(dest=dest), self.assertRaises(ValueError):
                self.bind("--sfx", dest)
        (self.game / ".soundbench.json").write_text(
            json.dumps(
                dict(
                    project="Game",
                    workspace="current",
                    output=dict(sfx="s", music="m", voice="v"),
                    token="x",
                )
            )
        )
        with self.assertRaises(ValueError):
            self.cli("bind", str(self.game))

    def test_repeated_ticket_not_needed_after_success(self):
        self.bind()
        one = self.tool("pull", binding="MyGame", ids=[A, C])
        self.client.corrupt = True
        second = self.tool("pull", binding="MyGame", ids=[A, C])
        self.assertTrue(second["reused"])
        self.assertEqual(one["file"], second["file"])
        self.assertEqual(sum(t == "download_bundle" for t, _ in self.client.calls), 1)

    def test_update_location_does_not_target_old_files(self):
        self.bind("--music", "first")
        one = self.tool("pull", binding="MyGame", id=B)
        conf = self.game / ".soundbench.json"
        doc = json.loads(conf.read_text())
        doc["output"]["music"] = "second"
        conf.write_text(json.dumps(doc))
        self.cli("bind", str(self.game))
        two = self.tool("pull", binding="MyGame", id=B)
        self.assertTrue(two["file"].startswith("second/"))
        self.assertEqual((self.game / one["file"]).read_bytes(), (self.game / two["file"]).read_bytes())

    def test_unbind_while_downloading_stops_publication(self):
        self.bind()
        fetch = self.client.fetch

        def unbind(*args):
            self.cli("unbind", "MyGame")
            return fetch(*args)

        self.client.fetch = unbind
        self.tool("pull", binding="MyGame", id=A, fail=True)
        self.assertFalse(list(self.game.rglob("*.wav")))

    def test_interrupted_index_save_leaves_old_versions_usable(self):
        self.bind()
        key = dict(binding="MyGame", name="impact")
        first = self.tool("pull", id=A, **key)
        journal = p.receipt_dir(self.client, p.lookup(self.client, "MyGame"), key["name"])
        fsync = os.fsync

        def fail_private_write(fd):
            if any(os.path.samestat(os.fstat(fd), f.stat()) for f in self.client_dir.rglob("*")):
                raise OSError("disk full")
            fsync(fd)

        with patch.object(os, "fsync", side_effect=fail_private_write):
            self.tool("pull", fail=True, id=C, **key)
        self.assertEqual(sorted(f.name for f in journal.iterdir()), ["0000000001.json"])
        self.assertFalse(list(self.game.rglob("*-v002.*")))
        self.assertEqual(self.tool("history", **key)["versions"][0]["ids"], [A])
        self.assertEqual(self.tool("restore", version=1, **key)["file"], first["file"])
        self.assertEqual(self.tool("pull", id=C, **key)["version"], 2)

    def test_missing_index_number_does_not_shift_restore_target(self):
        self.bind()
        key = dict(binding="MyGame", name="impact")
        self.tool("pull", id=A, **key)
        self.tool("pull", id=C, **key)
        journal = p.receipt_dir(self.client, p.lookup(self.client, "MyGame"), key["name"])
        (journal / "0000000001.json").unlink()
        self.tool("restore", fail=True, version=1, **key)
        self.assertEqual(self.tool("restore", version=2, **key)["ids"], [C])
        self.assertEqual(self.tool("pull", id=A, **key)["version"], 3)

    def test_retrieve_missing_delivery_but_keep_partial_files(self):
        self.bind()
        key = dict(binding="MyGame", name="impact")
        first = self.tool("pull", id=C, **key)
        folder = (self.game / first["file"]).parent
        (self.game / first["file"]).unlink()
        self.assertIn("部分", self.tool("pull", fail=True, id=C, **key))
        self.assertIn("前军出阵", (self.game / first["subtitles"]).read_text())
        self.assertEqual(sum(t == "download_asset" for t, _ in self.client.calls), 1)
        (self.game / first["subtitles"]).unlink()
        (self.game / first["record"]).unlink()
        folder.rmdir()
        next_file = self.tool("pull", id=C, **key)
        self.assertFalse(next_file["reused"])
        self.assertEqual(next_file["version"], 2)
        self.assertEqual((self.game / next_file["file"]).read_bytes(), self.client.data[C])
        self.assertIn("前军出阵", (self.game / next_file["subtitles"]).read_text())
        self.assertEqual(sum(t == "download_asset" for t, _ in self.client.calls), 2)
        self.assertEqual([r["version"] for r in self.tool("history", **key)["versions"]], [1, 2])
        self.tool("restore", version=1, fail=True, **key)

    def test_collision_and_corrupt_delivery(self):
        self.bind("--sfx", "sounds")
        folder = self.game / "sounds"
        folder.mkdir(exist_ok=True)
        original = folder / "hit.wav"
        original.write_bytes(b"original")
        self.tool("pull", binding="MyGame", id=A, name="hit", fail=True)
        self.assertEqual(original.read_bytes(), b"original")
        self.client.corrupt = True
        self.tool("pull", binding="MyGame", id=A, name="other", fail=True)
        self.assertEqual(list(folder.iterdir()), [original])
        self.tool("pull", binding="MyGame", id=A, name="../other", fail=True)
        self.tool("pull", binding="MyGame", id=A, path="/outside", fail=True)

    @unittest.skipIf(os.name == "nt", "POSIX symlinks")
    def test_destination_replaced_by_symlink(self):
        self.bind("--sfx", "game/audio")
        outside = self.game.parent / "outside"
        outside.mkdir()
        (self.game / "game").symlink_to(outside)
        self.tool("pull", binding="MyGame", id=A, fail=True)
        self.assertFalse(list(outside.iterdir()))
        self.assertFalse(self.tool("bindings")["bindings"][0]["enabled"])

    def test_local_catalog(self):
        reply = dict(
            jsonrpc="2.0",
            id=2,
            result={"tools": [{"name": "remote"}, {"name": "soundbench_local_read"}]},
        )
        reply = p.augment(self.client, reply)
        self.assertEqual(len(reply["result"]["tools"]), 6)
        self.assertNotIn("soundbench_local_read", [x["name"] for x in reply["result"]["tools"]])
        self.tool("read", fail=True)
        self.tool("pull", binding="missing", id=A, fail=True)

    def test_failed_publication_does_not_orphan_media(self):
        self.bind("--voice", "Voice")
        folder = self.game / "Voice"
        folder.mkdir(exist_ok=True)
        subtitle = folder / "line.srt"
        subtitle.write_text("original")
        self.tool("pull", binding="MyGame", id=C, name="line", fail=True)
        self.assertEqual(list(folder.iterdir()), [subtitle])
        self.assertEqual(subtitle.read_text(), "original")
        self.assertEqual(self.tool("history", binding="MyGame", name="line")["versions"], [])

    def test_unbind_and_idempotent_rebind_keep_records(self):
        self.bind()
        self.tool("pull", binding="MyGame", id=A, name="line")
        self.cli("unbind", "MyGame")
        self.tool("history", binding="MyGame", name="line", fail=True)
        self.bind()
        self.assertTrue(self.tool("pull", binding="MyGame", id=A, name="line")["reused"])
        self.assertEqual(len(self.tool("history", binding="MyGame", name="line")["versions"]), 1)


@unittest.skipUnless(os.environ.get("SOUNDBENCH_MCP_PYTHON"), "optional MCP environment")
class TransportTests(unittest.TestCase):
    def test_stdio_cli_binding_and_verified_local_pull(self):
        from tests import test_service

        host = test_service.ServiceTests()
        self.addCleanup(host.doCleanups)
        host.setUp()
        item = host.add("鼓点", prompt="war drum", seed=120)
        second = host.add("风声", project="电影")
        client = host.base / "client"
        game = host.base / "Demo"
        client.mkdir()
        game.mkdir()
        host.cli(
            "mcp", "issue", "--name", "测试", "--scope", "studio", "--out", "client/soundbench.token"
        )
        server = host.cli("mcp", "start", "--port", str(test_service.free_port()))
        config = client / "soundbench.json"
        config.write_text(json.dumps(dict(url=server["url"])))

        def run(*args, requests=None):
            data = "\n".join(
                json.dumps(dict(jsonrpc="2.0", id=n, method=method, params=options))
                for n, (method, options) in enumerate(requests or [], 1)
            )
            result = subprocess.run(
                [
                    sys.executable,
                    str(test_service.BASE / "soundbench_client.py"),
                    "--config",
                    str(config),
                    *args,
                ],
                cwd=game,
                env=host.env,
                timeout=25,
                input=data,
                capture_output=True,
                text=True,
            )
            self.assertEqual(result.returncode, 0, result.stderr[:200])
            self.assertNotIn("sb_", result.stdout + result.stderr)
            return [json.loads(line) for line in result.stdout.splitlines()]

        (bound,) = run("bind", ".", "--project", "剧场")
        self.assertEqual(bound["binding"], "Demo")

        def invoke(tool, **args):
            return "tools/call", dict(name=p.PREFIX + tool, arguments=dict(binding="Demo", **args))

        rows = run(
            "stdio",
            requests=[
                (
                    "initialize",
                    dict(
                        protocolVersion="2025-11-25",
                        capabilities={},
                        clientInfo=dict(name="test", version="1"),
                    ),
                ),
                ("tools/list", {}),
                invoke("bindings"),
                invoke("search", q="鼓点"),
                invoke("pull", id=item["id"]),
                invoke("pull", id=second["id"]),
                invoke("pull", library="current", id=second["id"]),
                invoke("pull", id=item["id"], name="pack", bundle=True),
            ],
        )
        self.assertEqual(len(rows), 8)
        self.assertEqual([r["id"] for r in rows], list(range(1, 9)))
        self.assertTrue(any(t["name"] == p.PREFIX + "pull" for t in rows[1]["result"]["tools"]))
        binding = rows[2]["result"]["structuredContent"]["bindings"][0]
        self.assertTrue(binding["enabled"] and binding["cwd_match"])
        self.assertEqual(rows[3]["result"]["structuredContent"]["items"][0]["id"], item["id"])
        self.assertTrue(rows[5]["result"]["isError"])
        for index in (4, 6):
            row = rows[index]["result"]["structuredContent"]
            self.assertEqual((game / row["file"]).read_bytes(), host.wav.read_bytes())
        row = rows[7]["result"]["structuredContent"]
        with zipfile.ZipFile(game / row["file"]) as z:
            self.assertEqual(z.read("audio/" + item["id"] + ".wav"), host.wav.read_bytes())
