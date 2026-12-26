"""Short-lived, client-bound file handles. Never return server paths or filesystem parameters."""

import base64
import json
import re
import shutil
import threading
import time
from zipfile import ZipFile

from . import speech_output, voice_mix
from .records import digest, directory, ident, key, numeric, safe_path

MAX_BYTES = 256 * 1024**2
TTL = 15 * 60


class Downloads:
    def __init__(self, api):
        self.api = api
        self.db = api.db
        self.folder = directory(directory(self.db.runtime, "agents"), "downloads")
        self.lock = threading.RLock()
        self.entries = {}
        # A restart invalidates tickets. Only our own disposable copies are removed.
        for f in self.folder.iterdir():
            if re.fullmatch(r"[0-9a-f]{20}\.part", f.name) and f.is_file() and not f.is_symlink():
                f.unlink()

    def _path(self, uid):
        return safe_path(self.folder, ident(uid) + ".part")

    def _expire(self, client=None):
        for uid, row in list(self.entries.items()):
            if row["expires"] <= time.time() or row["client"] == client:
                self._path(uid).unlink(missing_ok=True)
                self.entries.pop(uid)

    def purge(self, client):
        with self.lock:
            self._expire(client)

    def resolve(self, token, uid, project=None):
        with self.lock:
            grant = self.api.keys.authenticate(token)
            self._expire()
            entry = self.entries.get(ident(uid))
            if (
                not entry
                or grant["id"] != entry["client"]
                or (
                    entry.get("library") is not None
                    and not self.api.libraries.allowed(grant, entry["library"])
                )
                or (entry.get("library") is None and entry["project"] not in grant["projects"])
                or (project is not None and entry["project"] != project)
            ):
                raise ValueError("下载已过期或不可用，请重新准备")
            file = self._path(uid)
            if file.stat().st_size != entry["bytes"]:
                raise ValueError("交付文件发生变化")
            return file, entry

    def chunk(self, token, project, download_id, offset, length=16384):
        with self.lock:
            path, entry = self.resolve(token, download_id, project)
            numeric(offset, 0, entry["bytes"], "偏移", True)
            numeric(length, 1, 32768, "长度", True)
            with path.open("rb") as f:
                f.seek(offset)
                data = f.read(length)
            end = offset + len(data)
            return dict(
                download_id=download_id,
                offset=offset,
                data=base64.b64encode(data).decode("ascii"),
                next_offset=end,
                eof=end == entry["bytes"],
            )

    def _sources(self, project, ids, storage=None):
        if (
            not isinstance(ids, list)
            or not 1 <= len(ids) <= 24
            or not all(isinstance(i, str) for i in ids)
            or len(set(ids)) != len(ids)
        ):
            raise ValueError("请选择 1 到 24 项不同的素材")
        outputs = []
        size = 0
        for uid in ids:
            if storage:
                item, path = self.api.libraries.source(*storage, uid)
            else:
                item = self.api.asset(project, uid)
                path = self.db.source(uid)
            size += path.stat().st_size
            if size > MAX_BYTES or digest(path) != item["sha256"]:
                raise ValueError("素材校验不符或总大小超过 256 MiB")
            outputs.append((item, path))
        return outputs

    def _bundle(self, target, project, ids, storage=None):
        sources = self._sources(project, ids, storage)
        rows = []
        with ZipFile(target, "x") as z:
            for item, path in sources:
                uid = item["id"]
                name = "audio/" + uid + ".wav"
                z.write(path, name)
                row = dict(
                    id=uid,
                    title=item["title"],
                    sha256=item["sha256"],
                    file=name,
                    duration=item["duration"],
                )
                if "speech" in item:
                    speech_output.validate(item)
                    row["subtitles"] = "subtitles/" + uid + ".srt"
                    z.writestr(row["subtitles"], speech_output.subtitles(item))
                rows.append(row)
            z.writestr(
                "manifest.json",
                json.dumps(dict(schema=1, project=project, items=rows), ensure_ascii=False, indent=2),
            )

    def _mix(self, project, args):
        mode = args.pop("mode", "mix")
        self.api.asset(project, args["id"])
        layers = args["layers"]
        if not isinstance(layers, list) or not 1 <= len(layers) <= 6:
            raise ValueError("请选择 1 至 6 条背景")
        for row in layers:
            if not isinstance(row, dict):
                raise ValueError("背景轨无效")
            self.api.asset(project, row.get("id"))
        return voice_mix.preview(self.db, dict(args, project=project), mode)

    def adopt(self, token, library, path, ticket):
        # Keep a private copy. A peer restart or cleanup cannot replace this handle.
        return self.prepare(token, None, "peer", dict(library=library, source=path, ticket=ticket))

    def prepare(self, token, project, tool, args):
        with self.lock:
            grant = self.api.keys.authenticate(token)
            self._expire()
            if len(self.entries) >= 96:
                raise ValueError("临时下载空间已满，请稍后再试")
            uid = key()
            target = self._path(uid)
            try:
                storage = None
                if tool == "download_library":
                    storage = (grant, args["library"])
                    if isinstance(args["ids"], list) and len(args["ids"]) == 1:
                        tool = "download_asset"
                        args["id"] = args["ids"][0]
                    else:
                        tool = "download_bundle"
                if tool == "peer":
                    path = args["source"]
                    if not path.is_file() or path.stat().st_size > MAX_BYTES:
                        raise ValueError("目标工作台交付文件不可用")
                    with path.open("rb") as src, target.open("xb") as out:
                        shutil.copyfileobj(src, out)
                    if digest(target) != args["ticket"]["sha256"]:
                        raise ValueError("目标工作台交付校验失败")
                    filename = uid + (".zip" if args["ticket"]["filename"].endswith(".zip") else ".wav")
                elif tool == "download_bundle":
                    self._bundle(target, project, args["ids"], storage)
                    filename = uid + ".zip"
                elif tool == "download_asset":
                    item, path = self._sources(project, [args["id"]], storage)[0]
                    with path.open("rb") as src, target.open("xb") as out:
                        shutil.copyfileobj(src, out)
                    if digest(target) != item["sha256"]:
                        raise ValueError("素材摘要已改变")
                    filename = item["id"] + ".wav"
                else:
                    clip = self._mix(project, args)
                    with target.open("xb") as out:
                        out.write(clip)
                    filename = uid + ".wav"
                size = target.stat().st_size
                if size > MAX_BYTES:
                    raise ValueError("文件超过 256 MiB，请减小批次")
                if size + sum(t["bytes"] for t in self.entries.values()) > 512 * 1024**2:
                    raise ValueError("临时下载空间已满，请稍后再试")
                self.api.keys.authenticate(token)
                ticket = dict(
                    download_id=uid,
                    filename=filename,
                    bytes=size,
                    sha256=digest(target),
                    expires=min(int(time.time()) + TTL, grant["expires"]),
                    path="/files/" + uid,
                )
                self.entries[uid] = dict(
                    ticket, client=grant["id"], project=project, library=args.get("library")
                )
                return ticket
            except Exception:
                target.unlink(missing_ok=True)
                raise
