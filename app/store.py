"""Shared, immutable WAV files. Edits and usage belong to a project, never a WAV."""

from __future__ import annotations

import re
import sqlite3
import tempfile
from copy import deepcopy
from hashlib import sha256
from pathlib import Path
from threading import RLock
from time import time_ns

from . import dsp
from .catalog import Catalog, prompt_id
from .music import Music
from .production import Production
from .projects import Projects
from .records import (
    BASE,
    COMMON,
    SCHEMA,
    annotation,
    category,
    digest,
    directory,
    evidence_path,
    filename,
    ident,
    key,
    now,
    numeric,
    provenance,
    read_json,
    safe_path,
    text,
    validate_record,
    write_json,
)
from .reviews import Reviews


class Studio:
    def __init__(self, root):
        self.root = Path(root).expanduser().absolute()
        if self.root.is_symlink() or self.root.resolve().is_relative_to(BASE):
            raise ValueError("请把数据目录放在源码目录之外，且不要使用符号链接")
        self.root = self.root.resolve()
        marker = self.root / "workspace.json"
        if not marker.exists():
            if any(self.root.iterdir()):
                raise ValueError("目录已有文件。请指定空目录，旧库请使用 migrate 复制")
            write_json(marker, dict(schema=SCHEMA, app="SoundBench", id=key(), created=now()))
        self.workspace = read_json(marker)
        if self.workspace.get("schema") != SCHEMA or self.workspace.get("app") != "SoundBench":
            raise ValueError("无法识别此工作区版本")
        self.workspace_id = ident(self.workspace["id"])
        self.library = directory(self.root, "library")
        self.exports = directory(self.root, "exports")
        self.runtime = directory(self.root, "runtime")
        self.lock = RLock()
        self.render_lock = RLock()
        self.version = str(time_ns())
        self.items = {}
        self.history = {}
        self.jobs = {}
        self.warnings = []
        self.registry = Projects(self.root, self.warnings)
        self._load_items()
        self.registry.load_annotations(self.items)
        self._load_exports()
        self.job_folder = directory(self.root, "jobs")
        self.clip_titles = {}
        self.evidence_hashes = {}
        self._load_jobs()
        self.index = Catalog(self.root)
        self.index.sync(self._records())
        self.production = Production(self)
        self.music = Music(self)
        self.reviews = Reviews(self)

    @property
    def projects(self):
        return list(self.registry.records)

    def _records(self):
        return [(item, self.registry.views(item)) for item in self.items.values()]

    def _load_items(self):
        for meta in self.library.glob("*.json"):
            try:
                item = read_json(meta)
                validate_record(item, meta)
                if item["schema"] != SCHEMA or not re.fullmatch("[0-9a-f]{64}", item["sha256"]):
                    raise ValueError("版本或文件摘要无效")
                provenance(item)
                self.registry.resolve(item)
                self.items[item["id"]] = item
            except (KeyError, TypeError, ValueError, OSError) as exc:
                self.warnings.append(f"无法读取素材 {meta.name} · {exc}")
        for audio in self.library.glob("*.wav"):
            if not audio.with_suffix(".json").exists():
                self.warnings.append(f"缺少清单 {audio.name}")
        for item in self.items.values():
            for parent in item["parents"]:
                if parent not in self.items:
                    self.warnings.append(f"{item['id']} 缺少原料 {parent}")

    def _load_exports(self):
        for folder in self.exports.iterdir():
            if folder.is_symlink():
                self.warnings.append(f"导出目录不可使用链接 {folder.name}")
                continue
            for meta in folder.glob("*.json"):
                try:
                    rec = read_json(meta)
                    wav = meta.with_suffix(".wav")
                    if rec.get("app") != "SoundBench" or wav.is_symlink() or not wav.is_file():
                        raise ValueError("缺少导出文件或未知记录")
                    ident(rec["id"])
                    for field in ("item_id", "name", "created", "project", "settings"):
                        if field not in rec:
                            raise ValueError(f"缺少 {field}")
                    numeric(rec["settings"]["duration"], 0, dsp.MAX_SECONDS, "时长")
                    rec.update(path=str(wav), metadata=str(meta))
                    self.history[rec["id"]] = rec
                except (KeyError, TypeError, ValueError, OSError, AttributeError) as exc:
                    self.warnings.append(f"无法读取导出记录 {meta.name} · {exc}")

    def _load_jobs(self):
        archive = self.root / "archive" / "legacy"
        if archive.exists():
            if not archive.resolve().is_relative_to(self.root):
                raise ValueError("无效的来源档案路径")
            try:
                if (archive / "receipt.json").is_file():
                    archived = read_json(archive / "receipt.json")["archive"]
                    self.evidence_hashes = {
                        k.removeprefix("evidence/"): v
                        for k, v in archived.items()
                        if k.startswith("evidence/")
                    }
                if (archive / "mapping.json").is_file():
                    context = read_json(archive / "mapping.json").get("context", {})
                    self.clip_titles = {
                        k: str(v.get("title", "")) for k, v in context.get("clips", {}).items()
                    }
                if (archive / "state.json").is_file():
                    for job in read_json(archive / "state.json")["jobs"]:
                        ident(job["id"])
                        job["archived"] = True
                        if job["status"] in ("running", "queued"):
                            job.update(status="error", error="旧工作台的任务快照，未在此处重新运行")
                        self.jobs[job["id"]] = job
            except (ValueError, OSError, KeyError, TypeError, AttributeError) as exc:
                self.warnings.append(f"旧任务档案无法读取 · {exc}")
        for path in self.job_folder.glob("*.json"):
            try:
                job = read_json(path)
                if ident(job["id"]) != path.stem or not isinstance(job["ids"], list):
                    raise ValueError("任务内容无效")
                if job["status"] in ("running", "queued"):
                    # Covers a crash between saving the WAV sidecar and updating the batch.
                    finished = sorted(
                        (r for r in self.items.values() if r.get("batch") == job["id"]),
                        key=lambda r: r.get("variant", 0),
                    )
                    ids = list(dict.fromkeys(job["ids"] + [r["id"] for r in finished]))
                    done = len(ids) == job["count"]
                    job.update(
                        ids=ids,
                        done=len(ids),
                        status="done" if done else "error",
                        error="" if done else "上次运行中断，已保留完成的素材",
                    )
                    write_json(path, job)
                self.jobs[job["id"]] = job
            except (ValueError, OSError, KeyError, TypeError) as exc:
                self.warnings.append(f"任务 {path.name} 无法读取 · {exc}")
        self.jobs = dict(sorted(self.jobs.items(), key=lambda pair: pair[1].get("created", "")))

    def save_job(self, job):
        with self.lock:
            write_json(safe_path(self.job_folder, ident(job["id"]) + ".json"), job)
            self.jobs[job["id"]] = job
            self.touch()

    def touch(self):
        self.version = str(time_ns())

    def _history(self):
        keys = ("id", "item_id", "project", "name", "created", "path", "metadata", "settings")
        return [
            {**{k: r[k] for k in keys}, "edit_project": r.get("edit_project")}
            for r in sorted(self.history.values(), key=lambda r: r["created"], reverse=True)
        ]

    def summary(self, since="", compact=False):
        with self.lock:
            if since == self.version:
                return {"version": self.version}
            jobs = list(reversed(self.jobs.values()))
            history = self._history()
            if compact:
                jobs = [
                    j
                    for n, j in enumerate(jobs)
                    if (n < 6 and not j.get("archived")) or j["status"] in ("queued", "running")
                ]
                history = history[:6]
            return dict(
                review_count=len(self.reviews.reels),
                job_count=len(self.jobs),
                history_count=len(self.history),
                clips=self.clip_titles,
                app="SoundBench",
                workspace=self.workspace_id,
                version=self.version,
                projects=self.projects,
                project_ids={p: self.registry.pid(p) for p in self.projects},
                warnings=self.warnings[:],
                facets=self.index.facets(),
                jobs=deepcopy(jobs),
                history=history,
            )

    def snapshot(self, since=""):
        """Compatibility endpoint for earlier local scripts. The UI uses pages."""
        with self.lock:
            data = self.summary(since)
            if since != self.version:
                data["items"] = [
                    dict(it, path=str(self.library / (it["id"] + ".wav")))
                    for it in sorted(
                        self.items.values(), key=lambda it: (it["created"], it["id"]), reverse=True
                    )
                ]
            return data

    def enroll(self, project):
        name = category(project)
        with self.lock:
            if self.registry.ensure([name]):
                self.touch()
        return name

    def get(self, item_id):
        with self.lock:
            if not isinstance(item_id, str) or item_id not in self.items:
                raise ValueError("未找到此素材")
            return deepcopy(self.items[item_id])

    def source(self, item_id):
        return safe_path(self.library, self.get(item_id)["id"] + ".wav")

    def _record(self, item):
        return {k: v for k, v in item.items() if k not in ("project", "projects")}

    def _changed(self, item):
        self.touch()
        try:
            self.index.update(item, self.registry.views(item))
        except sqlite3.DatabaseError:
            self.reindex()

    def reindex(self):
        with self.lock:
            self.index.rebuild(self._records())
            self.touch()
            return {"items": len(self.items), "fts5": self.index.fts, "warnings": self.warnings[:]}

    def save(self, item):
        with self.lock:
            self.registry.bind(item)
            path = safe_path(self.library, ident(item["id"]) + ".json")
            validate_record(item, path)
            write_json(path, self._record(item))
            self.items[item["id"]] = item
            self._changed(item)
            return deepcopy(item)

    def add(self, src, props):
        allowed = {
            "title",
            "project",
            "projects",
            "kind",
            "prompt",
            "caption",
            "seed",
            "steps",
            "model",
            "revision",
            "variant",
            "batch",
            "mlx_audio",
            "elapsed_s",
            "device",
            "type",
            "parents",
            "refs",
            "favorite",
            "requested_duration",
            "engine",
            "weights_sha256",
            "model_files",
            "task",
            "base_caption",
            "music",
            "speech",
            "retry_of",
            "voice_batch",
        }
        if set(props) - allowed:
            raise ValueError("导入字段无效")
        item = dict(
            prompt="",
            caption="",
            project="",
            projects=[],
            favorite=False,
            seed=None,
            steps=None,
            created=now(),
            kind="import",
            id=key(),
            schema=SCHEMA,
        )
        item.update(props)
        item["title"] = text(item.get("title"), 80)
        provenance(item)
        for parent in item["parents"]:
            self.get(parent)
        dest = safe_path(self.library, item["id"] + ".wav")
        meta = safe_path(self.library, item["id"] + ".json")
        if dest.exists() or meta.exists():
            raise ValueError("素材 ID 已存在")
        try:
            stats = dsp.import_wav(src, dest)
            stats["peaks"] = [round(x, 4) for x in stats["peaks"]]
            item.update(stats, sha256=digest(dest))
            return self.save(item)
        finally:
            if not meta.exists():
                dest.unlink(missing_ok=True)

    def update(self, data):
        with self.lock:
            item = self.get(data.get("id"))
            if "favorite" in data:
                if type(data["favorite"]) is not bool:
                    raise ValueError("收藏选项无效")
                item["favorite"] = data["favorite"]
            if "title" in data:
                item["title"] = text(data["title"], 80)
            if "speech" in item and category(data.get("project", item["project"])) != item["project"]:
                raise ValueError("配音需保留原音色所属的主项目，请改用关联项目")
            for name in ("project", "projects"):
                if name in data:
                    item[name] = data[name]
            return self.save(item)

    def annotate(self, item_id, project, changes):
        with self.lock:
            item = self.get(item_id)
            project = category(project)
            if project not in (item["project"], *item["projects"]):
                raise ValueError("请先将素材关联到此项目")
            values = annotation(changes, item["duration"])
            result = self.registry.put(item_id, project, values)
            self._changed(item)
            return result

    @staticmethod
    def _link(item):
        keys = ("id", "title", "seed", "type", "kind", "duration", "project", "prompt", "caption")
        return {k: item.get(k) for k in keys}

    def detail(self, item_id, project=None):
        with self.lock:
            item = self.get(item_id)
            project = item["project"] if project is None else category(project)
            views = dict(self.registry.views(item))
            if project not in views:
                raise ValueError("此素材未关联到所选项目")
            item.update(deepcopy(views[project]), view_project=project, path=str(self.source(item_id)))
            item["prompt_id"] = prompt_id(item)
            item["prompt_count"] = self.index.pair_count(item["prompt_id"])
            item["archived_refs"] = [
                i for i, name in enumerate(item["refs"]) if name in self.evidence_hashes
            ]
            item["sources"] = [
                self._link(self.items[p])
                if p in self.items
                else dict(id=p, title="原料缺失", missing=True)
                for p in item["parents"]
            ]
            item["outputs"] = [self._link(self.items[k]) for k in self.index.references(item_id)]
            item.update(
                self.production.info(item_id, project),
                mix_uses=self.production.references(item_id, project),
            )
            return item

    def evidence(self, item_id, index):
        item = self.get(item_id)
        numeric(index, 0, len(item["refs"]) - 1, "制作记录序号", True)
        name = item["refs"][index]
        if name not in self.evidence_hashes:
            raise ValueError("未归档此制作记录")
        folder = self.root / "archive" / "legacy" / "evidence"
        if not folder.resolve().is_relative_to(self.root):
            raise ValueError("制作记录不在本地工作区内")
        path = evidence_path(folder, name)
        raw = path.read_bytes()
        checksum = sha256(raw).hexdigest()
        if checksum != self.evidence_hashes[name]:
            raise ValueError("制作记录摘要不符，请检查备份")
        return dict(name=name, sha256=checksum, text=raw.decode("utf8"))

    def search(self, **params):
        with self.lock:
            total, rows = self.index.find(**params)
            page = []
            for asset, priority, outputs in rows:
                item = self.items[asset]
                project, info = self.registry.views(item)[priority]
                row = {k: v for k, v in item.items() if k not in ("peaks", "refs", "parents")}
                row.update(
                    {
                        k: v
                        for k, v in info.items()
                        if k in ("collection", "role", "action", "tags", "target")
                    }
                )
                row.update(
                    view_project=project,
                    source_count=len(item["parents"]),
                    output_count=outputs,
                    event_count=len(info.get("events", [])),
                    bed_count=len(info.get("beds", [])),
                )
                row.update(self.production.info(asset, project))
                if params.get("clip"):
                    clip = params["clip"].casefold()
                    hits = [e["time"] for e in info.get("events", []) if e["clip"].casefold() == clip]
                    if hits:
                        at = params.get("at")
                        moment = min(hits) if at is None else min(hits, key=lambda t: abs(t - at))
                        row["event_hit"] = f"{moment:.3f} s"
                    else:
                        row["event_hit"] = "bed"
                page.append(row)
            return dict(
                total=total,
                limit=params.get("limit", 50),
                offset=params.get("offset", 0),
                version=self.version,
                items=page,
            )

    def preview(self, data):
        with self.render_lock, tempfile.TemporaryDirectory(dir=self.runtime) as tmp:
            dst = Path(tmp) / "preview.wav"
            dsp.render(self.source(data.get("id")), dst, data.get("settings", {}))
            return dst.read_bytes()

    def export(self, data):
        item = self.get(data.get("id"))
        project = category(data.get("project", item["project"]))
        saved = data.get("saved_edit", False)
        if type(saved) is not bool or not isinstance(data.get("settings", {}), dict):
            raise ValueError("剪辑设置无效")
        origin = category(data.get("edit_project", project if saved else item["project"]))
        if origin not in (item["project"], *item["projects"]):
            raise ValueError("原声尚未关联到这个剪辑项目")
        settings = {}
        if saved:
            settings = self.detail(item["id"], origin).get("edit", {})
            if not settings:
                raise ValueError("此项目没有已保存的剪辑")
        settings = {**settings, **data.get("settings", {})}
        if data.get("name"):
            name = filename(text(data["name"], 68).removesuffix(".wav"))
        else:
            name = re.sub(r'[/\\:\x00-\x1f<>|?*"]', "_", item["title"]).strip(" .")[:54] or "sound"
        with self.render_lock:
            self.enroll(project)
            folder = directory(self.exports, project or COMMON)
            index = 1
            while True:
                stem = name if index == 1 else name + "-" + str(index)
                dest = safe_path(folder, stem + ".wav")
                meta = safe_path(folder, stem + ".json")
                if not dest.exists() and not meta.exists():
                    break
                index += 1
            result = dsp.render(self.source(item["id"]), dest, settings)
            rec = dict(
                app="SoundBench",
                schema=SCHEMA,
                id=key(),
                item_id=item["id"],
                created=now(),
                project=project,
                project_id=self.registry.pid(project),
                sha256=digest(dest),
                edit_project=origin,
                edit_project_id=self.registry.pid(origin),
                name=stem + ".wav",
                settings=result,
                source={k: v for k, v in item.items() if k != "peaks"},
            )
            write_json(meta, rec)
            rec.update(path=str(dest), metadata=str(meta))
            with self.lock:
                self.history[rec["id"]] = rec
                self.touch()
            return rec
