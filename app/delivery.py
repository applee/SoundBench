"""Render a pinned manifest inside the workspace. Never write to a recorded game target."""

from __future__ import annotations

import re
import shutil
import tempfile
from pathlib import Path

from . import dsp
from .production import as_record, fingerprint, folder, publish, seal, subdirs, unseal
from .records import category, digest, ident, key, safe_path, text


def target_path(raw):
    name = text(raw, 480)
    parts = name.split("/")
    if (
        not name.lower().endswith(".wav")
        or len(parts) > 16
        or any(
            not part
            or len(part.encode()) > 240
            or part.startswith(".")
            or part != part.strip(" .")
            or re.search(r'[\\:\x00-\x1f<>|?*"]', part)
            or re.fullmatch(r"(CON|PRN|NUL|AUX|COM[1-9]|LPT[1-9])", part.split(".")[0], re.I)
            for part in parts
        )
    ):
        raise ValueError("交付目标应为不含上级目录或特殊字符的相对 WAV 路径")
    return name


def _file(root, raw):
    p = safe_path(root, "audio")
    for part in target_path(raw).split("/"):
        p = safe_path(p, part)
    return p


def _manifests(db, project):
    rows = []
    for d in subdirs(folder(db, project, "deliveries")):
        rec = unseal(d / "manifest.json")
        if (
            rec["id"] != ident(d.name)
            or rec["project"] != project
            or rec["project_id"] != db.registry.pid(project)
        ):
            raise ValueError("交付清单与项目不符")
        rows.append({**rec, "path": str(d)})
    return sorted(rows, key=lambda row: -row["number"])


def list_deliveries(db, project):
    with db.lock:
        return [
            {k: v for k, v in row.items() if k != "items"} for row in _manifests(db, category(project))
        ]


def check_packages(db):
    errors = []
    for project in db.registry.by_id.values():
        try:
            manifests = _manifests(db, project)
            last = ""
            for n, rec in enumerate(reversed(manifests), 1):
                if n != rec["number"] or rec["base"] != last:
                    raise ValueError("交付顺序异常")
                last = rec["id"]
                for row in rec["items"]:
                    if not row["included"]:
                        continue
                    p = _file(Path(rec["path"]), row["target"])
                    if not p.is_file() or digest(p) != row["sha256"]:
                        errors.append(f"交付文件损坏 {row['target']}")
        except (ValueError, KeyError, TypeError, OSError, AttributeError) as exc:
            errors.append(f"交付清单异常 {project} · {exc}")
    return errors


def _prepare(db, project, request, tmp):
    if not isinstance(request, dict) or set(request) - {"id", "target", "mode", "version"}:
        raise ValueError("交付项无效")
    asset = ident(request.get("id"))
    item = db.detail(asset, project)
    default = item.get("target") or asset + ".wav"
    target = target_path(request.get("target", default))
    mode = request.get("mode", "auto")
    if mode == "auto":
        mode = "selected" if item["selected"] else "original"
    version = ""
    settings = {}
    if mode in ("selected", "version"):
        version = item["selected"] if mode == "selected" else request.get("version")
        if not version:
            raise ValueError(f"{item['title']} 尚无选定版本")
        if version != item["selected"]:
            raise ValueError("只允许交付已选定的合成版本")
        path = db.production.wave(asset, project, version)
        built = db.production.read(asset, project, version)
        stats = built["stats"]
        inputs = built["inputs"]
        for i, h in inputs.items():
            if digest(db.source(i)) != h:
                raise ValueError("合成原料已变化")
    elif mode in ("original", "edit"):
        path = db.source(asset)
        if digest(path) != item["sha256"]:
            raise ValueError("原声摘要不一致")
        stats = item
        inputs = {asset: item["sha256"]}
        if mode == "edit":
            settings = item.get("edit")
            if not settings:
                raise ValueError(f"{item['title']} 没有可交付的剪辑")
            dest = tmp / (key() + ".wav")
            stats = dsp.render(path, dest, settings)
            path = dest
    else:
        raise ValueError("交付方式无效")
    result = dict(
        id=asset,
        title=item["title"],
        mode=mode,
        version=version,
        inputs=inputs,
        settings=settings,
        target=target,
        sample_rate=stats["sample_rate"],
        channels=stats["channels"],
        duration=stats["duration"],
        peak_db=stats["peak_db"],
        sha256=digest(path),
        bytes=path.stat().st_size,
        rights=item.get("rights", ""),
        input_rights={i: db.registry.data[project].get(i, {}).get("rights", "") for i in inputs},
        parents=item["parents"],
    )
    return result, path


def deliver(db, data):
    if set(data) - {"project", "items", "changed_only", "apply", "token"}:
        raise ValueError("交付参数无效")
    project = category(data.get("project"))
    items = data.get("items")
    if not isinstance(items, list) or not 1 <= len(items) <= 500:
        raise ValueError("请一次选择 1 至 500 个文件")
    delta = data.get("changed_only", False)
    apply = data.get("apply", False)
    if type(delta) is not bool or type(apply) is not bool:
        raise ValueError("交付选项无效")
    with db.render_lock, db.lock, tempfile.TemporaryDirectory(dir=db.runtime) as tmp:
        past = _manifests(db, project)
        prior = past[0] if past else {}
        old = {r["target"]: r for r in prior.get("items", [])}
        manifest = []
        paths = {}
        seen = set()
        for spec in items:
            row, path = _prepare(db, project, spec, Path(tmp))
            dest = row["target"]
            segments = dest.casefold().split("/")
            if (
                dest.casefold() in seen
                or any("/".join(segments[:i]) in seen for i in range(1, len(segments)))
                or any(s.startswith(dest.casefold() + "/") for s in seen)
            ):
                raise ValueError("交付路径冲突 " + dest)
            seen.add(dest.casefold())
            paths[dest] = path
            row["change"] = (
                "added"
                if dest not in old
                else "same"
                if old[dest]["sha256"] == row["sha256"]
                else "changed"
            )
            row["included"] = not delta or row["change"] != "same"
            manifest.append(row)
        selected = [r for r in manifest if r["included"]]
        preview = dict(
            project=project,
            project_id=db.registry.pid(project),
            base=prior.get("id", ""),
            number=len(past) + 1,
            items=manifest,
            removed=sorted(set(old) - paths.keys()),
            changed_only=delta,
            files=len(selected),
            bytes=sum(r["bytes"] for r in selected),
        )
        token = fingerprint(preview)
        if not apply:
            return dict(**preview, token=token, committed=False)
        if data.get("token") != token:
            raise ValueError("交付内容或选版发生变化，请重新预检")
        if not selected:
            raise ValueError("本次没有需要交付的变化")
        rec = as_record(dict(**preview, id=key(), token=token, committed=True))
        root = folder(db, project, "deliveries", write=True)
        with publish(root, rec["id"]) as stage:
            for row in selected:
                dest = _file(stage, row["target"])
                dest.parent.mkdir(parents=True, exist_ok=True)
                with dest.open("xb") as out, paths[row["target"]].open("rb") as inp:
                    shutil.copyfileobj(inp, out)
                if digest(dest) != row["sha256"]:
                    raise ValueError("复制期间源文件改变")
            seal(stage / "manifest.json", rec)
        db.touch()
        return dict(**rec, path=str(root / rec["id"]))
