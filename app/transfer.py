"""Offline transfers only. Never write to a source, merge histories or overwrite a workspace."""

from __future__ import annotations

import json
import os
import shutil
import tempfile
from collections import Counter
from contextlib import contextmanager
from graphlib import CycleError, TopologicalSorter
from hashlib import sha256
from pathlib import Path

from . import (
    acting,
    audition,
    dsp,
    models,
    speech,
    speech_output,
    voice_assessment,
    voice_batches,
    voice_edit,
    voice_mix,
    voice_refs,
)
from .config import HOME, exclusive_workspace, outside_code, require_workspace
from .delivery import check_packages
from .projects import Projects
from .records import (
    SCHEMA,
    annotation,
    category,
    digest,
    evidence_path,
    ident,
    now,
    provenance,
    read_json,
    safe_path,
    strings,
    validate_record,
    write_json,
)
from .store import Studio

LEGACY_FIELDS = set(
    """prompt caption project projects favorite seed steps created kind id duration
                       sample_rate channels peak_db peaks title model revision elapsed_s device
                       batch variant mlx_audio""".split()
)
FACTS = ("workspace.json", "library", "projects", "exports", "jobs", "archive")
CHECKSUMS = "soundbench-backup.json"


def user_path(raw):
    return (Path(os.environ.get("SB_CALLER", ".")) / Path(raw).expanduser()).absolute()


def separate(source, dest):
    src = source.resolve()
    target = outside_code(dest)
    if src.is_relative_to(target) or target.is_relative_to(src):
        raise ValueError("源目录与目标目录不能相同或互相包含")
    if not source.is_dir() or source.is_symlink():
        raise ValueError("源目录不存在或是链接")


def empty_target(dest):
    if dest.exists() and (not dest.is_dir() or any(dest.iterdir())):
        raise ValueError("目标非空，已停止。请选择新的空目录")


@contextmanager
def stage(dest):
    """The last action is a rename on the same volume. Never publish a partial workspace."""
    empty_target(dest)
    dest.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=dest.parent, prefix=".soundbench-") as scratch:
        tmp = Path(scratch) / "new"
        tmp.mkdir()
        yield tmp
        empty_target(dest)
        tmp.rename(dest)


def files(folder):
    if folder.is_symlink():
        raise ValueError(f"不能复制符号链接 {folder.name}")
    if folder.is_file():
        yield folder
    elif folder.is_dir():
        for child in sorted(folder.iterdir()):
            if child.name != ".DS_Store":
                yield from files(child)
    else:
        raise ValueError(f"无法复制 {folder.name}")


def fingerprints(root):
    return {
        path.relative_to(root).as_posix(): digest(path)
        for name in FACTS
        if (root / name).exists() or (root / name).is_symlink()
        for path in files(root / name)
    }


def diff(expected, actual):
    return [
        name for name in sorted(set(expected) | set(actual)) if expected.get(name) != actual.get(name)
    ]


def checked_copy(src, dst, fingerprint):
    if src.is_symlink() or not src.is_file() or dst.is_symlink() or dst.exists():
        raise ValueError(f"无法安全复制 {src.name}")
    dst.parent.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(src, dst)
    if digest(dst) != fingerprint:
        raise ValueError(f"{src.name} 复制时文件发生变化")


def verify(db):
    voice_errors, voice_exports = speech_output.verify(db)
    batch_errors, batches, deliveries = voice_batches.verify(db)
    voice_errors.extend(batch_errors)
    assessment_errors, assessments = voice_assessment.verify(db)
    voice_errors.extend(assessment_errors)
    mix_errors, voice_mixes = voice_mix.verify(db)
    voice_errors.extend(mix_errors)
    errors = (
        db.warnings[:]
        + db.production.verify()
        + db.music.verify()
        + voice_errors
        + db.reviews.verify()
        + check_packages(db)
    )
    profiles = {}
    refs = 0
    directions = 0
    for project in db.registry.by_id.values():
        try:
            samples = voice_refs.listing(db, project, check=True)
            refs += len(samples)
            profiles[db.registry.pid(project)] = {
                row["id"]: row for row in speech.profiles(db, project)
            }
            directions += len(
                acting.directions(db, project, profiles[db.registry.pid(project)], check=True)
            )
            for guide in samples:
                if guide["origin"] == "rehearsal":
                    owner = profiles[db.registry.pid(project)].get(guide["profile"])
                    if not owner:
                        raise ValueError("表演样声对应的音色版本不存在")
                    voice_refs.performance_link(guide, owner)
            for actor in profiles[db.registry.pid(project)].values():
                if actor.get("reference"):
                    voice_refs.resolve(db.root, actor)
        except (ValueError, OSError) as exc:
            errors.append(f"项目音色异常 {project} · {exc}")
        try:
            models.preferences(db, project)
        except (ValueError, TypeError, OSError, KeyError) as exc:
            errors.append(f"项目模型设置异常 {project} · {exc}")
    for job in db.jobs.values():
        if job.get("task") in models.SPEECH.tasks and not job.get("archived"):
            try:
                pid = db.registry.pid(job["project"])
                speech.check_job(job, pid, profiles[pid])
                if "retake" in job:
                    voice_edit.locked(db.root, job, job["speech"])
                    for uid in job["ids"]:
                        if db.get(uid).get("batch") != job["id"]:
                            raise ValueError("重录归属有误")
                if "audition" in job and "voice_batch" not in job:
                    for index, uid in enumerate(job["ids"]):
                        item = db.get(uid)
                        if item["batch"] != job["id"] or item["variant"] != index + 1:
                            raise ValueError("智能候选归属有误")
                        audition.check_take(job, item["speech"], index)
                if "performance" in job["speech"] or "beats" in job["speech"]:
                    voice_refs.for_render(db.root, job["speech"])
            except (ValueError, KeyError, TypeError, IndexError, AttributeError, OSError) as exc:
                errors.append(f"配音任务异常 {job['id']} · {exc}")
    for asset, item in db.items.items():
        if "speech" in item:
            profile = item["speech"]["profile"]
            try:
                voice_edit.verify(db, item)
            except (ValueError, KeyError, TypeError, IndexError, AttributeError, OSError) as exc:
                errors.append(f"{asset} 配音编辑异常 · {exc}")
            if "performance" in item["speech"] or "beats" in item["speech"]:
                try:
                    voice_refs.for_render(db.root, item["speech"])
                except (ValueError, KeyError, TypeError, OSError) as exc:
                    errors.append(f"{asset} 表演样声异常 · {exc}")
            if profiles.get(item["project_id"], {}).get(profile["id"]) != profile:
                errors.append(f"{asset} 引用的音色版本缺失或已变化")
        if digest(db.source(asset)) != item["sha256"]:
            errors.append(f"{asset} WAV 摘要不匹配")
    for rec in db.history.values():
        if rec.get("sha256") and digest(Path(rec["path"])) != rec["sha256"]:
            errors.append(f"{rec['name']} 导出摘要不匹配")
    receipt = db.root / "archive" / "legacy" / "receipt.json"
    if receipt.parent.exists() and not receipt.is_file():
        errors.append("缺少旧库迁移收据")
    if receipt.exists():
        legacy = read_json(receipt)
        for relative, checksum in legacy["files"].items():
            if relative.startswith("library/") and relative.endswith(".wav"):
                asset = Path(relative).stem
                if db.items.get(asset, {}).get("sha256") != checksum:
                    errors.append(f"迁入的 WAV 已丢失或被替换 {asset}")
            elif relative.startswith("exports/"):
                path = db.root / relative
                if (
                    not path.resolve().is_relative_to(db.exports)
                    or not path.is_file()
                    or digest(path) != checksum
                ):
                    errors.append(f"迁入的导出记录丢失或变化 {relative}")
        for relative, checksum in legacy["archive"].items():
            path = receipt.parent / relative
            if (
                not path.resolve().is_relative_to(receipt.parent.resolve())
                or path.is_symlink()
                or not path.is_file()
                or digest(path) != checksum
            ):
                errors.append(f"迁移档案异常 {relative}")
    if len(db.items) != db.index.facets()["total"]:
        errors.append("索引条数与有效素材数不符")
    return dict(
        ok=not errors,
        errors=errors,
        items=len(db.items),
        projects=len(db.projects),
        links=sum(len(i["parents"]) for i in db.items.values()),
        exports=len(db.history),
        voice_versions=sum(len(v) for v in profiles.values()),
        voice_exports=voice_exports,
        voice_references=refs,
        voice_directions=directions,
        voice_batches=batches,
        voice_deliveries=deliveries,
        voice_assessments=assessments,
        voice_mixes=voice_mixes,
        fts5=db.index.fts,
    )


def require_clean(db):
    result = verify(db)
    if result["errors"]:
        raise ValueError("校验失败 · " + "，".join(result["errors"][:10]))
    return result


def make_backup(root, dest):
    separate(root, dest)
    with exclusive_workspace(root):
        db = Studio(root)
        result = require_clean(db)
        hashes = fingerprints(root)
        with stage(dest) as tmp:
            for name, checksum in hashes.items():
                checked_copy(root / name, tmp / name, checksum)
            if hashes != fingerprints(root):
                raise ValueError("备份期间源记录发生变化")
            write_json(tmp / CHECKSUMS, dict(schema=SCHEMA, created=now(), files=hashes))
    return dict(result, files=len(hashes), backup=str(dest))


def restore(source, dest):
    separate(source, dest)
    empty_target(dest)
    expected = read_json(source / CHECKSUMS)
    if expected.get("schema") != SCHEMA:
        raise ValueError("不兼容的备份格式")
    hashes = fingerprints(source)
    mismatch = diff(expected["files"], hashes)
    if mismatch:
        raise ValueError("备份内容变化，请检查 " + "，".join(mismatch[:10]))
    with stage(dest) as tmp:
        for name, fingerprint in hashes.items():
            checked_copy(source / name, tmp / name, fingerprint)
        db = Studio(require_workspace(tmp))
        result = require_clean(db)
    return dict(result, restored=str(dest))


def _no_duplicates(pairs):
    result = {}
    for k, v in pairs:
        if k in result:
            raise ValueError("存在重复键 " + k)
        result[k] = v
    return result


def _parse(path):
    if path.is_symlink() or not path.is_file():
        raise ValueError("文件不存在或为符号链接 " + path.name)
    data = path.read_bytes()
    return json.loads(data, object_pairs_hook=_no_duplicates), sha256(data).hexdigest()


def _group(name, groups):
    group = groups.get(name, {})
    if not isinstance(group, dict) or group.keys() - {"project", "collection"}:
        raise ValueError("分组配置无效 " + name)
    return category(group.get("project", name)), group.get("collection", "")


def _prepare(path, groups, info, hashes, unknown):
    item, meta_hash = _parse(path)
    validate_record(item, path)
    unknown.update(item.keys() - LEGACY_FIELDS)
    audio = path.with_suffix(".wav")
    with audio.open("rb") as reader:
        _, _, rate, channels, frames = dsp._header(reader)
    if (
        rate != item["sample_rate"]
        or channels != item["channels"]
        or abs(frames / rate - item["duration"]) > 0.001
    ):
        raise ValueError("时长、声道或采样率与 WAV 不符")
    fingerprint = digest(audio)
    if not isinstance(info, dict) or info.keys() - {"sha256", "parents", "type", "refs", "data"}:
        raise ValueError("关系清单包含未知字段")
    if info.get("sha256", fingerprint) != fingerprint or item.get("sha256", fingerprint) != fingerprint:
        raise ValueError("WAV 摘要与来源清单不符")
    hashes["library/" + audio.name] = fingerprint
    hashes["library/" + path.name] = meta_hash
    primary, group = _group(category(item["project"]), groups)
    others = [_group(category(name), groups)[0] for name in strings(item["projects"], 200)]
    active = {k: v for k, v in item.items() if k in LEGACY_FIELDS}
    active.update(schema=SCHEMA, project=primary, projects=others, sha256=fingerprint)
    active.update({k: v for k, v in info.items() if k in ("parents", "type", "refs")})
    provenance(active)
    note = {"collection": group} if group else {}
    note.update(info.get("data", {}))
    return active, annotation(note, active["duration"])


class Legacy:
    def __init__(self, source, target, manifest=None, state=None, evidence=None):
        separate(source, target)
        self.source, self.target = source, target
        self.inputs = {}
        self.hashes = {}
        self.items = {}
        self.projects = []
        self.unknown = Counter()
        self.errors = []
        lib = safe_path(source, "library")
        if not lib.is_dir() or (source / "workspace.json").exists():
            raise ValueError("请选择含 library 的旧工作台根目录")
        mapping = {"schema": SCHEMA}
        if manifest:
            mapping, checksum = _parse(manifest)
            self.inputs["mapping.json"] = (manifest, checksum)
            if (
                not isinstance(mapping, dict)
                or mapping.get("schema") != SCHEMA
                or mapping.keys() - {"schema", "groups", "items", "context"}
            ):
                raise ValueError("未知的迁移清单格式")
        groups, records = mapping.get("groups", {}), mapping.get("items", {})
        if not isinstance(groups, dict) or not isinstance(records, dict):
            raise ValueError("缺少分组或素材映射")
        if state:
            history, checksum = _parse(state)
            if history.get("app") != "SoundBench" or not isinstance(history.get("jobs"), list):
                raise ValueError("无效的旧工作台状态快照")
            self.inputs["state.json"] = (state, checksum)
        declared = lib / "projects.json"
        if declared.exists() or declared.is_symlink():
            declared_names, checksum = _parse(declared)
            self.hashes["library/projects.json"] = checksum
            self.projects = [_group(category(p), groups)[0] for p in strings(declared_names, 10000)]
        seen = set()
        paths = sorted(lib.iterdir())
        for path in paths:
            if path.name in ("projects.json", ".DS_Store"):
                continue
            if path.is_symlink() or not path.is_file():
                self.errors.append("无法迁移链接或目录 " + path.name)
            elif path.suffix == ".wav":
                if not path.with_suffix(".json").is_file():
                    self.errors.append("缺少同名描述 " + path.name)
            elif path.suffix == ".json":
                try:
                    asset = ident(path.stem)
                    active, note = _prepare(
                        path, groups, records.get(asset, {}), self.hashes, self.unknown
                    )
                    if asset in seen:
                        raise ValueError("存在重复素材 ID")
                    seen.add(asset)
                    self.items[asset] = (active, note)
                except (ValueError, OSError, KeyError, TypeError, AttributeError) as exc:
                    self.errors.append(f"{path.name} · {exc}")
            else:
                self.errors.append("未识别的库文件 " + path.name)
        if not seen:
            self.errors.append("没有可迁移的记录")
        if state and {it["id"] for it in history["items"]} != seen:
            self.errors.append("旧工作台状态快照与素材库 ID 不一致")
        for missing in records.keys() - seen:
            self.errors.append(f"映射中有未知 ID {missing}")
        if evidence is not None:
            separate(evidence, target)
            hashes = mapping.get("context", {}).get("evidence")
            refs = {r for item, _ in self.items.values() for r in item["refs"]}
            if not isinstance(hashes, dict) or not hashes or set(hashes) - refs:
                raise ValueError("只能归档已关联到素材且提供了 SHA-256 的制作记录")
            for name, checksum in hashes.items():
                path = evidence_path(evidence, name)
                if digest(path) != checksum:
                    raise ValueError(f"制作记录摘要不一致 {name}")
                path.read_text("utf-8")
                self.inputs["evidence/" + name] = (path, checksum)
        graph = {}
        for asset, (active, _) in self.items.items():
            graph[asset] = active["parents"]
            for missing in set(active["parents"]) - seen:
                self.errors.append(f"{asset} 缺少原料 {missing}")
        try:
            TopologicalSorter(graph).prepare()
        except CycleError as exc:
            self.errors.append("原料循环引用 " + str(exc.args[1]))
        exports = safe_path(source, "exports")
        if exports.exists():
            for path in files(exports):
                relative = path.relative_to(source)
                partner = path.with_suffix(".wav" if path.suffix == ".json" else ".json")
                if (
                    path.suffix not in (".json", ".wav")
                    or len(relative.parts) != 3
                    or not partner.is_file()
                    or partner.is_symlink()
                ):
                    self.errors.append("未知或不完整的导出 " + str(relative))
                else:
                    self.hashes[relative.as_posix()] = digest(path)

    def _receipt(self):
        originals = {
            k: v for k, v in self.hashes.items() if k.startswith("library/") and k.endswith(".json")
        }
        originals.update({k: v[1] for k, v in self.inputs.items()})
        return dict(schema=SCHEMA, files=self.hashes, archive=originals)

    def _check_existing(self):
        receipt = self.target / "archive" / "legacy" / "receipt.json"
        if not receipt.is_file():
            self.errors.append("目标目录不是空目录，且没有匹配的迁移记录")
            return
        require_workspace(self.target)
        previous = read_json(receipt)
        if not safe_path(self.target, "projects").is_dir():
            raise ValueError("缺少项目目录")
        registry = Projects(self.target, self.errors, readonly=True)
        for field, expected in (("files", self.hashes), ("archive", self._receipt()["archive"])):
            for name in diff(previous[field], expected):
                self.errors.append("旧库或映射有变化 " + name)
        for relative, checksum in self.hashes.items():
            if relative.startswith("library/") and relative.endswith(".json"):
                continue
            path = self.target / relative
            if (
                not path.resolve().is_relative_to(self.target.resolve())
                or path.is_symlink()
                or not path.is_file()
                or digest(path) != checksum
            ):
                self.errors.append("目标文件缺失或变化 " + relative)
            if relative.startswith("library/"):
                try:
                    meta = read_json(path.with_suffix(".json"))
                    validate_record(meta, path.with_suffix(".json"))
                    registry.resolve(meta)
                    if meta["id"] != path.stem or meta["sha256"] != checksum:
                        raise ValueError("摘要不符")
                except (ValueError, OSError, KeyError, TypeError):
                    self.errors.append("目标记录损坏 " + relative)
        for name, checksum in self._receipt()["archive"].items():
            path = receipt.parent / name
            if not path.is_file() or path.is_symlink() or digest(path) != checksum:
                self.errors.append("迁移原始档案缺失或变化 " + name)

    def _publish(self):
        with stage(self.target) as tmp:
            db = Studio(tmp)
            archive = tmp / "archive" / "legacy"
            for name, checksum in self.hashes.items():
                out = archive if name.startswith("library/") and name.endswith(".json") else tmp
                checked_copy(self.source / name, out / name, checksum)
            for name, (src, checksum) in self.inputs.items():
                checked_copy(src, archive / name, checksum)
            db.registry.ensure(self.projects)
            for asset, (item, note) in self.items.items():
                db.registry.bind(item)
                write_json(db.library / (asset + ".json"), db._record(item))
                if note:
                    db.registry.put(asset, item["project"], note)
            write_json(archive / "receipt.json", dict(self._receipt(), created=now()))
            workspace = Studio(tmp)
            require_clean(workspace)
            if set(workspace.items) != self.items.keys():
                raise ValueError("迁移前后素材清单不同")
            # A production session may still be open. Recheck before switching directories.
            if set(p.name for p in (self.source / "library").iterdir() if p.name != ".DS_Store") != {
                Path(n).name for n in self.hashes if n.startswith("library/")
            }:
                raise ValueError("复制期间旧素材清单发生变化")
            for name, checksum in self.hashes.items():
                if digest(self.source / name) != checksum:
                    raise ValueError("复制期间旧记录发生变化 " + name)

    def run(self, apply):
        existing = self.target.exists() and any(self.target.iterdir())
        if existing:
            self._check_existing()
        if apply and not existing and not self.errors:
            self._publish()
        count = len(self.items)
        return dict(
            ok=not self.errors,
            dry_run=not apply,
            errors=self.errors,
            items=count,
            planned=0 if existing or self.errors else count,
            unchanged=count if existing and not self.errors else 0,
            copied=count if apply and not existing and not self.errors else 0,
            links=sum(len(i["parents"]) for i, _ in self.items.values()),
            unknown_fields=dict(self.unknown),
            unlinked=[
                k for k, (i, _) in self.items.items() if i["kind"] == "import" and not i["parents"]
            ],
        )


def run(args):
    root = outside_code(HOME)
    if args.cmd == "migrate":
        return Legacy(
            user_path(args.source),
            root,
            user_path(args.manifest) if args.manifest else None,
            user_path(args.state) if args.state else None,
            user_path(args.evidence) if args.evidence else None,
        ).run(args.apply)
    if args.cmd == "init":
        root.mkdir(parents=True, exist_ok=True)
        if (root / "workspace.json").exists():
            require_workspace(root)
        else:
            Studio(root)
        return dict(ok=True, workspace=str(root))
    if args.cmd == "backup":
        return make_backup(root, user_path(args.target))
    if args.cmd == "restore":
        return restore(user_path(args.source), root)
    with exclusive_workspace(root):
        db = Studio(root)
        if args.cmd == "reindex":
            db.reindex()
        return verify(db)
