"""Project review reels. Files are copied once, playback uses workspace IDs and byte ranges."""

from __future__ import annotations

import json
import re
import struct
from copy import deepcopy

from . import dsp
from .production import as_record, folder, publish, seal, subdirs, unseal
from .records import category, digest, ident, key, now, numeric, safe_path, text

MAX_VIDEO = 1024**3
TRACKS = 6
MIMES = {"mp4": "video/mp4", "webm": "video/webm"}


def stream_range(header, size):
    match = re.fullmatch(r"bytes=(\d*)-(\d*)", header)
    if not match:
        raise ValueError("只支持单段范围")
    start, end = match.groups()
    if not start:
        start = max(0, size - int(end))
        end = size - 1
    else:
        start = int(start)
        end = min(int(end), size - 1) if end else size - 1
    if start > end:
        raise ValueError("范围超出文件")
    return start, end


def _copy(reader, size, path):
    with path.open("xb") as dst:
        while size:
            block = reader.read(min(1048576, size))
            if not block:
                raise ValueError("文件上传中断")
            dst.write(block)
            size -= len(block)
    return digest(path)


def _header(reader, total):
    if not 5 <= total <= MAX_VIDEO + TRACKS * dsp.MAX_BYTES + 65540:
        raise ValueError("复听上传长度无效")
    raw = reader.read(4)
    if len(raw) != 4:
        raise ValueError("缺少上传描述")
    n = struct.unpack(">I", raw)[0]
    if not 2 <= n <= min(65536, total - 4):
        raise ValueError("无效的复听描述")
    data = json.loads(reader.read(n))
    if not isinstance(data, dict) or not isinstance(data.get("ext"), str) or data["ext"] not in MIMES:
        raise ValueError("仅支持 MP4 或 WebM 复听视频")
    clip = text(data.get("clip"), 120)
    size = numeric(data.get("video_size"), 12, MAX_VIDEO, "视频字节数", True)
    tracks = data.get("tracks", [])
    if not isinstance(tracks, list) or len(tracks) > TRACKS:
        raise ValueError("最多六条复听轨")
    options = []
    for t in tracks:
        if not isinstance(t, dict):
            raise ValueError("音轨无效")
        label = text(t.get("label"), 100)
        if label in {v["label"] for v in options}:
            raise ValueError("音轨名重复")
        options.append(
            dict(label=label, size=numeric(t.get("size"), 44, dsp.MAX_BYTES, "音轨字节数", True))
        )
    if 4 + n + size + sum(t["size"] for t in options) != total:
        raise ValueError("音轨或视频的声明长度不符")
    return as_record(
        dict(
            id=key(),
            project=category(data.get("project")),
            clip=clip,
            title=text(data.get("title") or clip, 120),
            ext=data["ext"],
            fps=numeric(data.get("fps", 30), 1, 240, "帧率"),
            video_size=size,
            tracks=options,
        )
    )


class Reviews:
    def __init__(self, db):
        self.db = db
        self.reels = {}
        self.notes = {}
        self.keys = set()
        for project in db.registry.by_id.values():
            try:
                for p in subdirs(folder(db, project, "reviews")):
                    r = unseal(p / "media.json")
                    if (
                        r["id"] != ident(p.name)
                        or r["project"] != project
                        or r["project_id"] != db.registry.pid(project)
                        or r["ext"] not in MIMES
                        or r["id"] in self.reels
                    ):
                        raise ValueError("复听清单与项目不符")
                    notes = safe_path(p, "notes.json")
                    values = unseal(notes)["notes"] if notes.exists() else []
                    if not isinstance(values, list):
                        raise ValueError("复听意见损坏")
                    self._register(r, values)
            except (TypeError, OSError, ValueError, KeyError, AttributeError) as exc:
                db.warnings.append(f"项目 {project} 复听资料异常 · {exc}")

    def _register(self, row, notes):
        k = (row["project"], row["clip"].casefold())
        if k in self.keys:
            raise ValueError("项目内片段编号重复")
        self.keys.add(k)
        self.reels[row["id"]] = row
        self.notes[row["id"]] = notes
        self.db.clip_titles.setdefault(row["clip"], row["title"])

    def _root(self, row):
        return safe_path(folder(self.db, row["project"], "reviews"), ident(row["id"]))

    def _find(self, uid):
        try:
            return self.reels[ident(uid)]
        except KeyError:
            raise ValueError("复听片段不存在") from None

    def receive(self, reader, size):
        r = _header(reader, size)
        project = r["project"]
        with self.db.render_lock:
            if (project, r["clip"].casefold()) in self.keys:
                raise ValueError("已有同编号片段，请另取编号")
            root = folder(self.db, project, "reviews", write=True)
            r["project_id"] = self.db.registry.pid(project)
            with publish(root, r["id"]) as stage:
                video = stage / ("video." + r["ext"])
                r["sha256"] = _copy(reader, r["video_size"], video)
                with video.open("rb") as f:
                    header = f.read(12)
                if not (
                    header[4:8] == b"ftyp"
                    if r["ext"] == "mp4"
                    else header[:4] == bytes.fromhex("1a45dfa3")
                ):
                    raise ValueError("视频文件头与格式不符")
                for i, t in enumerate(r["tracks"]):
                    p = stage / f"{i}.wav"
                    t["sha256"] = _copy(reader, t["size"], p)
                    t.update(dsp.analyze(p))
                seal(stage / "media.json", r)
            with self.db.lock:
                self._register(r, [])
                self.db.touch()
                return deepcopy(r)

    def _summary(self, row):
        notes = self.notes[row["id"]]
        status = next((n["status"] for n in reversed(notes) if n["status"] != "note"), "pending")
        return dict(
            id=row["id"],
            clip=row["clip"],
            title=row["title"],
            project=row["project"],
            fps=row["fps"],
            status=status,
            note_count=len(notes),
            track_count=len(row["tracks"]),
        )

    def list(self, project=None):
        with self.db.lock:
            order = {key: i for i, key in enumerate(self.db.clip_titles)}
            return [
                self._summary(r)
                for r in sorted(self.reels.values(), key=lambda r: order.get(r["clip"], 1000000))
                if project is None or r["project"] == project
            ]

    def detail(self, uid):
        with self.db.lock:
            row = self._find(uid)
            names = self.db.registry.data[row["project"]]
            events = []
            beds = []
            for asset, meta in names.items():
                item = self.db.items.get(asset)
                if not item or row["project"] not in [item["project"], *item["projects"]]:
                    continue
                for e in meta.get("events", []):
                    if e["clip"].casefold() == row["clip"].casefold():
                        events.append(dict(**e, id=asset, title=item["title"]))
                if row["clip"] in meta.get("beds", []):
                    beds.append(dict(id=asset, title=item["title"]))
            events.sort(key=lambda v: (v["time"], v["cue"]))
            info = dict(
                **self._summary(row),
                tracks=row["tracks"],
                notes=self.notes[uid],
                events=events,
                beds=beds,
            )
            return deepcopy(info)

    def note(self, data):
        with self.db.lock:
            r = self._find(data.get("id"))
            status = data.get("status", "note")
            if status not in ("approved", "revise", "note", "pending"):
                raise ValueError("请选择复听结论")
            track = numeric(data.get("track", -1), -1, len(r["tracks"]) - 1, "音轨", True)
            sec = numeric(data.get("time"), 0, 86400, "时间")
            comment = text(data.get("text", ""), 1200, status == "note")
            row = dict(id=key(), created=now(), time=sec, track=track, status=status, text=comment)
            values = [*self.notes[r["id"]], row]
            seal(safe_path(self._root(r), "notes.json"), dict(notes=values))
            self.notes[r["id"]] = values
            self.db.touch()
            return self.detail(r["id"])

    def media(self, uid, part):
        r = self._find(uid)
        if part == "video":
            name = "video." + r["ext"]
            mime = MIMES[r["ext"]]
        else:
            if part not in [str(i) for i in range(len(r["tracks"]))]:
                raise ValueError("复听轨不存在")
            name = part + ".wav"
            mime = "audio/wav"
        path = safe_path(self._root(r), name)
        if not path.is_file():
            raise ValueError("缺少复听文件")
        return path, mime

    def verify(self):
        errors = []
        for uid, r in self.reels.items():
            try:
                if unseal(self._root(r) / "media.json") != r:
                    raise ValueError("清单异常")
                for i, t in [("video", r), *enumerate(r["tracks"])]:
                    if digest(self.media(uid, str(i))[0]) != t["sha256"]:
                        raise ValueError("媒体摘要异常")
            except (TypeError, OSError, ValueError, KeyError) as exc:
                errors.append(f"片段 {uid} · {exc}")
        return errors
