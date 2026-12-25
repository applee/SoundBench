"""Service and CLI smoke tests. No user data, network services, Metal or installed models."""

import contextlib
import hashlib
import http.client
import json
import os
import socket
import subprocess
import sys
from pathlib import Path

from tests.test_catalog import WorkspaceTest

BASE = Path(__file__).resolve().parents[1]


def free_port():
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


class ServiceTests(WorkspaceTest):
    def setUp(self):
        super().setUp()
        self.port = free_port()
        self.env = {
            **os.environ,
            "SOUNDBENCH_DATA": str(self.base),
            "SOUNDBENCH_PYTHON": sys.executable,
            "SOUNDBENCH_PORT": str(self.port),
            "SOUNDBENCH_HOME": str(self.root),
            "SOUNDBENCH_MODELS": str(self.base / "none"),
        }
        self.addCleanup(self.stop)

    def command(self, name, *args, ok=True, env=None):
        proc = subprocess.run(
            ["/bin/bash", str(BASE / name), *args],
            cwd=self.base,
            text=True,
            capture_output=True,
            timeout=25,
            env=env or self.env,
        )
        if ok:
            self.assertEqual(proc.returncode, 0, msg=proc.stderr[:350] + proc.stdout[:350])
        else:
            self.assertNotEqual(proc.returncode, 0)
        return proc.stdout

    def stop(self):
        if (BASE / "service").is_file():
            self.command("service", "stop")

    def cli(self, *args):
        return json.loads(self.command("soundbench", *args))

    def get(self, path, *, post=None, status=200, headers=None):
        with contextlib.closing(http.client.HTTPConnection("127.0.0.1", self.port, timeout=5)) as conn:
            opts = (
                {"Content-Type": "application/json", "X-SoundBench": "1"}
                if headers is None
                else headers
            )
            conn.request(
                "GET" if post is None else "POST",
                "/api/" + path,
                None if post is None else json.dumps(post),
                opts,
            )
            r = conn.getresponse()
            raw = r.read()
            self.assertEqual(r.status, status, msg=raw[:140])
            return json.loads(raw) if "json" in r.getheader("Content-Type", "") else raw

    def test_offline_cast_batch_and_reference_audio(self):
        import wave

        with wave.open(str(self.wav), "wb") as w:
            w.setparams((1, 2, 24000, 0, "NONE", ""))
            w.writeframes(b"\x00\x1f\x00\xe1" * 48000)
        item = self.add("合成样声", project="Demo")
        entry = (
            "voice",
            "reference",
            "--label",
            "音色 A",
            "--item",
            item["id"],
            "--project",
            "Demo",
            "--rights",
            "自制测试音",
            "请小心路滑。",
        )
        self.command("soundbench", *entry, ok=False)
        ref = self.cli(*entry, "--consent")
        path = "voices/reference/" + ref["id"] + "?project=Demo"
        self.assertEqual(self.get(path)[:4], b"RIFF")
        self.get(path.replace("Demo", "B"), status=400)
        actor = self.cli(
            "voice", "save", "--project", "Demo", "--name", "访客", "--reference", ref["id"]
        )
        self.assertEqual(actor["reference"]["id"], ref["id"])
        p = self.base / "test.csv"
        p.write_text("编号,角色,台词\nhello,访客,好久不见。", encoding="utf-8-sig")
        args = ("voice", "batch", p.name, "--project", "Demo")
        plan = self.cli(*args)
        self.assertEqual(plan["rows"][0]["profile"], actor["id"])
        self.assertFalse(plan["ready"])
        self.assertTrue(plan["missing"])
        self.command("soundbench", *args, "--apply", "bogus", ok=False)
        self.assertEqual(self.cli("voice", "batches", "--project", "Demo"), [])
        self.assertEqual(self.get("jobs"), [])
        self.command(
            "soundbench",
            "voice",
            "design",
            "一句话。",
            "--project",
            "Demo",
            "--label",
            "甲",
            "--style",
            "温柔",
            ok=False,
        )
        self.assertEqual(len(self.cli("voice", "list", "--project", "Demo")["references"]), 1)

    def test_speech_authoring_does_not_require_model_download(self):
        bank = self.cli("voice", "list", "--project", "甲")
        self.assertEqual(bank["profiles"], [])
        self.assertFalse(bank["model"]["available"])
        v = self.cli(
            "voice",
            "save",
            "--project",
            "甲",
            "--name",
            "报幕",
            "--speaker",
            "serena",
            "--reading",
            "行长=航掌",
        )
        script = ("行长来了。", "--profile", v["id"], "--project", "甲", "--task", "narration")
        plan = self.cli("voice", "plan", *script)
        self.assertEqual(plan["caption"], "航掌来了。")
        directed = self.cli("voice", "plan", *script, "--pronunciation", "行#1=xing2;长=chang2")
        self.assertEqual(directed["caption"], "型常来了。")
        self.assertEqual(directed["prompt"], "行长来了。")
        self.get(
            "voices/rehearse", post=dict(project="甲", profile=v["id"], emotion="激昂"), status=400
        )
        self.get("voices/assess", post=dict(project="甲", item="f" * 20), status=400)
        self.assertEqual(plan["speech"]["scene"], "旁白")
        self.command("soundbench", "generate", *script, ok=False)
        self.get(
            "voices/plan",
            post=dict(project="乙", profile=v["id"], task="voice", prompt="好！"),
            status=400,
        )
        self.get("voices/export", post=dict(id="../fake"), status=400)
        self.assertEqual(self.get("model-manager")["jobs"], [])
        self.assertFalse((self.base / "none").exists())
        self.command("service", "stop")
        self.assertEqual(self.cli("voice", "list", "--project", "甲")["profiles"], [v])
        self.assertEqual(self.get("jobs"), [])

    def test_model_manager_explicit_plans_instance_and_local_paths(self):
        report = self.cli("model", "list")
        self.assertEqual(len(report["models"]), 7)
        self.assertEqual(report["jobs"], [])
        self.assertFalse(any(r["versions"] for r in report["models"]))
        plan = self.cli("model", "download", "small-sfx", "--activate")
        self.assertEqual(plan["download_bytes"], plan["size"])
        self.assertTrue(plan["activate"])
        self.assertFalse((self.base / "none").exists())
        self.assertEqual(self.get("model-manager")["jobs"], [])
        self.command("soundbench", "model", "download", "small-sfx", "--apply", plan["token"], ok=False)
        self.command("soundbench", "model", "install", "small-music", ".", ok=False)
        self.command("soundbench", "model", "test", "medium", ok=False)
        self.command("soundbench", "model", "use", "translation", "original", ok=False)
        self.get("model-manager", post={"action": "check", "model": "medium"}, status=403)
        headers = {
            "X-SoundBench": "1",
            "Content-Type": "application/json",
            "X-SoundBench-Instance": self.get("ping")["instance"],
        }
        for data in [
            dict(action="check", model="unknown"),
            dict(action="start", model="medium"),
            dict(action="pause", id=".."),
            dict(action="storage", path="file:///bad"),
            dict(action="verify", model="medium", slot="../"),
            dict(action="plan", model="medium", mode="offline", source=""),
        ]:
            self.get("model-manager", post=data, headers=headers, status=400)
        self.get("model-manager/sample/..", status=400)
        self.assertFalse(self.get("model-manager")["jobs"])
        other = self.base / "other"
        other.mkdir()
        self.assertEqual(self.cli("model", "storage", "other")["target"], str(other))
        self.assertEqual(self.cli("model", "list")["target"], str(other))
        self.assertEqual(self.cli("model", "storage", "--default")["target"], str(self.base / "none"))
        self.assertEqual(self.cli("jobs"), [])

    def test_local_models_and_music_without_mlx(self):
        inv = self.cli("models", "--verify")
        self.assertFalse(any(m["available"] for m in inv["models"]))
        self.assertEqual(len(inv["models"]), 3)
        self.get(
            "models/default", post={"model": "../../x", "project": "A", "task": "music"}, status=400
        )
        self.get(
            "generate", post={"task": "music", "model": "small-sfx", "prompt": "stars"}, status=400
        )
        self.assertEqual(self.cli("jobs"), [])
        song = self.cli("import", "tone.wav", "--usage", "music", "--project", "A")["id"]
        config = [
            "music",
            song,
            "--project",
            "A",
            "--start",
            ".01",
            "--end",
            ".09",
            "--crossfade-ms",
            "4",
        ]
        plan = self.cli(*config)
        self.assertEqual(plan["loop_frames"], 1280)
        self.assertEqual(self.cli("music-history", song)["exports"], [])
        self.cli(*config, "--save")
        pkg = self.cli("music", song, "--export")
        self.assertEqual(pkg["loop_frames"], 1280)
        raw = self.get(f"music/{song}/{pkg['version']}/loop?project=A")
        preview = self.get(
            "music/preview", post=dict(id=song, project="A", settings=plan["settings"], part="loop")
        )
        self.assertEqual(raw, preview)
        self.assertEqual(len(self.get("peaks/" + song + "?bins=4096")["peaks"]), 4096)
        self.get("peaks/" + song + "?bins=99999999", status=400)
        self.get("music/preview", post=dict(id=song, settings={"start": 1}), status=400)

    def test_production_commands_and_range_playback(self):
        asset = self.add("Floor", "A")["id"]
        mix = self.base / "mix.json"
        mix.write_text(json.dumps({"layers": [{"id": asset}, {"kind": "body", "freq": 130}]}))
        version = self.cli("mix", asset, "mix.json", "--project", "A", "--note", "v1")
        v = version["version"]
        self.assertEqual(self.cli("mixes", asset, "--project", "A")["versions"][0]["version"], v)
        approved = self.cli("select", asset, v, "--project", "A")
        self.assertEqual(approved["selected"], v)
        export = {"project": "A", "items": [{"id": asset, "target": "steps/floor.wav"}]}
        (self.base / "pack.json").write_text(json.dumps(export))
        plan = self.cli("deliver", "pack.json")
        result = self.cli("deliver", "pack.json", "--apply", plan["token"])
        self.assertEqual(
            hashlib.sha256((Path(result["path"]) / "audio/steps/floor.wav").read_bytes()).hexdigest(),
            version["sha256"],
        )
        self.assertEqual(self.cli("deliveries", "--project", "A")[0]["id"], result["id"])
        data = bytes.fromhex("00000018") + b"ftypisom" + bytes(64)
        (self.base / "clip.mp4").write_bytes(data)
        clip = self.cli(
            "review-import",
            "sample",
            "clip.mp4",
            "--project",
            "A",
            "--track",
            "test=tone.wav",
            "--fps",
            "60",
        )
        uid = clip["id"]
        self.assertEqual(self.cli("reviews")[0]["id"], uid)
        self.assertEqual(self.cli("review", uid)["clip"], "sample")
        self.assertEqual(
            self.cli("review-note", uid, "--track", "0", "--time", ".03", "--text", "raise")[
                "note_count"
            ],
            1,
        )
        with contextlib.closing(http.client.HTTPConnection("127.0.0.1", self.port)) as conn:
            conn.request("GET", "/api/reviews/" + uid + "/video", headers={"Range": "bytes=0-11"})
            r = conn.getresponse()
            self.assertEqual(r.status, 206)
            self.assertEqual(r.getheader("Content-Range"), "bytes 0-11/76")
            self.assertEqual(r.read(), data[:12])
        self.get("reviews/" + uid + "/video", status=416, headers={"Range": "bytes=80-"})
        self.get("reviews/" + uid + "/bad", status=400)
        self.assertEqual(self.get("mixes/" + asset + "/" + v + "/wave?project=A")[:4], b"RIFF")

    def test_isolated_offline_pipeline(self):
        self.command("service", "start")
        status = self.get("summary")
        self.assertNotIn("items", status)
        self.assertFalse(status["model"]["available"])
        self.assertEqual(status["facets"]["total"], 0)
        self.assertEqual(self.get("summary?since=" + status["version"]), {"version": status["version"]})
        self.get("generate", post={"prompt": "rain"}, status=400)
        self.assertEqual(self.cli("translate", "刀风"), {"caption": "blade swish"})
        first = self.cli("import", "tone.wav", "--title", "琴弦", "--project", "庭院")
        i = first["id"]
        self.assertEqual(self.get("audio/" + i), self.wav.read_bytes())
        self.assertEqual(self.get("items/" + i)["peaks"][1], 0.0092)
        self.assertNotIn("peaks", self.get("items")["items"][0])
        self.cli("update", i, "--also", "茶馆")
        self.cli(
            "annotate",
            i,
            "--project",
            "茶馆",
            "--collection",
            "乐师",
            "--tag",
            "竖琴",
            "--notes",
            "第一场",
        )
        self.assertEqual(self.cli("show", i, "--project", "茶馆")["notes"], "第一场")
        self.assertEqual(self.cli("search", "竖琴", "--field", "tags", "--project", "茶馆")["total"], 1)
        self.assertEqual(self.cli("search", "第一场", "--project", "庭院")["total"], 0)
        self.get("annotate", post={"id": i, "project": "茶馆", "data": {"edit": {"end": 0.045}}})
        derived = self.cli(
            "import", "tone.wav", "--title", "和弦", "--parent", i, "--ref", "recipe.json"
        )
        self.assertEqual(self.cli("show", i)["outputs"][0]["id"], derived["id"])
        self.assertEqual(self.cli("search", "recipe.json", "--field", "path")["total"], 1)
        self.assertEqual(self.cli("list", "--project", "茶馆")[0]["id"], i)
        self.cli("favorite", i)
        self.assertEqual(self.get("items?favorite=1")["total"], 1)
        self.assertEqual(len(self.get("items?limit=1&offset=1")["items"]), 1)
        self.get("items?limit=100000", status=400)
        self.get("items?at=NaN", status=400)
        self.get("items?field=oops", status=400)
        self.get("items/" + i + "X", status=400)
        self.get("summary", headers={"Host": "test.invalid"}, status=403)
        self.get(
            "update",
            post={"id": i, "title": "x"},
            status=403,
            headers={"Origin": "https://test.invalid"},
        )
        self.get(
            "update",
            post={"id": i, "title": "x"},
            status=403,
            headers={"Content-Type": "application/json"},
        )
        audio = self.get("preview", post={"id": i, "settings": {"end": 0.045}})
        dest = self.cli("export", i, "--project", "茶馆", "--end", ".045")
        self.assertEqual(Path(dest["path"]).read_bytes(), audio)
        self.assertEqual(dest["sha256"], hashlib.sha256(audio).hexdigest())
        self.assertEqual(self.get("state")["history"][0]["item_id"], i)
        self.assertEqual(self.get("summary")["facets"]["total"], 2)
        self.command("soundbench", "reindex", ok=False)
        self.stop()
        self.command("service", "start")
        self.assertEqual(self.cli("show", i, "--project", "茶馆")["edit"]["end"], 0.045)
        self.assertEqual(self.get("file/" + dest["id"]), audio)
        self.assertEqual(self.cli("show", i)["title"], "琴弦")
        self.assertEqual(self.get("audio/" + i), self.wav.read_bytes())

    def test_cli_can_render_saved_project_settings_without_changing_defaults(self):
        item = self.add("同一击", projects=["第二幕"])
        self.studio.annotate(item["id"], "第二幕", {"edit": {"end": 0.05, "gain_db": -3}})
        ref = self.cli("export", item["id"], "--project", "第二幕", "--saved-edit")
        self.assertEqual(ref["settings"]["duration"], 0.05)
        self.assertEqual(ref["settings"]["gain_db"], -3)
        self.assertEqual(ref["edit_project"], "第二幕")
        plain = self.cli("export", item["id"], "--project", "第二幕")
        self.assertEqual(plain["settings"]["duration"], 0.1)
        self.command("soundbench", "export", item["id"], "--project", "剧场", "--saved-edit", ok=False)
        self.assertEqual(len(self.cli("history")), 2)

    def test_another_workspace_cannot_mutate_or_stop_this_server(self):
        self.command("service", "start")
        pid = self.get("ping")["pid"]
        self.command("service", "start")
        other = self.base / "elsewhere"
        other.mkdir()
        from app.store import Studio

        Studio(other)
        alternate = dict(self.env, SOUNDBENCH_HOME=str(other))
        self.command("service", "stop", env=alternate, ok=False)
        self.command("soundbench", "import", "tone.wav", env=alternate, ok=False)
        self.assertEqual(self.get("ping")["pid"], pid)
        self.assertEqual(self.get("items")["total"], 0)
        self.command("service", "start", env=dict(self.env, SOUNDBENCH_PORT=str(free_port())), ok=False)

    def test_unmounted_or_missing_workspace_does_not_create_files(self):
        missing = self.base / "missing"
        env = dict(self.env, SOUNDBENCH_HOME=str(missing))
        self.command("service", "start", env=env, ok=False)
        self.assertFalse(missing.exists())
        self.assertFalse((BASE / "runtime").exists())

    def test_command_uses_caller_directory_and_separate_storage(self):
        new = self.base / "isolated new"
        env = dict(self.env, SOUNDBENCH_HOME=str(new))
        self.command("soundbench", "init", env=env)
        self.assertTrue((new / "workspace.json").exists())
        files = self.base / "do not touch"
        (files / "library").mkdir(parents=True)
        (files / "library" / "projects.json").write_text("[]")
        self.command("soundbench", "init", env=dict(env, SOUNDBENCH_HOME=str(files)), ok=False)
        self.assertFalse((files / "workspace.json").exists())
        self.assertFalse((files / "runtime").exists())


class DurableJobs(WorkspaceTest):
    def test_interrupted_batch_never_resubmits_or_loses_previous_output(self):
        job = "1" * 20
        old = self.add("一声鼓", batch=job, kind="generated", variant=1)
        directory = self.root / "jobs"
        directory.mkdir(exist_ok=True)
        path = directory / (job + ".json")
        path.write_text(
            json.dumps(
                dict(
                    id=job,
                    created="2024-05-02",
                    title="鼓",
                    prompt="drum",
                    caption="drum",
                    status="running",
                    ids=[],
                    count=2,
                    done=0,
                    error="",
                    project="剧场",
                )
            )
        )
        from app.store import Studio

        db = Studio(self.root)
        self.assertIn(job, db.jobs)
        self.assertEqual(db.jobs[job]["status"], "error")
        self.assertEqual(db.jobs[job]["done"], 1)
        self.assertEqual(db.jobs[job]["ids"], [old["id"]])
        self.assertNotEqual(json.loads(path.read_text())["status"], "running")
        db.reindex()
        self.assertIn(job, Studio(self.root).jobs)
