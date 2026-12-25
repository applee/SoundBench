"""Portable records. Audio and JSON are authoritative, never SQLite."""

from __future__ import annotations

import json
import os
import re
import unicodedata
from datetime import datetime
from hashlib import file_digest
from pathlib import Path
from uuid import uuid4

SCHEMA = 1
COMMON = "通用素材"
BASE = Path(__file__).resolve().parent.parent


def now():
    return datetime.now().astimezone().isoformat(timespec="milliseconds")


def key():
    return uuid4().hex[:20]


def ident(value):
    if not isinstance(value, str) or not re.fullmatch("[0-9a-f]{20}", value):
        raise ValueError("无效的记录 ID")
    return value


def digest(path):
    with path.open("rb") as f:
        return file_digest(f, "sha256").hexdigest()


def write_json(path, data):
    raw = json.dumps(data, ensure_ascii=False, indent=2, allow_nan=False)
    tmp = path.with_suffix("." + key() + ".part")
    try:
        with tmp.open("x", encoding="utf8") as out:
            out.write(raw + "\n")
            out.flush()
            os.fsync(out.fileno())
        tmp.replace(path)
    finally:
        tmp.unlink(missing_ok=True)


def read_json(path):
    if path.is_symlink():
        raise ValueError("不读取符号链接")
    return json.loads(path.read_text("utf8"))


def text(raw, maximum=1024, required=True):
    if not isinstance(raw, str) or "\x00" in raw or len(raw) > maximum:
        raise ValueError(f"请输入不超过 {maximum} 个字符的文字")
    result = unicodedata.normalize("NFC", raw.strip())
    if not result and required:
        raise ValueError("请输入内容")
    return result


def filename(raw):
    name = text(raw, 64)
    if name.startswith(".") or re.search(r'[/\\:\x00-\x1f<>|?*"]', name) or name.endswith("."):
        raise ValueError("名称不能以点开头或结尾，也不能包含路径或特殊符号")
    return name


def category(raw):
    name = text(raw, 64, False)
    if name in ("", COMMON):
        return ""
    if name in ("全部项目", "全部素材", "新建项目"):
        raise ValueError("请换一个项目名称")
    return filename(name)


def label(prompt):
    parts = re.split(r"[，、。？！,.!\n;；]", prompt)
    return (parts[0].strip() or prompt)[:25]


def numeric(value, lo, hi, label, integer=False):
    if type(value) not in (float, int) or (integer and type(value) is not int) or not lo <= value <= hi:
        raise ValueError(f"{label}范围为 {lo} 到 {hi}")
    return value


def safe_path(parent, child):
    p = parent / child
    if p.is_symlink() or p.resolve().parent != parent.resolve():
        raise ValueError("路径不在工作台内")
    return p


def directory(parent, name):
    folder = safe_path(parent, name)
    folder.mkdir(exist_ok=True)
    return folder


def strings(values, limit=100, width=64):
    if not isinstance(values, list) or len(values) > limit:
        raise ValueError(f"列表最多允许 {limit} 项")
    return list(dict.fromkeys(text(x, width) for x in values))


def evidence_path(folder, name):
    """Recipe paths are allow-listed relative text files, never executable operations."""
    parts = text(name, 1024).split("/")
    if (
        folder.is_symlink()
        or not folder.is_dir()
        or any(not p or p in (".", "..") or "\\" in p or ":" in p for p in parts)
    ):
        raise ValueError(f"无效的制作记录路径 {name}")
    path = folder
    for part in parts:
        path = safe_path(path, part)
    if (
        not path.is_file()
        or path.suffix.lower() not in (".json", ".jsonl", ".txt", ".md", ".py")
        or path.stat().st_size > 2 * 1024**2
    ):
        raise ValueError(f"制作记录需为不超过 2 MiB 的文本 {name}")
    return path


def validate_record(item, path):
    if not isinstance(item, dict) or ident(item["id"]) != path.stem:
        raise ValueError("素材 ID 与文件名不符")
    audio = path.with_suffix(".wav")
    if audio.is_symlink() or not audio.is_file() or audio.stat().st_size < 44:
        raise ValueError("缺少本地 WAV 原件")
    text(item["title"], 80)
    text(item["created"])
    if item.get("type") in ("voice", "narration") or "speech" in item:
        from .speech_output import validate

        validate(item)
    if "music" in item and not isinstance(item["music"], dict):
        raise ValueError("配乐参数无效")
    for attr in ("model", "revision", "weights_sha256"):
        if item.get(attr) is not None:
            text(item[attr], 512, False)
    text(item["prompt"], 1600, False)
    text(item["caption"], 2000, False)
    if item["kind"] not in ("generated", "import") or type(item["favorite"]) is not bool:
        raise ValueError("素材类型或收藏标记无效")
    if not isinstance(item["peaks"], list) or len(item["peaks"]) != 240:
        raise ValueError("波形数据无效")
    for peak in item["peaks"]:
        numeric(peak, 0, 1, "波形")
    numeric(item["duration"], 0, 380, "时长")
    numeric(item["peak_db"], -200, 10, "峰值")
    numeric(item["sample_rate"], 8000, 192000, "采样率")
    numeric(item["channels"], 1, 2, "声道", True)
    if item.get("seed") is not None:
        numeric(item["seed"], 0, 2**32 - 1, "种子", True)


def provenance(item):
    parents = [ident(p) for p in strings(item.get("parents", []), 500)]
    if item["id"] in parents:
        raise ValueError("原料不能引用自身")
    item["parents"] = parents
    item["refs"] = strings(item.get("refs", []), 500, 1024)
    item.setdefault("type", "source" if item["kind"] == "generated" else "import")
    if item["type"] not in (
        "source",
        "import",
        "take",
        "game",
        "baseline",
        "music",
        "voice",
        "narration",
    ):
        raise ValueError("未知的用途分类")


def edit_settings(values, duration):
    if not isinstance(values, dict):
        raise ValueError("剪辑设置无效")
    ranges = {
        "start": (0, duration),
        "end": (0, duration + 0.0005),
        "gain_db": (-24, 12),
        "fade_in": (0, 120000),
        "fade_out": (0, 120000),
    }
    for field, value in values.items():
        if field in ranges:
            numeric(value, *ranges[field], field)
        elif field == "normalize" and isinstance(value, bool):
            continue
        elif (
            field in ("rate", "channels")
            and type(value) is int
            and value in ((0, 44100, 48000) if field == "rate" else (0, 1, 2))
        ):
            continue
        else:
            raise ValueError(f"无效的剪辑设置 {field}")
    if values.get("start", 0) >= values.get("end", duration):
        raise ValueError("请检查选区起止时间")
    return values.copy()


def annotation(changes, duration):
    """All editable and delivery data here is scoped to one project."""
    if not isinstance(changes, dict):
        raise ValueError("项目标注需要对象参数")
    result = {}
    for name, raw in changes.items():
        if name in ("collection", "action", "role", "notes", "target", "rights"):
            result[name] = text(raw, 2048 if name in ("notes", "target", "rights") else 80, False)
        elif name in ("tags", "beds"):
            result[name] = strings(raw, 500 if name == "beds" else 50, 120)
        elif name == "events":
            if not isinstance(raw, list) or len(raw) > 50000:
                raise ValueError("事件列表无效")
            events = []
            for event in raw:
                if not isinstance(event, dict):
                    raise ValueError("事件无效")
                row = dict(
                    clip=text(event.get("clip"), 120),
                    cue=text(event.get("cue"), 200),
                    time=numeric(event.get("time"), 0, 1e8, "事件秒数"),
                )
                if "frame" in event:
                    row["frame"] = numeric(event["frame"], 0, 10**10, "帧数", True)
                if "pad" in event:
                    row["pad"] = numeric(event["pad"], -1e6, 1e6, "补偿")
                events.append(row)
            result[name] = events
        elif name == "edit":
            result[name] = edit_settings(raw, duration) if raw else {}
        else:
            raise ValueError("未知的项目字段 " + name)
    return result
