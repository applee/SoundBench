"""Local-only workstation API. Hub access requires an explicit model action."""

import json
import os
import signal
import subprocess
import sys
import tempfile
import threading
import traceback
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

from . import (
    acting,
    dsp,
    models,
    speech,
    speech_output,
    voice_batches,
    voice_edit,
    voice_mix,
    voice_refs,
)
from .agent_service import AgentService
from .config import DATA, HOME, HOST, PORT, RELEASE, exclusive_workspace, instance, model_info
from .jobs import Runner, translate_prompt
from .model_manager import Manager
from .records import BASE, ident, text
from .reviews import stream_range
from .store import Studio

ADDRESS = ("127.0.0.1", PORT)
FILES = {
    "/": ("index.html", "text/html"),
    "/voice": ("voice.html", "text/html"),
    "/voice_edit.js": ("voice_edit.js", "text/javascript"),
    "/voice_mix.js": ("voice_mix.js", "text/javascript"),
    "/voice_edit.css": ("voice_edit.css", "text/css"),
    "/voice_director.js": ("voice_director.js", "text/javascript"),
    "/voice_blind.js": ("voice_blind.js", "text/javascript"),
    "/voice_director.css": ("voice_director.css", "text/css"),
    "/voice_direction.js": ("voice_direction.js", "text/javascript"),
    "/voice_assessment.js": ("voice_assessment.js", "text/javascript"),
    "/voice_direction.css": ("voice_direction.css", "text/css"),
    "/voice_sources.js": ("voice_sources.js", "text/javascript"),
    "/voice_batch.js": ("voice_batch.js", "text/javascript"),
    "/voice_tools.css": ("voice_tools.css", "text/css"),
    "/voice_takes.js": ("voice_takes.js", "text/javascript"),
    "/voice.js": ("voice.js", "text/javascript"),
    "/voice.css": ("voice.css", "text/css"),
    "/agents": ("agents.html", "text/html"),
    "/agents.js": ("agents.js", "text/javascript"),
    "/agents.css": ("agents.css", "text/css"),
    "/models": ("models.html", "text/html"),
    "/models.css": ("models.css", "text/css"),
    "/models.js": ("models.js", "text/javascript"),
    "/app.js": ("app.js", "text/javascript"),
    "/style.css": ("style.css", "text/css"),
    "/icon.svg": ("icon.svg", "image/svg+xml"),
}
for page in ("mix", "review", "delivery", "music"):
    FILES["/" + page] = ("desk.html", "text/html")
FILES["/desk.css"] = ("desk.css", "text/css")
for name in (
    "core.js",
    "player.js",
    "generator.js",
    "inspector.js",
    "desk.js",
    "mix.js",
    "music.js",
    "review.js",
    "delivery.js",
):
    FILES["/" + name] = (name, "text/javascript")


class Handler(BaseHTTPRequestHandler):
    def setup(self):
        super().setup()
        self.connection.settimeout(120)

    def log_message(self, fmt, *args):
        pass

    def send_data(self, content, mime="application/json", code=200):
        if mime == "application/json":
            content = json.dumps(
                content, ensure_ascii=False, allow_nan=False, separators=(",", ":")
            ).encode()
        self.send_response(code)
        self.send_header("Content-Type", mime + ("; charset=utf-8" if mime.startswith("text/") else ""))
        self.send_header("Content-Length", str(len(content)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Cross-Origin-Resource-Policy", "same-origin")
        self.send_header(
            "Content-Security-Policy",
            "default-src 'self'; style-src 'self' 'unsafe-inline'; media-src 'self' blob:; img-src 'self' data:; frame-ancestors 'none'; object-src 'none'; base-uri 'none'",
        )
        self.end_headers()
        self.wfile.write(content)

    def media(self, path, mime):
        with path.open("rb") as src:
            size = os.fstat(src.fileno()).st_size
            request = self.headers.get("Range")
            try:
                start, end = stream_range(request, size) if request else (0, size - 1)
            except ValueError:
                self.send_response(416)
                self.send_header("Content-Range", f"bytes */{size}")
                self.send_header("Content-Length", "0")
                self.end_headers()
                return
            count = end - start + 1
            self.send_response(206 if request else 200)
            self.send_header("Content-Type", mime)
            self.send_header("Content-Length", str(count))
            self.send_header("Accept-Ranges", "bytes")
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("Cross-Origin-Resource-Policy", "same-origin")
            if request:
                self.send_header("Content-Range", f"bytes {start}-{end}/{size}")
            self.end_headers()
            src.seek(start)
            while count:
                chunk = src.read(min(256 * 1024, count))
                if not chunk:
                    break
                self.wfile.write(chunk)
                count -= len(chunk)

    def handle_request(self):
        path = urlsplit(self.path)
        route = path.path
        query = parse_qs(path.query, keep_blank_values=True)

        def arg(name):
            return query.get(name, [""])[0]

        db = self.server.studio
        runner = self.server.runner
        if (
            self.headers.get("Host") != HOST
            or self.headers.get("Origin", "http://" + HOST) != "http://" + HOST
        ):
            return self.send_data({"error": "仅允许本机工作台访问"}, code=403)
        if self.headers.get("X-SoundBench-Instance", self.server.identity) != self.server.identity:
            return self.send_data({"error": "工作区已切换，请刷新页面"}, code=409)
        if self.command == "GET":
            if route in FILES:
                f, mime = FILES[route]
                return self.send_data((BASE / "app" / "static" / f).read_bytes(), mime)
            if route == "/api/state":
                return self.send_data(db.snapshot(arg("since")))
            if route == "/api/agents":
                return self.send_data(self.server.agents.status())
            if route == "/api/ping":
                return self.send_data(
                    dict(
                        app="SoundBench",
                        instance=self.server.identity,
                        workspace=db.workspace_id,
                        release=RELEASE,
                        agent_peer=True,
                        pid=os.getpid(),
                    )
                )
            if route == "/api/summary":
                info = db.summary(arg("since"), compact=True)
                if "app" in info:
                    info.update(model=model_info(), instance=self.server.identity, release=RELEASE)
                return self.send_data(info)
            if route == "/api/model-manager":
                return self.send_data(self.server.manager.listing())
            if route.startswith("/api/model-manager/sample/"):
                return self.media(
                    self.server.manager.sample(route.removeprefix("/api/model-manager/sample/")),
                    "audio/wav",
                )
            if route.startswith("/api/model-manager/jobs/"):
                uid = ident(route.removeprefix("/api/model-manager/jobs/"))
                return self.send_data(self.server.manager.transfers.get(uid))
            if route == "/api/voices/mixes":
                return self.send_data(voice_mix.history(db, arg("project"), arg("id") or None))
            if route.startswith("/api/voices/mixes/"):
                return self.media(
                    voice_mix.media(
                        db,
                        arg("project"),
                        route.removeprefix("/api/voices/mixes/"),
                        arg("mode") or "mix",
                    ),
                    "audio/wav",
                )
            if route.startswith("/api/voices/reference/"):
                return self.media(
                    voice_refs.audio(db, arg("project"), route.removeprefix("/api/voices/reference/")),
                    "audio/wav",
                )
            if route == "/api/voice-batches":
                return self.send_data(voice_batches.history(db, arg("project")))
            if route.startswith("/api/voice-batches/"):
                return self.send_data(
                    voice_batches.snapshot(
                        db, arg("project"), route.removeprefix("/api/voice-batches/")
                    )
                )
            if route == "/api/voices":
                return self.send_data(speech.bank(db, arg("project")))
            if route == "/api/models":
                return self.send_data(models.inventory(db, arg("project"), verify=arg("verify") == "1"))
            if route == "/api/items":
                fields = (
                    "q",
                    "field",
                    "project",
                    "collection",
                    "kind",
                    "usage",
                    "character",
                    "scene",
                    "profile",
                    "model",
                    "clip",
                    "order",
                )
                values = {name: arg(name) for name in fields if name in query}
                for name, cast in (
                    ("at", float),
                    ("tolerance", float),
                    ("limit", int),
                    ("offset", int),
                ):
                    if name in query:
                        values[name] = cast(arg(name))
                values["favorite"] = arg("favorite") in ("1", "true")
                if values.get("model") in tuple(m.slug for m in (*models.REGISTRY, models.SPEECH)):
                    values["model"] = models.resolve(values["model"]).id
                return self.send_data(db.search(**values))
            if route.startswith("/api/items/"):
                pieces = route.removeprefix("/api/items/").split("/")
                if len(pieces) == 3 and pieces[1] == "evidence":
                    return self.send_data(db.evidence(ident(pieces[0]), int(pieces[2])))
                asset = ident(route.removeprefix("/api/items/"))
                return self.send_data(db.detail(asset, arg("project") if "project" in query else None))
            if route == "/api/reviews":
                return self.send_data(db.reviews.list(arg("project") if "project" in query else None))
            if route.startswith("/api/reviews/"):
                pieces = route.removeprefix("/api/reviews/").split("/")
                if len(pieces) == 1:
                    return self.send_data(db.reviews.detail(pieces[0]))
                if len(pieces) == 2:
                    return self.media(*db.reviews.media(*pieces))
            if route.startswith("/api/music/"):
                pieces = route.removeprefix("/api/music/").split("/")
                asset = ident(pieces[0])
                project = arg("project") if "project" in query else db.get(asset)["project"]
                if len(pieces) == 1:
                    return self.send_data(db.music.history(asset, project))
                if len(pieces) == 3:
                    return self.media(db.music.file(asset, project, pieces[1], pieces[2]), "audio/wav")
            if route.startswith("/api/mixes/"):
                pieces = route.removeprefix("/api/mixes/").split("/")
                asset = ident(pieces[0])
                project = arg("project") if "project" in query else db.get(asset)["project"]
                if len(pieces) == 1:
                    return self.send_data(db.production.history(asset, project))
                if len(pieces) == 2:
                    return self.send_data(db.production.read(asset, project, pieces[1]))
                if len(pieces) == 3 and pieces[2] == "wave":
                    return self.media(db.production.wave(asset, project, pieces[1]), "audio/wav")
            if route == "/api/deliveries":
                return self.send_data(db.production.deliveries(arg("project")))
            if route == "/api/jobs":
                with db.lock:
                    jobs = [runner.lookup(k) for k in reversed(db.jobs)]
                return self.send_data(jobs)
            if route == "/api/history":
                with db.lock:
                    history = db._history()
                return self.send_data(history)
            if route.startswith("/api/jobs/"):
                return self.send_data(runner.lookup(route.split("/")[-1], include_takes=True))
            if route.startswith("/api/peaks/"):
                asset = ident(route.removeprefix("/api/peaks/"))
                with db.render_lock:
                    summary = dsp.waveform(
                        db.source(asset),
                        int(arg("bins") or 2048),
                        float(arg("start") or 0),
                        float(arg("end")) if arg("end") else None,
                    )
                return self.send_data(summary)
            if route.startswith("/api/audio/"):
                return self.media(db.source(route.split("/")[-1]), "audio/wav")
            if route.startswith("/api/file/"):
                rec = db.history.get(route.split("/")[-1])
                if not rec:
                    raise ValueError("未找到此导出文件")
                f = Path(rec["path"])
                if f.is_symlink() or not f.resolve().is_relative_to(db.exports):
                    raise ValueError("文件路径无效")
                return self.media(f, "audio/wav")
        else:
            if self.headers.get("X-SoundBench") != "1":
                return self.send_data({"error": "缺少本机请求标记"}, code=403)
            size = int(self.headers.get("Content-Length", "-1"))
            if size < 0 or self.headers.get("Transfer-Encoding"):
                raise ValueError("请求长度无效")
            if route == "/api/reviews":
                if self.headers.get_content_type() != "application/octet-stream":
                    raise ValueError("请选择复听视频")
                return self.send_data(db.reviews.receive(self.rfile, size))
            if route == "/api/import":
                if not 44 <= size <= 128 * 1024 * 1024:
                    raise ValueError("请导入不超过 128 MiB 的 WAV 文件")
                title = text(arg("title"), 80)
                project = arg("project")
                attributes = dict(
                    title=title,
                    project=project,
                    parents=query.get("parent", []),
                    refs=query.get("ref", []),
                )
                if arg("usage"):
                    attributes["type"] = arg("usage")
                collection = text(arg("collection"), 80, False)
                with tempfile.TemporaryDirectory(dir=db.runtime) as tmp:
                    f = Path(tmp) / "import.wav"
                    with f.open("wb") as fp:
                        left = size
                        while left:
                            buf = self.rfile.read(min(1048576, left))
                            if not buf:
                                raise ValueError("上传中断")
                            fp.write(buf)
                            left -= len(buf)
                    with db.render_lock:
                        item = db.add(f, attributes)
                        if collection:
                            db.annotate(item["id"], item["project"], {"collection": collection})
                        return self.send_data(item)
            limit = (
                512 * 1024
                if route
                in (
                    "/api/agent-bridge",
                    "/api/agent-peer",
                    "/api/deliver",
                    "/api/voice-batches/plan",
                    "/api/voice-batches/start",
                )
                else 32768
            )
            if size > limit or self.headers.get_content_type() != "application/json":
                raise ValueError("请使用 JSON 格式")
            data = json.loads(self.rfile.read(size))
            if not isinstance(data, dict):
                raise ValueError("请提供对象参数")
            if route in ("/api/agents", "/api/agent-bridge", "/api/agent-peer"):
                if self.headers.get("X-SoundBench-Instance") != self.server.identity:
                    return self.send_data({"error": "请先刷新当前工作区"}, code=403)
                if route == "/api/agent-peer":
                    return self.server.agents.bridge(self, data, peer=True)
                if route == "/api/agent-bridge":
                    return self.server.agents.bridge(self, data)
                return self.send_data(self.server.agents.manage(data))
            if route == "/api/model-manager":
                if self.headers.get("X-SoundBench-Instance") != self.server.identity:
                    return self.send_data({"error": "请先刷新当前工作区"}, code=403)
                try:
                    return self.send_data(self.server.manager.action(data))
                except OSError as exc:
                    raise ValueError("模型目录不可用，请检查磁盘和读写权限") from exc
            if route == "/api/voice-batches/plan":
                return self.send_data(voice_batches.plan(db, data))
            if route == "/api/voice-batches/start":
                return self.send_data(voice_batches.start(runner, data))
            if route in ("/api/voice-batches/cancel", "/api/voice-batches/retry"):
                operation = voice_batches.cancel if route.endswith("/cancel") else voice_batches.retry
                return self.send_data(operation(runner, data.get("project", ""), data.get("id")))
            if route == "/api/voice-batches/export":
                return self.send_data(
                    voice_batches.export(
                        db, data.get("project", ""), data.get("id"), data.get("choices", {})
                    )
                )
            if route == "/api/voices/mix":
                return self.send_data(voice_mix.save(db, data))
            if route == "/api/voices/mix/preview":
                return self.send_data(voice_mix.preview(db, data, data.pop("mode", "mix")), "audio/wav")
            if route == "/api/voices/editor":
                return self.send_data(voice_edit.editor(db, data))
            if route == "/api/voices/retake":
                return self.send_data(voice_edit.retake(runner, data))
            if route == "/api/voices/compose":
                return self.send_data(voice_edit.compose(db, data))
            if route == "/api/voices/compose/preview":
                return self.send_data(voice_edit.compose(db, data, preview=True), "audio/wav")
            if route == "/api/voices/directions":
                return self.send_data(acting.save(db, data))
            if route == "/api/voices/assess":
                return self.send_data(self.server.manager.assess(data))
            if route == "/api/voices/rehearse":
                return self.send_data(self.server.manager.rehearse(data))
            if route == "/api/voices/design":
                return self.send_data(self.server.manager.design_voice(data))
            if route == "/api/voices/reference":
                return self.send_data(voice_refs.from_item(db, data))
            if route == "/api/voices/preview":
                return self.send_data(self.server.manager.voice_preview(data))
            if route == "/api/voices/save":
                return self.send_data(speech.save(db, data))
            if route == "/api/voices/plan":
                return self.send_data(speech.plan(db, data))
            if route == "/api/voices/export":
                return self.send_data(speech_output.export(db, data.get("id")))
            if route == "/api/models/default":
                return self.send_data(models.set_default(db, data))
            if route == "/api/retry":
                return self.send_data(runner.retry(data.get("id")))
            if route == "/api/music/plan":
                return self.send_data(db.music.plan(data))
            if route == "/api/music/save":
                return self.send_data(db.music.save(data))
            if route == "/api/music/preview":
                return self.send_data(db.music.preview(data), "audio/wav")
            if route == "/api/music/export":
                return self.send_data(db.music.export(data))
            if route == "/api/mix":
                return self.send_data(db.production.save_mix(data))
            if route == "/api/mix/preview":
                return self.send_data(db.production.preview(data), "audio/wav")
            if route == "/api/mix/select":
                return self.send_data(db.production.decide(data))
            if route == "/api/deliver":
                return self.send_data(db.production.delivery(data))
            if route == "/api/reviews/note":
                return self.send_data(db.reviews.note(data))
            if route == "/api/translate":
                return self.send_data({"caption": translate_prompt(data.get("prompt"))})
            if route == "/api/generate":
                return self.send_data(runner.submit(data))
            if route == "/api/annotate":
                return self.send_data(
                    db.annotate(data.get("id"), data.get("project"), data.get("data"))
                )
            if route == "/api/update":
                return self.send_data(db.update(data))
            if route == "/api/cancel":
                return self.send_data(runner.cancel(data.get("id")))
            if route == "/api/project":
                return self.send_data({"project": db.enroll(text(data.get("name"), 64))})
            if route == "/api/preview":
                return self.send_data(db.preview(data), "audio/wav")
            if route == "/api/export":
                return self.send_data(db.export(data))
            if route == "/api/reveal":
                location = db.exports
                if data.get("voice_delivery"):
                    location = Path(
                        voice_batches.exported(db, data.get("project", ""), data["voice_delivery"])[
                            "path"
                        ]
                    )
                elif data.get("voice"):
                    item = db.get(ident(data["voice"]))
                    location = Path(speech_output.exported(db, item["project"], item["id"])["path"])
                elif data.get("music"):
                    location = db.music.file(
                        data.get("item"), data.get("project"), data["music"], "loop"
                    ).parent
                elif data.get("delivery"):
                    rec = next(
                        (
                            r
                            for r in db.production.deliveries(data.get("project"))
                            if r["id"] == data["delivery"]
                        ),
                        None,
                    )
                    if not rec:
                        raise ValueError("找不到这次交付")
                    location = Path(rec["path"])
                elif data.get("item"):
                    location = db.source(data["item"])
                elif data.get("id"):
                    rec = db.history.get(str(data["id"]))
                    if not rec:
                        raise ValueError("找不到导出文件")
                    location = Path(rec["path"])
                if not location.exists() or not location.resolve().is_relative_to(db.root):
                    raise ValueError("文件不存在")
                if sys.platform != "darwin":
                    raise ValueError("仅 macOS 支持在访达中显示")
                subprocess.Popen(
                    ["/usr/bin/open"] + (["-R"] if location.is_file() else []) + [str(location)]
                )
                return self.send_data({"ok": True})
            if route == "/api/stop":
                if self.headers.get("X-SoundBench-Instance") != self.server.identity:
                    return self.send_data({"error": "请使用当前工作区的停止命令"}, code=403)
                with db.lock:
                    if runner.probing:
                        raise ValueError("请等待模型测试完成")
                    if any(j["status"] in ["running", "queued"] for j in db.jobs.values()):
                        raise ValueError("还有生成任务，请等待或取消后再停止服务")
                    runner.closing = True
                self.send_data({"ok": True})
                threading.Thread(target=self.server.shutdown, daemon=True).start()
                return
        self.send_data({"error": "没有这个接口"}, code=404)

    def dispatch(self):
        try:
            self.handle_request()
        except (ConnectionError, TimeoutError):
            pass
        except (ValueError, UnicodeError, OverflowError) as exc:
            self.send_data({"error": str(exc)[:350]}, code=400)
        except Exception:
            traceback.print_exc()
            self.send_data({"error": "操作失败，详见 runtime/logs/server.log"}, code=500)

    do_GET = do_POST = dispatch


class WorkbenchServer(ThreadingHTTPServer):
    # Browsers request the studio's scripts, styles and audio concurrently.
    # The older Python default of five pending connections can reset even a single tab.
    request_queue_size = 64


def main():
    with exclusive_workspace(HOME), WorkbenchServer(ADDRESS, Handler) as httpd:
        httpd.daemon_threads = False
        httpd.identity = instance()
        httpd.studio = Studio(HOME)
        httpd.runner = Runner(httpd.studio, device_root=DATA)
        httpd.manager = Manager(httpd.studio, httpd.runner)
        httpd.agents = AgentService(httpd.runner)
        print("SoundBench http://" + HOST, flush=True)

        def stop(*_):
            with httpd.studio.lock:
                runner = httpd.runner
                runner.closing = True
                for jobid in list(httpd.studio.jobs):
                    runner.cancel(jobid)
            threading.Thread(target=httpd.shutdown, daemon=True).start()

        signal.signal(signal.SIGTERM, stop)
        signal.signal(signal.SIGINT, stop)
        try:
            httpd.serve_forever(0.15)
        finally:
            httpd.agents.gateway.stop()
            httpd.manager.transfers.close()


if __name__ == "__main__":
    main()
