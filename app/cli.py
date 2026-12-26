"""JSON command line client for the local SoundBench service."""

from __future__ import annotations

import argparse
import json
import os
import struct
import subprocess
import sys
import time
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.parse import quote, urlencode
from urllib.request import HTTPRedirectHandler, ProxyHandler, Request, build_opener

from . import mcp_cli
from .config import HOME, MODELS, instance
from .config import URL as SERVICE_URL
from .records import ident
from .voice_modes import PROTECTION

ROOT = Path(__file__).resolve().parents[1]
URL = SERVICE_URL + "api/"
IDENTITY = None


class LocalOnly(HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


# Never forward local prompts to a configured HTTP proxy or a redirected URL.
http = build_opener(ProxyHandler({}), LocalOnly())


def request(path, payload=None, *, timeout=120):
    if isinstance(payload, bytes):
        data, mime = payload, "audio/wav"
    else:
        data = None if payload is None else json.dumps(payload, allow_nan=False).encode()
        mime = "application/json"
    headers = {"X-SoundBench": "1", "Content-Type": mime}
    if IDENTITY:
        headers["X-SoundBench-Instance"] = IDENTITY
    req = Request(URL + path, data=data, headers=headers)
    try:
        with http.open(req, timeout=timeout) as res:
            return json.load(res)
    except HTTPError as exc:
        try:
            message = json.load(exc).get("error")
        except (ValueError, AttributeError):
            message = None
        raise RuntimeError(message or f"服务请求失败（HTTP {exc.code}）") from exc


def connect():
    global IDENTITY
    expected = instance()
    try:
        data = request("ping", timeout=5)
    except URLError:
        subprocess.run(
            [str(ROOT / "service"), "start"], cwd=ROOT, stdout=sys.stderr, check=True, timeout=90
        )
        data = request("ping")
    if (
        not isinstance(data, dict)
        or data.get("app") != "SoundBench"
        or data.get("instance") != expected
    ):
        raise RuntimeError("此端口上的服务不属于当前工作区，已停止请求")
    IDENTITY = expected


def read_item(asset, project=None):
    url = "items/" + ident(asset)
    if project is not None:
        url += "?" + urlencode({"project": project})
    return request(url)


def read_job(key):
    return request("jobs/" + quote(key, safe=""))


def wait_for(job, timeout):
    until = time.monotonic() + timeout
    while job["status"] in ("queued", "running"):
        if time.monotonic() >= until:
            raise RuntimeError(f"等待超时。任务 {job['id']} 仍在后台，可用 wait 继续等待。")
        time.sleep(0.8)
        job = read_job(job["id"])
    job["items"] = [read_item(key) for key in job["ids"]]
    return job


def options(args, *keys):
    return {key: getattr(args, key) for key in keys if getattr(args, key) is not None}


def local_file(name):
    return Path(os.environ.get("SB_CALLER", ".")) / Path(name).expanduser()


def attach_review(args):
    video = local_file(args.video)
    if not video.is_file() or video.suffix.lower() not in (".mp4", ".webm"):
        raise ValueError("需要本地 MP4 或 WebM 视频")
    files = [video]
    tracks = []
    for spec in args.track:
        label, sep, path = spec.partition("=")
        wav = local_file(path)
        if not sep or not wav.is_file():
            raise ValueError("请用 --track 名称=路径.wav")
        files.append(wav)
        tracks.append(dict(label=label, size=wav.stat().st_size))
    desc = dict(
        project=args.project,
        clip=args.clip,
        title=args.title,
        ext=video.suffix[1:].lower(),
        fps=args.fps,
        video_size=video.stat().st_size,
        tracks=tracks,
    )
    header = json.dumps(desc, ensure_ascii=False, allow_nan=False).encode()

    def parts():
        yield struct.pack(">I", len(header)) + header
        for path in files:
            with path.open("rb") as f:
                while block := f.read(1024 * 1024):
                    yield block

    headers = {
        "X-SoundBench": "1",
        "Content-Type": "application/octet-stream",
        "X-SoundBench-Instance": IDENTITY,
        "Content-Length": str(4 + len(header) + sum(p.stat().st_size for p in files)),
    }
    try:
        with http.open(
            Request(URL + "reviews", data=parts(), headers=headers), timeout=300
        ) as response:
            return json.load(response)
    except HTTPError as exc:
        raise ValueError(json.load(exc).get("error", "导入失败")) from exc


def model_command(args):
    cmd = args.operation
    route = "model-manager"
    if cmd == "list":
        return request(route)
    if cmd in ("status", "wait"):
        path = route + "/jobs/" + ident(args.id)
        row = request(path)
        if cmd == "wait":
            until = time.monotonic() + args.timeout
            while row["status"] in ("running", "pausing", "cancelling", "publishing"):
                if time.monotonic() >= until:
                    raise RuntimeError(f"等待超时，请使用 model status {args.id} 查看进度")
                time.sleep(0.6)
                row = request(path)
        return row
    if cmd in ("download", "install"):
        payload = options(args, "model", "activate", "revision")
        payload["mode"] = "offline" if cmd == "install" else "download"
        if cmd == "install":
            payload["source"] = str(local_file(args.directory).absolute())
        if args.apply:
            payload.update(action="start", token=args.apply)
        else:
            payload.update(action="plan")
    elif cmd == "storage":
        if args.directory and args.default:
            raise ValueError("请选择目录或 --default")
        if not args.directory and not args.default:
            raise ValueError("请指定目录或 --default")
        payload = dict(
            action=cmd, path="" if args.default else str(local_file(args.directory).absolute())
        )
    elif cmd in ("pause", "resume", "cancel"):
        payload = dict(action=cmd, id=ident(args.id))
    else:
        payload = dict(action=cmd, model=args.model, slot=getattr(args, "slot", None))
    return request(route, dict(payload, root=str(MODELS)), timeout=600)


def add_model_commands(commands):
    group = commands.add_parser("model", help="模型管理、下载、离线安装与测试")
    subs = group.add_subparsers(dest="operation", required=True)
    subs.add_parser("list", help="查看本机版本、安装目录、磁盘空间和任务")
    cmd = subs.add_parser("storage", help="指定未来安装目录，保留现有版本")
    cmd.add_argument("directory", nargs="?")
    cmd.add_argument("--default", action="store_true")
    for name, help_text in (
        ("download", "预览从公开来源下载或修复"),
        ("install", "预览从本机文件夹离线安装"),
    ):
        cmd = subs.add_parser(name, help=help_text)
        cmd.add_argument("model")
        if name == "install":
            cmd.add_argument("directory")
        cmd.add_argument("--revision", help="手动检查过的完整修订号，默认使用内置清单")
        cmd.add_argument("--activate", action="store_true", help="完成后立即启用")
        cmd.add_argument("--apply", metavar="TOKEN", help="提交相同参数的预览 token，开始安装")
    for name, help_text in (
        ("check", "联网检查公开来源"),
        ("verify", "完整校验"),
        ("test", "生成试音或测试翻译"),
        ("use", "切换或回退安装版本"),
    ):
        cmd = subs.add_parser(name, help=help_text)
        cmd.add_argument("model")
        if name == "use":
            cmd.add_argument("slot", help="original 或安装任务 ID")
        elif name != "check":
            cmd.add_argument("--slot", help="默认使用当前版本")
    for name in ("pause", "resume", "cancel", "status", "wait"):
        cmd = subs.add_parser(
            name,
            help={
                "pause": "暂停",
                "resume": "继续或重试",
                "cancel": "取消",
                "status": "查看",
                "wait": "等待",
            }[name]
            + "安装任务",
        )
        cmd.add_argument("id")
        if name == "wait":
            cmd.add_argument("--timeout", type=int, default=3600)


def voice_command(args):
    op = args.operation
    if op == "mix":
        return request(
            "voices/mix",
            options(
                args, "project", "id", "layers", "name", "voice_db", "voice_at_ms", "duck_db", "tail_ms"
            ),
        )
    if op == "mixes":
        return request("voices/mixes?" + urlencode(options(args, "project", "id")))
    if op in ("editor", "compose", "retake"):
        fields = {
            "editor": (),
            "compose": ("title", "parts"),
            "retake": (
                "part",
                "performance",
                "stress",
                "protection",
                "contrast",
                "seed",
                "title",
                "count",
                "collection",
            ),
        }
        result = request("voices/" + op, options(args, "project", "id", *fields[op]))
        if op == "retake" and not args.no_wait:
            return wait_for(result, args.timeout)
        return result
    if op == "assess":
        return request(
            "voices/assess", options(args, "project", "item", "batch", "guides", "saved"), timeout=660
        )
    if op == "rehearse":
        return request(
            "voices/rehearse",
            options(args, "project", "profile", "emotion", "prompt", "seed"),
            timeout=360,
        )
    if op == "design":
        return request(
            "voices/design", options(args, "project", "label", "style", "prompt", "seed"), timeout=360
        )
    if op == "reference":
        return request(
            "voices/reference", options(args, "project", "label", "prompt", "item", "rights", "consent")
        )
    if op == "batch":
        path = local_file(args.file)
        if path.stat().st_size > 256 * 1024:
            raise ValueError("请将台词表拆分到 256 KiB 以内")
        data = dict(project=args.project, name=args.name, script=path.read_text(encoding="utf-8-sig"))
        if args.apply is not None:
            return request("voice-batches/start", dict(data, token=args.apply))
        return request("voice-batches/plan", data)
    if op in ("batches", "status"):
        tail = "/" + ident(args.id) if op == "status" else ""
        return request("voice-batches" + tail + "?" + urlencode({"project": args.project}))
    if op in ("cancel", "retry", "deliver"):
        data = dict(project=args.project, id=ident(args.id))
        if op == "deliver":
            choices = {}
            for pair in args.pick:
                name, sep, value = pair.partition("=")
                if not sep or name in choices:
                    raise ValueError("请使用不重复的 编号=素材ID")
                choices[name] = ident(value)
            return request("voice-batches/export", dict(data, choices=choices), timeout=300)
        return request("voice-batches/" + op, data)
    if args.operation == "list":
        return request("voices?" + urlencode({"project": args.project}))
    if args.operation == "export":
        return request("voices/export", {"id": ident(args.id)})
    if args.operation == "plan":
        return request(
            "voices/plan",
            options(
                args,
                "task",
                "project",
                "profile",
                "prompt",
                "pace",
                "emotion",
                "scene",
                "direction",
                "pronunciation",
                "performance",
                "protection",
                "contrast",
                "beats",
                "audition",
                "pause_ms",
                "split",
            ),
        )
    payload = options(
        args, "project", "name", "speaker", "reference", "style", "previous", "emotion", "pace"
    )
    rules = {}
    for raw in args.reading:
        key, sep, value = raw.partition("=")
        if not sep or key in rules:
            raise ValueError("请按 原词=读法 填写，原词不可重复")
        rules[key] = value
    return request("voices/save", dict(payload, readings=rules))


def add_line_options(cmd):
    cmd.add_argument("--profile", help="当前项目的音色版本 ID")
    cmd.add_argument("--scene", help="台词用途，如剧情、技能、胜利")
    cmd.add_argument("--emotion", help="本次情绪，默认沿用音色")
    cmd.add_argument("--pace", choices=("自然", "从容", "急促"), help="语速表演指令")
    cmd.add_argument("--direction", help="本次的补充表演指令")
    cmd.add_argument("--protection", choices=tuple(PROTECTION), help="首选声线策略")
    cmd.add_argument("--contrast", choices=tuple(PROTECTION), help="智能候选第二档，使用相同种子")
    cmd.add_argument(
        "--beats",
        type=json.loads,
        help="分句 JSON 数组。每段填写 text，可选 performance、protection、stress、pause_ms",
    )
    cmd.add_argument(
        "--audition", action="store_true", default=None, help="先录两版，声线告警时最多再补两版"
    )
    cmd.add_argument("--performance", help="本音色排练的表演样声 ID")
    cmd.add_argument("--pronunciation", help="本句读音，如 行#1=hang2;行#2=xing2 或 原词=同音字")
    cmd.add_argument("--split", choices=("line", "paragraph"), help="按换行或空行分段，空行仅限旁白")
    cmd.add_argument("--pause-ms", type=int, help="段间额外静音，0–3000 毫秒")


def add_voice_commands(commands):
    group = commands.add_parser("voice", help="角色音色、台词预览与分段打包")
    subs = group.add_subparsers(dest="operation", required=True)
    subs.add_parser("list", help="查看预设音色和已保存版本").add_argument("--project", default="")
    subs.add_parser("export", help="打包原声、分段、字幕和清单到项目目录").add_argument("id")
    for name, help_text in [
        ("mix", "叠加音效和配乐，保存五种对齐的试听版本"),
        ("mixes", "列出本句混音试听记录"),
    ]:
        mix = subs.add_parser(name, help=help_text)
        mix.add_argument("id", help="配音 ID")
        mix.add_argument("--project", default="")
        if name == "mix":
            mix.add_argument("--name")
            mix.add_argument(
                "--layers", type=json.loads, required=True, help="音效与配乐轨道的 JSON 数组"
            )
            mix.add_argument("--voice-db", type=float, help="人声增益")
            mix.add_argument("--voice-at-ms", type=int, help="人声起点")
            mix.add_argument("--tail-ms", type=int, help="尾声长度")
            mix.add_argument("--duck-db", type=float, help="说话时压低背景的分贝数")
    for op, title in [
        ("editor", "查看分段候选和可缩短停顿"),
        ("compose", "组合片段并另存"),
        ("retake", "仅重录指定分句"),
    ]:
        edit = subs.add_parser(op, help=title)
        edit.add_argument("id", help="分句录音 ID")
        edit.add_argument("--project", default="")
        if op != "editor":
            edit.add_argument("--title")
        if op == "compose":
            edit.add_argument(
                "--parts", type=json.loads, required=True, help="按顺序提供来源和停顿编辑 JSON 数组"
            )
        if op == "retake":
            edit.add_argument("--part", type=int, required=True, help="从 1 计数的段号")
            edit.add_argument("--stress", help="重音词，空串清除")
            edit.add_argument("--performance", help="排练样声 ID，空串切回原声")
            edit.add_argument("--protection", choices=tuple(PROTECTION))
            edit.add_argument("--contrast", choices=tuple(PROTECTION), help="开启同种子的第二档对照")
            edit.add_argument("--seed", type=int)
            edit.add_argument("--count", type=int)
            edit.add_argument("--collection")
            edit.add_argument("--no-wait", action="store_true")
            edit.add_argument("--timeout", type=int, default=900)
    save = subs.add_parser("save", help="创建角色或另存完整的新版本")
    save.add_argument("--name", required=True)
    kind = save.add_mutually_exclusive_group(required=True)
    kind.add_argument("--speaker", help="预设标识，见 voice list")
    kind.add_argument("--reference", help="本项目样声 ID，将使用 Base 克隆")
    assess = subs.add_parser("assess", help="本机对比固定声线与其他角色，保存评估报告")
    subject = assess.add_mutually_exclusive_group(required=True)
    subject.add_argument("--item", help="录音 ID")
    subject.add_argument("--guide", dest="guides", action="append", help="排练预检，可重复指定样声 ID")
    subject.add_argument("--batch", help="完整台词批次 ID")
    assess.add_argument("--project", default="")
    assess.add_argument("--saved", action="store_true", help="仅查找已有报告")
    rehearse = subs.add_parser("rehearse", help="用本角色先读示范台词，存为可复用的表演样声")
    rehearse.add_argument("--project", default="")
    rehearse.add_argument("--profile", required=True)
    rehearse.add_argument("--seed", type=int)
    rehearse.add_argument("--emotion", required=True)
    rehearse.add_argument("prompt", nargs="?", help="示范句，内置情绪可以省略")
    design = subs.add_parser("design", help="用文字设定生成并保存原创样声")
    design.add_argument("--style", required=True)
    design.add_argument("--seed", type=int)
    ref = subs.add_parser("reference", help="使用本项目已有并获授权的 3–20 秒原件作为样声")
    ref.add_argument("--item", required=True, help="素材 ID")
    ref.add_argument("--rights", required=True, help="授权范围与来源记录")
    ref.add_argument(
        "--consent", action="store_true", required=True, help="确认有权用此声音和文本合成语音"
    )
    for c in (design, ref):
        c.add_argument("--label", required=True)
        c.add_argument("--project", default="")
        c.add_argument("prompt", help="样声逐字稿")
    batch = subs.add_parser("batch", help="预检并按令牌提交台词表")
    batch.add_argument("file", help="UTF-8 CSV、TSV 或 JSONL")
    batch.add_argument("--name", default="批量台词")
    batch.add_argument("--project", default="")
    batch.add_argument("--apply", metavar="TOKEN", help="预检返回的确认令牌")
    for action, title in (
        ("batches", "全部台词批次"),
        ("status", "查看批次和录音"),
        ("retry", "补录缺少的候选"),
        ("cancel", "取消未完成的台词"),
        ("deliver", "按编号交付台词包"),
    ):
        c = subs.add_parser(action, help=title)
        c.add_argument("--project", default="")
        if action != "batches":
            c.add_argument("id", help="批次 ID")
        if action == "deliver":
            c.add_argument("--pick", action="append", default=[], help="编号=素材ID，默认每行首条")
    save.add_argument("--project", default="")
    save.add_argument("--style")
    save.add_argument("--pace", choices=("自然", "从容", "急促"))
    save.add_argument("--emotion")
    save.add_argument("--reading", action="append", default=[], help="原词=读法，可多次传入")
    save.add_argument("--previous", help="同角色最新版本 ID")
    plan = subs.add_parser("plan", help="预览实际读法和分段，不加载模型")
    plan.add_argument("--project", default="")
    plan.add_argument("--task", choices=("voice", "narration"), default="voice")
    plan.add_argument("prompt", help="原文，换行分段")
    add_line_options(plan)


def run(args):
    cmd = args.cmd
    if cmd == "mcp" and args.operation == "autostart" and args.autostart != "enable":
        return mcp_cli.run(args, request, local_file)
    connect()
    if cmd == "mcp":
        return mcp_cli.run(args, request, local_file)
    if cmd == "voice":
        return voice_command(args)
    if cmd == "model":
        return model_command(args)
    if cmd in ("music", "music-history"):
        ctx = options(args, "id", "project")
        history = request("music/" + ident(args.id) + "?" + urlencode(options(args, "project")))
        if cmd == "music-history":
            return history
        settings = {} if args.reset else (history["settings"] or {})
        settings.update(
            options(args, "start", "end", "crossfade_ms", "gain_db", "bpm", "meter", "grid", "notes")
        )
        if args.save:
            return request("music/save", dict(**ctx, settings=settings, expected=history["token"]))
        return request("music/export" if args.export else "music/plan", dict(**ctx, settings=settings))
    if cmd == "models":
        return request(
            "models?" + urlencode({"project": args.project, "verify": int(args.verify)}), timeout=600
        )
    if cmd == "model-default":
        return request("models/default", options(args, "task", "model", "project"))
    if cmd == "retry":
        job = request("retry", {"id": args.id})
        return job if args.no_wait else wait_for(job, args.timeout)
    if cmd in ("mix", "mixes", "select"):
        context = options(args, "id", "project")
        if cmd == "mixes":
            suffix = "/" + ident(args.version) if args.version else ""
            return request(
                "mixes/" + ident(args.id) + suffix + "?" + urlencode(options(args, "project"))
            )
        if cmd == "mix":
            recipe = json.loads(local_file(args.recipe).read_text("utf8"))
            return request("mix", dict(**context, recipe=recipe, note=args.note, parent=args.parent))
        original = args.version == "original"
        if original and args.reject:
            raise ValueError("不能退回原声")
        return request(
            "mix/select",
            dict(
                **context,
                version="" if original else ident(args.version),
                note=args.note,
                status="original" if original else "rejected" if args.reject else "approved",
            ),
        )
    if cmd == "deliver":
        manifest = json.loads(local_file(args.manifest).read_text("utf8"))
        if not isinstance(manifest, dict) or set(manifest) - {"items", "project", "changed_only"}:
            raise ValueError("交付清单只接受项目、交付项与差量选项")
        return request(
            "deliver", {**manifest, "apply": bool(args.apply), "token": args.apply}, timeout=600
        )
    if cmd in ("deliveries", "reviews"):
        return request(cmd + "?" + urlencode(options(args, "project")))
    if cmd == "review-import":
        return attach_review(args)
    if cmd == "review":
        return request("reviews/" + ident(args.id))
    if cmd == "review-note":
        return request("reviews/note", options(args, "id", "track", "text", "status", "time"))
    if cmd == "import":
        path = Path(os.environ.get("SB_CALLER", ".")) / Path(args.wav).expanduser()
        if not path.is_file() or path.suffix.lower() != ".wav":
            raise ValueError("请指定已有的 WAV 文件")
        if path.stat().st_size > 128 * 1024**2:
            raise ValueError("文件大于 128 MiB")
        query = urlencode(
            dict(
                title=args.title or path.stem[:80],
                project=args.project,
                collection=args.collection,
                parent=args.parent,
                ref=args.ref,
                usage=args.usage,
            ),
            doseq=True,
        )
        return request("import?" + query, path.read_bytes())
    if cmd in ("jobs", "history"):
        return request(cmd)
    if cmd == "projects":
        return request("summary")["projects"]
    if cmd == "status":
        return {**request("summary"), "inventory": request("models")}
    if cmd == "evidence":
        return request(f"items/{ident(args.id)}/evidence/{args.index}")
    if cmd == "show":
        return read_item(args.id, args.project)
    if cmd == "annotate":
        project = args.project if args.project is not None else read_item(args.id)["project"]
        data = options(args, "collection", "role", "action", "notes", "target", "rights")
        if args.tag is not None or args.clear_tags:
            data["tags"] = args.tag or []
        if not data:
            raise ValueError("请提供至少一个项目标注字段")
        return request("annotate", dict(id=args.id, project=project, data=data))
    if cmd in ("search", "list"):
        query = options(
            args,
            "project",
            "q",
            "field",
            "collection",
            "kind",
            "usage",
            "character",
            "scene",
            "profile",
            "model",
            "clip",
            "at",
            "tolerance",
            "limit",
            "offset",
            "order",
        )
        if args.favorites:
            query["favorite"] = 1
        if cmd == "search":
            return request("items?" + urlencode(query))
        # Preserve the list command's original array shape for local scripts.
        rows = []
        query["limit"] = args.limit if args.limit is not None else 100
        while True:
            page = request("items?" + urlencode(query))
            for item in page["items"]:
                item["path"] = str(HOME / "library" / (item["id"] + ".wav"))
            rows.extend(page["items"])
            query["offset"] += len(page["items"])
            if args.limit is not None or not page["items"] or query["offset"] >= page["total"]:
                break
        return rows
    if cmd == "translate":
        return request("translate", {"prompt": args.prompt})
    if cmd == "generate":
        job = request(
            "generate",
            options(
                args,
                "prompt",
                "caption",
                "task",
                "model",
                "bpm",
                "meter",
                "structure",
                "project",
                "title",
                "count",
                "duration",
                "seed",
                "steps",
                "collection",
                "profile",
                "emotion",
                "pace",
                "direction",
                "pronunciation",
                "performance",
                "protection",
                "contrast",
                "beats",
                "audition",
                "scene",
                "pause_ms",
                "split",
            ),
        )
        return job if args.no_wait else wait_for(job, args.timeout)
    if cmd == "job":
        return read_job(args.id)
    if cmd == "wait":
        return wait_for(read_job(args.id), args.timeout)
    if cmd == "cancel":
        return request("cancel", {"id": args.id})
    if cmd == "favorite":
        return request("update", {"id": args.id, "favorite": not args.off})
    if cmd == "update":
        payload = options(args, "id", "title", "project")
        if args.also:
            projects = [name.strip() for name in args.also]
            if not all(projects):
                raise ValueError("附加项目名不能为空，清空关联请用 --clear-also。")
            payload["projects"] = list(dict.fromkeys(projects))
        elif args.clear_also:
            payload["projects"] = []
        if len(payload) == 1:
            raise ValueError("请指定 --title、--project、--also 或 --clear-also。")
        return request("update", payload)
    if cmd == "export":
        settings = options(
            args, "start", "end", "fade_in", "fade_out", "normalize", "gain_db", "rate", "channels"
        )
        return request(
            "export", {**options(args, "id", "project", "name", "saved_edit"), "settings": settings}
        )


def parser():
    p = argparse.ArgumentParser(prog="soundbench", description="SoundBench 本地音效工作台 · JSON 接口")
    commands = p.add_subparsers(dest="cmd", required=True, title="命令")
    commands.add_parser("init", help="在外部数据目录初始化空工作区")
    commands.add_parser("verify", help="校验清单、索引和音频摘要")
    commands.add_parser("reindex", help="从工作区清单重建索引")
    commands.add_parser("backup", help="复制并校验工作区").add_argument("target")
    commands.add_parser("restore", help="从备份恢复到新的空工作区").add_argument("source")
    migration = commands.add_parser("migrate", help="只读预检旧版工作台，加 --apply 后复制到空工作区")
    migration.add_argument("source")
    migration.add_argument("--manifest", help="项目和原料关系映射")
    migration.add_argument("--evidence", help="复制清单列出的只读配方和制作记录")
    migration.add_argument("--state", help="旧工作台返回的状态快照")
    migration.add_argument("--apply", action="store_true")
    commands.add_parser("projects", help="列出项目")
    commands.add_parser("history", help="列出导出记录和路径")
    ingest = commands.add_parser("import", help="把本地 WAV 复制到素材库")
    ingest.add_argument("wav", help="WAV 路径")
    ingest.add_argument("--project", default="", help="项目名")
    ingest.add_argument("--title", help="素材名")
    ingest.add_argument("--parent", action="append", default=[], help="原料 ID，可重复")
    ingest.add_argument("--ref", action="append", default=[], help="配方相对路径或来源说明，可重复")
    ingest.add_argument(
        "--usage", choices=("import", "baseline", "game", "take", "source", "music"), default="import"
    )
    ingest.add_argument("--collection", default="", help="项目内分组")
    commands.add_parser("status", help="当前工作区统计与模型状态")
    evidence = commands.add_parser("evidence", help="按序号读取已归档的制作记录")
    evidence.add_argument("id")
    evidence.add_argument("index", type=int, help="从 0 开始")
    show = commands.add_parser("show", help="素材详情、原料、成品、事件与项目标注")
    show.add_argument("id")
    show.add_argument("--project")
    note = commands.add_parser("annotate", help="保存项目内的分组、角色、动作、标签、备注与用途")
    note.add_argument("id")
    for name in ("project", "collection", "role", "action", "notes", "target", "rights"):
        note.add_argument("--" + name)
    tags = note.add_mutually_exclusive_group()
    tags.add_argument("--tag", action="append", help="替换标签，可重复")
    tags.add_argument("--clear-tags", action="store_true")
    for name in ("search", "list"):
        paged = name == "search"
        listing = commands.add_parser(name, help="分页检索" if paged else "列出素材，默认返回全部")
        listing.add_argument("q", nargs="?", default="", help="查询文字")
        listing.add_argument(
            "--field",
            choices=(
                "all",
                "prompt",
                "seed",
                "id",
                "tags",
                "path",
                "event",
                "batch",
                "sha256",
                "prompt_id",
                "revision",
                "weights_sha256",
            ),
        )
        listing.add_argument("--project", help="关联项目，空字符串表示通用素材")
        listing.add_argument("--collection")
        listing.add_argument("--clip", help="复听片段编号")
        listing.add_argument("--at", type=float, help="复听时间点，秒")
        listing.add_argument("--tolerance", type=float, help="时间点前后允许误差，秒")
        listing.add_argument("--model", help="按保存的模型 ID 或已支持的简称筛选")
        listing.add_argument("--character", help="角色名，精确匹配全部版本")
        listing.add_argument("--profile", help="音色版本 ID")
        listing.add_argument("--scene", help="台词用途或旁白")
        listing.add_argument("--kind", choices=("import", "generated"))
        listing.add_argument(
            "--usage",
            choices=("source", "game", "take", "baseline", "import", "music", "voice", "narration"),
        )
        listing.add_argument("--favorites", action="store_true")
        listing.add_argument("--order", choices=("new", "old", "title"))
        listing.add_argument("--limit", type=int, default=50 if paged else None)
        listing.add_argument("--offset", type=int, default=0)
    commands.add_parser("translate", help="预览英文提示词").add_argument("prompt")
    hist = commands.add_parser("music-history", help="查看音乐标记和分段导出记录")
    song = commands.add_parser("music", help="预检、保存或导出音乐分段")
    for command in (song, hist):
        command.add_argument("id")
        command.add_argument("--project")
    for opt in ("start", "end", "grid", "gain-db", "crossfade-ms", "bpm"):
        song.add_argument("--" + opt, type=float)
    song.add_argument("--meter", choices=("2/4", "3/4", "4/4", "6/8", "free"))
    song.add_argument("--notes")
    song.add_argument("--reset", action="store_true", help="从全曲参数开始")
    action = song.add_mutually_exclusive_group()
    action.add_argument("--save", action="store_true")
    action.add_argument("--export", action="store_true")
    add_voice_commands(commands)
    add_model_commands(commands)
    mcp_cli.commands(commands)
    registry = commands.add_parser("models", help="列出本地模型、任务能力、修订和项目默认值")
    registry.add_argument("--project", default="")
    registry.add_argument("--verify", action="store_true", help="读取权重并与来源清单核对")
    default = commands.add_parser("model-default", help="设置项目默认模型，auto 恢复自动选择")
    default.add_argument("task", choices=("sfx", "music"))
    default.add_argument("model")
    default.add_argument("--project", default="")
    retry = commands.add_parser("retry", help="重试未完成的变体")
    retry.add_argument("id")
    retry.add_argument("--no-wait", action="store_true")
    gen = commands.add_parser("generate", help="生成音效、配乐、台词或旁白，默认等待完成")
    gen.add_argument("--task", choices=("sfx", "music", "voice", "narration"), default="sfx")
    add_line_options(gen)
    gen.add_argument("--model", help="模型标识或简称，默认沿用项目设置")
    gen.add_argument("--bpm", type=float, help="期望速度 30–240")
    gen.add_argument("--meter", choices=("2/4", "3/4", "4/4", "6/8", "free"))
    gen.add_argument("--structure", choices=("loop", "theme", "ambient"))
    gen.add_argument("prompt", help="中文或英文描述")
    gen.add_argument("--caption", help="手动指定发给模型的英文描述")
    gen.add_argument("--project", default="", help="归入项目，默认通用")
    gen.add_argument("--collection", help="项目内分组")
    gen.add_argument("--title", help="素材名称")
    gen.add_argument("--duration", type=float, help="音效 0.3–60 秒，音乐 4 秒起，最长时长见 models")
    gen.add_argument("--count", type=int, choices=range(1, 9), help="变体数量")
    gen.add_argument("--seed", type=int, help="指定起始种子，默认随机")
    gen.add_argument("--steps", type=int, help="音效或音乐推理步数，默认 8")
    gen.add_argument("--no-wait", action="store_true", help="返回任务信息，不等待生成")
    commands.add_parser("jobs", help="列出任务")
    commands.add_parser("job", help="查询任务").add_argument("id")
    commands.add_parser("cancel", help="请求取消任务").add_argument("id")
    wait = commands.add_parser("wait", help="等待任务并返回结果")
    wait.add_argument("id")
    for command in (gen, wait, retry):
        command.add_argument(
            "--timeout", type=int, default=1800, help="等待秒数，默认 1800，超时不取消"
        )
    favorite = commands.add_parser("favorite", help="收藏素材")
    favorite.add_argument("id")
    favorite.add_argument("--off", action="store_true", help="取消收藏")
    update = commands.add_parser("update", help="重命名或更改素材分类")
    update.add_argument("id")
    update.add_argument("--title", help="新名称")
    update.add_argument("--project", help="新项目，空字符串表示通用素材")
    links = update.add_mutually_exclusive_group()
    links.add_argument(
        "--also", action="append", metavar="NAME", help="设置关联项目，可重复指定多个项目"
    )
    links.add_argument("--clear-also", action="store_true", help="清空全部附加关联")
    export = commands.add_parser("export", help="导出 WAV")
    export.add_argument("id")
    export.add_argument("--saved-edit", action="store_true", help="取出该项目保存的剪辑，显式参数优先")
    export.add_argument("--name", help="导出文件名")
    export.add_argument("--project", help="导出项目，不改变原始素材分类")
    export.add_argument("--start", type=float, help="起点（秒）")
    export.add_argument("--end", type=float, help="终点（秒）")
    export.add_argument("--fade-in", type=float, help="淡入（毫秒）")
    export.add_argument("--fade-out", type=float, help="淡出（毫秒）")
    export.add_argument("--normalize", action="store_true", help="峰值归一化")
    export.add_argument("--gain-db", type=float, help="增益（dB）")
    export.add_argument("--channels", type=int, choices=(1, 2), help="声道数")
    export.add_argument("--rate", type=int, choices=(44100, 48000), help="采样率（Hz）")
    for action, desc in (
        ("mix", "从 JSON 保存合成候选"),
        ("mixes", "查看合成版本与配方"),
        ("select", "批准、退回或恢复原声"),
    ):
        tool = commands.add_parser(action, help=desc)
        tool.add_argument("id")
        tool.add_argument("--project")
        if action == "mix":
            tool.add_argument("recipe")
            tool.add_argument("--parent", default="")
        if action == "mixes":
            tool.add_argument("--version")
        if action == "select":
            tool.add_argument("version", help="版本 ID 或 original")
            tool.add_argument("--reject", action="store_true")
        if action != "mixes":
            tool.add_argument("--note", default="")
    delivery = commands.add_parser("deliver", help="批量交付预检，--apply 加预检 token 生成交付目录")
    delivery.add_argument("manifest")
    delivery.add_argument("--apply")
    commands.add_parser("deliveries", help="列出项目交付记录").add_argument("--project", default="")
    commands.add_parser("reviews", help="列出复听片段").add_argument("--project")
    review = commands.add_parser("review-import", help="导入视频与可选的复听轨道")
    review.add_argument("clip")
    review.add_argument("video")
    review.add_argument("--project", default="")
    review.add_argument("--title")
    review.add_argument("--fps", type=float, default=30)
    review.add_argument("--track", action="append", default=[], help="名称=文件.wav，可重复")
    commands.add_parser("review", help="读取片段和时间点意见").add_argument("id")
    comment = commands.add_parser("review-note", help="记录某一秒的意见与状态")
    comment.add_argument("id")
    comment.add_argument("--time", type=float, required=True)
    comment.add_argument("--text", default="")
    comment.add_argument("--track", type=int, default=-1)
    comment.add_argument("--status", choices=("note", "approved", "revise", "pending"), default="note")
    return p


def without_peaks(value):
    if isinstance(value, dict):
        return {k: without_peaks(v) for k, v in value.items() if k != "peaks"}
    if isinstance(value, list):
        return [without_peaks(v) for v in value]
    return value


def main():
    args = parser().parse_args()
    if args.cmd in ("init", "migrate", "verify", "reindex", "backup", "restore"):
        from . import transfer

        try:
            result = transfer.run(args)
        except (OSError, ValueError, TypeError, KeyError, AttributeError, RuntimeError) as error:
            result = {"ok": False, "errors": [str(error)]}
        print(json.dumps(result, ensure_ascii=False, allow_nan=False))
        return 0 if result["ok"] else 1
    try:
        result = run(args)
        print(json.dumps(without_peaks(result), ensure_ascii=False, allow_nan=False))
        if args.cmd == "model" and args.operation == "wait" and result["status"] != "done":
            return 1
        if args.cmd in ("generate", "wait", "retry") and result["status"] in ("error", "cancelled"):
            return 1
        return 0
    except (OSError, RuntimeError, ValueError, KeyError, subprocess.SubprocessError) as exc:
        print(json.dumps({"error": str(exc)}, ensure_ascii=False), file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        print('{"error":"已停止等待。请用 jobs 查看后台任务。"}', file=sys.stderr)
        return 130


if __name__ == "__main__":
    sys.exit(main())
