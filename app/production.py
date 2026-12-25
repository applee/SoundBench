"""Append-only mix snapshots and project-scoped selection decisions."""

from __future__ import annotations

import json
import tempfile
from collections import defaultdict
from contextlib import contextmanager
from copy import deepcopy
from hashlib import sha256
from pathlib import Path

from . import mixer
from .records import (
    SCHEMA,
    category,
    digest,
    directory,
    ident,
    key,
    now,
    read_json,
    safe_path,
    text,
    write_json,
)


def fingerprint(obj):
    return sha256(
        json.dumps(
            obj, sort_keys=True, ensure_ascii=False, allow_nan=False, separators=(",", ":")
        ).encode()
    ).hexdigest()


def seal(path, values):
    write_json(path, {**values, "checksum": fingerprint(values)})


def unseal(path):
    obj = read_json(path)
    if not isinstance(obj, dict) or obj.pop("checksum", None) != fingerprint(obj):
        raise ValueError("清单摘要不符")
    return obj


@contextmanager
def publish(parent, name):
    """Only the final rename makes a complete version visible."""
    dest = safe_path(parent, ident(name))
    if dest.exists():
        raise ValueError("目录已存在，请重试")
    with tempfile.TemporaryDirectory(dir=parent, prefix=".build-") as folder:
        tmp = Path(folder) / "publish"
        tmp.mkdir()
        yield tmp
        tmp.rename(dest)


def folder(db, project, name, *, write=False):
    if project and project not in db.registry.records:
        raise ValueError("项目不存在")
    fn = directory if write else safe_path
    return fn(fn(db.registry.path, db.registry.pid(project) or "common"), name)


def resolve(db, data):
    item = db.get(ident(data.get("id")))
    project = category(data.get("project", item["project"]))
    if project not in (item["project"], *item["projects"]):
        raise ValueError("素材尚未关联此项目")
    return item["id"], project


def subdirs(base):
    for entry in sorted(base.glob("*")):
        if entry.name.startswith("."):
            continue
        p = safe_path(base, entry.name)
        if not p.is_dir():
            raise ValueError("意外文件 " + entry.name)
        yield p


def as_record(payload):
    return dict(schema=SCHEMA, created=now(), **payload)


class Production:
    def __init__(self, db):
        self.db = db
        self.versions = defaultdict(dict)
        self.uses = defaultdict(set)
        self.decisions = {}
        self.bases = {}
        self.errors = set()
        for project in db.registry.by_id.values():
            self._scan(project)

    def _remember(self, rec):
        asset, project = rec["id"], rec["project"]
        self.versions[asset, project][rec["version"]] = rec
        for source in rec["inputs"]:
            if source != asset:
                self.uses[source, project].add(asset)

    def _scan(self, project):
        try:
            for p in folder(self.db, project, "recipes").glob("*.json"):
                asset = ident(p.stem)
                rec = unseal(p)
                if (
                    rec["id"] != asset
                    or rec["project"] != project
                    or rec["sha256"] != self.db.get(asset)["sha256"]
                ):
                    raise ValueError("导入配方与成品不符")
                self.bases[asset, project] = rec
            root = folder(self.db, project, "mixes")
            for d in subdirs(root):
                asset = ident(d.name)
                self.db.get(asset)
                versions = self.versions[asset, project]
                for entry in subdirs(safe_path(d, "versions")):
                    rec = unseal(entry / "mix.json")
                    if (
                        rec["schema"] != SCHEMA
                        or rec["version"] != ident(entry.name)
                        or rec["id"] != asset
                        or rec["project"] != project
                        or rec["project_id"] != self.db.registry.pid(project)
                        or not safe_path(entry, "mix.wav").is_file()
                    ):
                        raise ValueError("合成版本记录不完整")
                    self._remember(rec)
                for order, it in enumerate(sorted(versions.values(), key=lambda x: x["number"]), 1):
                    if it["number"] != order or (it.get("parent") and it["parent"] not in versions):
                        raise ValueError("版本序号或来源版本断开")
                path = safe_path(d, "selection.json")
                if path.exists():
                    rows = unseal(path)["decisions"]
                    if not isinstance(rows, list) or any(
                        r["version"] and r["version"] not in versions for r in rows
                    ):
                        raise ValueError("选版记录损坏")
                    self.decisions[asset, project] = rows
        except (OSError, ValueError, KeyError, TypeError, AttributeError) as exc:
            self.db.warnings.append(f"项目 {project} 的合成记录异常 · {exc}")
            self.errors.add(project)

    def _root(self, asset, project, write=False):
        if project in self.errors:
            raise ValueError("项目合成记录异常，请检查备份")
        fn = directory if write else safe_path
        return fn(folder(self.db, project, "mixes", write=write), ident(asset))

    def _decision(self, asset, project):
        selected = ""
        statuses = {}
        for row in self.decisions.get((asset, project), []):
            v = row["version"]
            if row["status"] in ("approved", "original"):
                selected = v
            elif row["status"] == "rejected" and selected == v:
                selected = ""
            if v:
                statuses[v] = row["status"]
        return selected, statuses

    def info(self, asset, project):
        return dict(
            mix_count=len(self.versions.get((asset, project), {})),
            selected=self._decision(asset, project)[0],
            layered=(asset, project) in self.bases,
        )

    def references(self, asset, project):
        return [
            {**self.db._link(self.db.items[i]), **self.info(i, project)}
            for i in sorted(self.uses.get((asset, project), ()))
            if i in self.db.items
        ]

    def history(self, asset, project):
        with self.db.lock:
            asset, project = resolve(self.db, dict(id=asset, project=project))
            self._root(asset, project)
            key_ = (asset, project)
            selected, statuses = self._decision(*key_)
            summaries = []
            for v in sorted(self.versions.get(key_, {}).values(), key=lambda r: -r["number"]):
                rec = {k: v[k] for k in ("version", "number", "note", "created", "parent", "sha256")}
                rec.update(
                    duration=v["stats"]["duration"],
                    peak_db=v["stats"]["peak_db"],
                    layers=len(v["recipe"]["layers"]),
                    status=statuses.get(v["version"], "draft"),
                )
                summaries.append(rec)
            return dict(
                id=asset,
                project=project,
                selected=selected,
                versions=summaries,
                decisions=deepcopy(self.decisions.get(key_, [])),
                base=deepcopy(self.bases.get(key_)),
            )

    def read(self, asset, project, version):
        with self.db.lock:
            k = resolve(self.db, dict(id=asset, project=project))
            self._root(*k)
            try:
                return deepcopy(self.versions.get(k, {})[ident(version)])
            except KeyError:
                raise ValueError("找不到此项目的合成版本") from None

    def _file(self, asset, project, version):
        d = safe_path(self._root(asset, project), "versions")
        return safe_path(safe_path(d, ident(version)), "mix.wav")

    def wave(self, asset, project, version):
        rec = self.read(asset, project, version)
        path = self._file(rec["id"], rec["project"], rec["version"])
        if not path.is_file() or digest(path) != rec["sha256"]:
            raise ValueError("合成版本 WAV 摘要不符")
        return path

    def preview(self, data):
        _, project = resolve(self.db, data)
        with self.db.render_lock, tempfile.TemporaryDirectory(dir=self.db.runtime) as tmp:
            dest = Path(tmp) / "preview.wav"
            mixer.render(self.db, project, data.get("recipe"), dest)
            return dest.read_bytes()

    def save_mix(self, data):
        asset, project = resolve(self.db, data)
        parent = data.get("parent", "")
        if parent:
            self.read(asset, project, parent)
        note = text(data.get("note", ""), 240, False)
        with self.db.render_lock:
            version = key()
            with tempfile.TemporaryDirectory(dir=self.db.runtime) as tmp:
                dest = Path(tmp) / "mix.wav"
                built = mixer.render(self.db, project, data.get("recipe"), dest)
                with self.db.lock:
                    resolve(self.db, data)
                    n = len(self.versions.get((asset, project), {})) + 1
                    record = as_record(
                        dict(
                            id=asset,
                            version=version,
                            number=n,
                            project=project,
                            project_id=self.db.registry.pid(project),
                            parent=parent,
                            note=note,
                            **built,
                        )
                    )
                    root = directory(self._root(asset, project, True), "versions")
                    with publish(root, version) as stage:
                        dest.rename(stage / "mix.wav")
                        seal(stage / "mix.json", record)
                    self._remember(record)
                    self.db.touch()
                    return deepcopy(record)

    def decide(self, data):
        with self.db.lock:
            asset, project = resolve(self.db, data)
            status = data.get("status")
            version = data.get("version", "")
            if status not in ("approved", "rejected", "original") or (
                (status == "original") != (version == "")
            ):
                raise ValueError("请选择有效版本和审核结论")
            if version:
                self.wave(asset, project, version)
            if "expected" in data and data["expected"] != self._decision(asset, project)[0]:
                raise ValueError("选版已更新，请刷新后重试")
            rows = self.decisions.get((asset, project), []) + [
                dict(
                    created=now(),
                    status=status,
                    version=version,
                    note=text(data.get("note", ""), 500, False),
                )
            ]
            seal(safe_path(self._root(asset, project, True), "selection.json"), dict(decisions=rows))
            self.decisions[asset, project] = rows
            self.db.touch()
            return self.history(asset, project)

    def verify(self):
        errors = []
        for (asset, project), versions in self.versions.items():
            for v, rec in versions.items():
                try:
                    p = self._file(asset, project, v)
                    if (
                        not p.is_file()
                        or digest(p) != rec["sha256"]
                        or unseal(p.with_name("mix.json")) != rec
                    ):
                        raise ValueError("版本摘要错误")
                    if any(self.db.get(i)["sha256"] != h for i, h in rec["inputs"].items()):
                        raise ValueError("合成原料错误")
                except (OSError, ValueError, KeyError) as exc:
                    errors.append(f"合成 {v} · {exc}")
        for (asset, _project), r in self.bases.items():
            if any(self.db.items.get(i, {}).get("sha256") != h for i, h in r["inputs"].items()):
                errors.append(f"配方 {asset} 缺少原料")
        return errors

    def deliveries(self, project):
        from .delivery import list_deliveries

        return list_deliveries(self.db, project)

    def delivery(self, data):
        from .delivery import deliver

        return deliver(self.db, data)
