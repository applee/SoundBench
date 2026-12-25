"""Append-only listening aids. Post-hoc reports never modify takes or store speaker vectors."""

import json
import re
import subprocess
import sys

from . import models, speech, speech_output, voice_batches, voice_refs, voice_scores
from .model_catalog import CLONE
from .production import as_record, fingerprint, folder, publish, seal, subdirs, unseal
from .records import BASE, category, digest, ident, safe_path

ROOT = "voice-assessments"


def _items(db, project, scope):
    if "item" in scope:
        return [db.get(ident(scope["item"]))]
    batch = voice_batches.snapshot(db, project, scope["batch"], include_deliveries=False)
    if batch["active"] or batch["done"] != batch["takes"]:
        raise ValueError("请先完成录制或补齐缺失候选")
    items = []
    for row in batch["rows"]:
        for index, uid in enumerate(row["ids"]):
            voice_batches._check_take(db, batch, row, index, uid)
            items.append(db.get(uid))
    return items


def _anchor(actor):
    ref = actor["reference"]
    return dict(name=actor["name"], version=actor["version"], sample=ref["id"], sha256=ref["sha256"])


def _guide(db, project, uid, actors):
    row, path = voice_refs._sample(db, project, uid)
    if row["origin"] != "rehearsal" or row["profile"] not in actors:
        raise ValueError("请指定本项目已排练的表演样声")
    guide = voice_refs.performance_link(row, actors[row["profile"]])
    return dict(
        id=uid, profile=row["profile"], sha256=row["sha256"], record_sha256=guide["record_sha256"]
    ), path


def _plan(db, project, scope):
    if project and project not in db.registry.records:
        raise ValueError("项目不存在")
    actors = {r["id"]: r for r in speech.profiles(db, project)}
    latest = {}
    for r in actors.values():
        latest.setdefault(r["name"].casefold(), r)
    anchors = {}
    files = dict(items={}, refs={})
    entries = []
    pid = db.registry.pid(project)
    for uid in scope.get("guides", []):
        entry, path = _guide(db, project, uid, actors)
        entries.append(entry)
        files["items"][uid] = str(path)
        anchors[entry["profile"]] = None
        latest.pop(actors[entry["profile"]]["name"].casefold(), None)
    for item in [] if "guides" in scope else _items(db, project, scope):
        if item["project"] != project or item["project_id"] != pid or "speech" not in item:
            raise ValueError("只可评估本项目生成的配音和旁白")
        speech_output.validate(item)
        actor = item["speech"]["profile"]
        if actors.get(actor["id"]) != actor:
            raise ValueError("录音的角色版本不匹配")
        if actor.get("reference"):
            anchors[actor["id"]] = None
            latest.pop(actor["name"].casefold(), None)
            if "performance" in item["speech"] or "beats" in item["speech"]:
                voice_refs.for_render(db.root, item["speech"])
        source = db.source(item["id"])
        if digest(source) != item["sha256"]:
            raise ValueError("评估录音已变化")
        files["items"][item["id"]] = str(source)
        entries.append(
            dict(
                id=item["id"],
                profile=actor["id"],
                sha256=item["sha256"],
                **(voice_scores.spans(item["speech"]) if actor.get("reference") else {}),
            )
        )
    if not any(t["profile"] in anchors for t in entries):
        raise ValueError("预设音色没有绑定样声，请选择固定声线的录音")
    # Keep batch actors on their original versions. Only fill absent roles
    # from the current project, and exclude self across every version.
    anchors.update(dict.fromkeys(p["id"] for p in latest.values() if p.get("reference")))
    cast = sorted(anchors)
    for uid in anchors:
        actor = actors[uid]
        files["refs"][uid] = str(voice_refs.resolve(db.root, actor)[0])
        anchors[uid] = _anchor(actor)
    return dict(
        method=voice_scores.SEGMENT_METHOD
        if any("segments" in r for r in entries)
        else voice_scores.METHOD,
        project_id=pid,
        scope=scope,
        items=entries,
        references=anchors,
        cast=cast,
    ), files


def evaluate(plan, files, info):
    task = dict(
        task="voice",
        model=info["id"],
        model_slot=info["slot"],
        model_snapshot=info["snapshot"],
        revision=info["revision"],
    )
    try:
        result = subprocess.run(
            [sys.executable, "-B", "-m", "app.voice_scores"],
            cwd=BASE,
            text=True,
            capture_output=True,
            input=json.dumps(dict(plan=plan, files=files, model=task)),
            timeout=600,
        )
    except subprocess.TimeoutExpired as exc:
        raise ValueError("声线评估超时，请拆分批次或先评估单条录音") from exc
    lines = result.stdout.splitlines()
    if not result.returncode:
        for line in lines:
            if line.startswith("SCORES "):
                data = json.loads(line[len("SCORES ") :])
                if re.fullmatch("[0-9a-f]{64}", data["weights_sha256"]):
                    return data["rows"]
    for line in lines:
        if line.startswith("SCORE_ERROR "):
            raise ValueError(json.loads(line[len("SCORE_ERROR ") :]))
    raise ValueError("本机评估未完成，请检查 Base 模型与 MLX 环境")


def _validate(report, uid):
    plan = report["plan"]
    if (
        report["id"] != uid
        or fingerprint(plan)[:20] != uid
        or plan["method"] not in (voice_scores.METHOD, voice_scores.SEGMENT_METHOD)
    ):
        raise ValueError("评估依据不符")
    for row, item in zip(report["rows"], plan["items"], strict=True):
        if (
            row["id"] != item["id"]
            or row["profile"] != item["profile"]
            or row["status"] not in voice_scores.CODES
        ):
            raise ValueError("评估结果与录音不匹配")
        voice_scores.validate_result(row, item, plan["cast"])
    return report


def _read(path):
    try:
        return _validate(unseal(safe_path(path, "record.json")), path.name)
    except (KeyError, TypeError, OSError, ValueError) as e:
        raise ValueError("声线评估报告无效 · " + path.name) from e


def _cached_guides(parent, plan, uid):
    """Reuse an unchanged cast's checked guides without saving duplicate reports."""
    remaining = {item["id"]: item for item in plan["items"]}
    rows = {}
    timestamps = []
    for path in subdirs(parent):
        try:
            record = _read(path)
        except ValueError:
            # A separate damaged report is surfaced by verify, not this recording.
            continue
        source = record["plan"]
        if "guides" not in source["scope"] or any(
            source.get(k) != v for k, v in plan.items() if k not in ("scope", "items")
        ):
            continue
        for item, row in zip(source["items"], record["rows"], strict=True):
            if remaining.get(item["id"]) == item:
                del remaining[item["id"]]
                rows[item["id"]] = row
                timestamps.append(record["created"])
        if not remaining:
            return _validate(
                dict(
                    id=uid,
                    plan=plan,
                    created=max(timestamps),
                    rows=[rows[item["id"]] for item in plan["items"]],
                ),
                uid,
            )
    return None


def assess(manager, data):
    db = manager.db
    if (
        set(data) - {"project", "item", "batch", "guides", "saved"}
        or len(set(data) & {"batch", "item", "guides"}) != 1
        or type(data.get("saved", False)) is not bool
    ):
        raise ValueError("请选择排练样声、单条录音或完整批次")
    project = category(data.get("project", ""))
    scope = {k: ident(v) for k, v in data.items() if k in ("item", "batch")}
    if "guides" in data:
        keys = data["guides"]
        if not isinstance(keys, list) or not 1 <= len(keys) <= 128:
            raise ValueError("请选择 1–128 条排练样声")
        scope["guides"] = sorted(ident(k) for k in keys)
        if len(set(scope["guides"])) != len(keys):
            raise ValueError("排练样声不能重复")
    plan, files = _plan(db, project, scope)
    info = models.inspect(CLONE)
    plan.update(model=info["id"], revision=info["revision"])
    uid = fingerprint(plan)[:20]
    path = safe_path(folder(db, project, ROOT), uid)
    if path.exists():
        return dict(cached=True, report=_read(path))
    if "guides" in scope:
        matched = _cached_guides(path.parent, plan, uid)
        if matched:
            return dict(cached=True, report=matched)
    if data.get("saved"):
        return dict(cached=False, report=None)
    if not info["available"]:
        raise ValueError("请先准备本地 Base 模型 · " + info["reason"])
    with manager.exclusive_probe():
        rows = evaluate(plan, files, info)
        report = _validate(as_record(dict(id=uid, plan=plan, rows=rows)), uid)
        with db.lock:
            # Do not publish stale comparisons if another window changed the cast.
            check, _ = _plan(db, project, scope)
            if dict(check, model=info["id"], revision=info["revision"]) != plan:
                raise ValueError("角色或录音已变化，请重新评估")
            parent = folder(db, project, ROOT, write=True)
            if path.exists():
                return dict(cached=True, report=_read(path))
            with publish(parent, uid) as dest:
                seal(dest / "record.json", report)
            db.touch()
    return dict(cached=False, report=report)


def verify(db):
    errors = []
    count = 0
    for project in db.registry.by_id.values():
        try:
            actors = {p["id"]: p for p in speech.profiles(db, project)}
            for path in subdirs(folder(db, project, ROOT)):
                plan = _read(path)["plan"]
                if plan["project_id"] != db.registry.pid(project):
                    raise ValueError("项目不匹配")
                for uid, ref in plan["references"].items():
                    if _anchor(actors[uid]) != ref:
                        raise ValueError("对照样声已变化")
                # Newer actor versions do not invalidate historical reports.
                for item in plan["items"]:
                    if "guides" in plan["scope"]:
                        if _guide(db, project, item["id"], actors)[0] != item:
                            raise ValueError("排练样声已变化")
                        continue
                    row = db.get(item["id"])
                    if (
                        "segments" in item
                        and voice_scores.spans(row["speech"]).get("segments") != item["segments"]
                    ):
                        raise ValueError("录音分段已变化")
                    if (
                        row["project"] != project
                        or row["sha256"] != item["sha256"]
                        or row["speech"]["profile"]["id"] != item["profile"]
                    ):
                        raise ValueError("原录音不符")
                count += 1
        except (ValueError, KeyError, TypeError, OSError) as exc:
            errors.append(f"声线评估异常 {project} · {exc}")
    return errors, count
