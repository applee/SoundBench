"""Preflight local scripts, freeze cast and seeds, and resume only missing takes."""

from __future__ import annotations

import csv
import io
import json
import re
import unicodedata
from collections import defaultdict
from zipfile import ZipFile

from . import acting, audition, models, speech, speech_output, voice_edit, voice_refs
from .production import as_record, fingerprint, folder, publish, seal, subdirs, unseal
from .records import category, digest, ident, key, numeric, safe_path, text

MAX_ROWS = 64
MAX_TAKES = 128
ALIASES = {
    "编号": "line_id",
    "台词编号": "line_id",
    "角色": "character",
    "版本": "version",
    "音色版本": "version",
    "台词": "prompt",
    "原文": "prompt",
    "类型": "task",
    "用途": "scene",
    "候选数": "count",
    "种子": "seed",
    "段间停顿": "pause_ms",
    "情绪": "emotion",
    "语速": "pace",
    "表演指令": "direction",
    "读音": "pronunciation",
    "表演样声": "performance",
    "分段": "split",
    "分句表演": "beats",
    "声线保护": "protection",
    "对照档": "contrast",
    "智能候选": "audition",
}
ALLOWED = set(ALIASES.values()) | {"profile"}
DEVICES = {"aux", "prn", "con", "nul", *(f"{name}{n}" for name in ("com", "lpt") for n in range(1, 10))}


def _fields(pairs):
    record = {}
    for raw, value in pairs:
        name = ALIASES.get(raw.strip(), raw.strip())
        if name not in ALLOWED or name in record:
            raise ValueError("未知或重复的列名 · " + name[:50])
        record[name] = value.strip() if isinstance(value, str) else value
    return {k: v for k, v in record.items() if v != ""}


def _unique(pairs):
    obj = {}
    for k, v in pairs:
        if k in obj:
            raise ValueError("重复字段 · " + k[:50])
        obj[k] = v
    return obj


def parse(script):
    if not isinstance(script, str) or not script.strip() or len(script.encode("utf8")) > 256 * 1024:
        raise ValueError("请提供 UTF-8 台词表，最多 256 KiB")
    script = script.removeprefix("\ufeff").strip()
    if script.startswith("{"):
        for line in script.splitlines():
            if line.strip():
                try:
                    obj = json.loads(line, object_pairs_hook=_unique)
                    if not isinstance(obj, dict):
                        raise ValueError("每行须是一个 JSON 对象")
                    yield _fields(obj.items())
                except (ValueError, RecursionError) as exc:
                    yield str(exc)[:130]
        return
    try:
        reader = csv.reader(
            io.StringIO(script, newline=""),
            delimiter="\t" if "\t" in script.splitlines()[0] else ",",
            strict=True,
        )
        headers = next(reader)
        _fields((h, "") for h in headers)
        for row in reader:
            if not row or not any(v.strip() for v in row):
                continue
            yield (
                _fields(zip(headers, row, strict=False))
                if len(row) == len(headers)
                else "列数不符，含英文逗号的台词请用双引号包住"
            )
    except (csv.Error, StopIteration) as exc:
        raise ValueError("台词表格式有误，请检查引号与分隔符") from exc


def _integer(value, low, high, label):
    if isinstance(value, str) and re.fullmatch("[0-9]{1,10}", value):
        value = int(value)
    return numeric(value, low, high, label, True)


def line_id(raw):
    name = unicodedata.normalize("NFC", text(raw, 48))
    simple = unicodedata.normalize("NFKC", name).casefold()
    if not re.fullmatch(r"[\w-]+", name) or simple in DEVICES or simple[0] == "-":
        raise ValueError("编号须为可作文件名的字母、汉字、数字、下划线或连字符")
    return name


def _line(row, project, cast, seen, checked, db):
    if isinstance(row, str):
        raise ValueError(row)
    code = line_id(row.get("line_id"))
    folded = unicodedata.normalize("NFKC", code).casefold()
    if folded in seen:
        raise ValueError("重复编号 · " + code)
    seen.add(folded)
    if "profile" in row:
        if "version" in row:
            raise ValueError("音色 ID 和版本号只能指定一项")
        uid = ident(row["profile"])
        actor = next((p for p in cast if p["id"] == uid), None)
        if actor and row.get("character", actor["name"]) != actor["name"]:
            raise ValueError("角色与音色 ID 不符")
    else:
        name = text(row.get("character"), 32).casefold()
        version = _integer(row["version"], 1, 2**31, "版本") if "version" in row else None
        actor = next(
            (
                p
                for p in cast
                if p["name"].casefold() == name and (not version or p["version"] == version)
            ),
            None,
        )
    if not actor:
        raise ValueError("本项目找不到该角色或音色版本")
    if actor.get("reference") and actor["id"] not in checked:
        voice_refs.resolve(checked["root"], actor)
        checked[actor["id"]] = True
    task = row.get("task", "voice")
    if task in ("旁白", "语音旁白"):
        task = "narration"
    if task in ("配音", "角色配音", "对白"):
        task = "voice"
    args = {k: v for k, v in row.items() if k in speech.LINE_FIELDS}
    if isinstance(args.get("beats"), str):
        try:
            args["beats"] = json.loads(args["beats"], object_pairs_hook=_unique)
        except (RecursionError, ValueError) as exc:
            raise ValueError("请用 JSON 数组填写分句表演") from exc
    for setting in ("protection", "contrast"):
        if setting in args and isinstance(args[setting], str):
            args[setting] = {v: k for k, v in acting.PROTECTION.items()}.get(
                args[setting], args[setting]
            )
    if "pause_ms" in args:
        args["pause_ms"] = _integer(args["pause_ms"], 0, 3000, "段间停顿")
    args.update(project=project, task=task, profile=actor["id"])
    selected = voice_refs.acting(db, project, actor, args)
    spec = speech.prepare(actor, selected)
    if "performance" in selected:
        args["performance"] = selected["performance"]["id"]
    seed = (
        _integer(row["seed"], 0, 2**32 - 1, "种子") if "seed" in row else int(fingerprint(code)[:8], 16)
    )
    if isinstance(args.get("audition"), str):
        values = {"是": True, "否": False, "true": True, "false": False, "1": True, "0": False}
        if args["audition"].lower() not in values:
            raise ValueError("智能候选请填是或否")
        args["audition"] = values[args["audition"].lower()]
    count = _integer(row.get("count", 2 if args.get("audition") else 1), 1, 4, "候选数")
    automatic = audition.requested(dict(args, count=count), spec["speech"])
    slug = models.VOICE_CLONE.slug if actor.get("reference") else models.SPEECH.slug
    return dict(
        line_id=code,
        profile=actor["id"],
        character=actor["name"],
        version=actor["version"],
        prompt=spec["prompt"],
        caption=spec["caption"],
        **(
            dict(
                performance=args["performance"],
                emotion=selected["emotion"],
                performance_sha256=selected["performance"]["record_sha256"],
            )
            if "performance" in args
            else {}
        ),
        **{
            k: spec["speech"][k]
            for k in ("pronunciation", "protection", "contrast", "beats")
            if k in spec["speech"]
        },
        scene=spec["speech"]["scene"],
        task=task,
        count=count,
        **(dict(audition=True, cast=fingerprint(audition.freeze(cast, actor))) if automatic else {}),
        seed=seed,
        model=slug,
        segments=len(spec["speech"]["segments"]),
    ), dict(args, seed=seed, count=count, model=slug)


def _compile(db, data):
    if set(data) - {"project", "script", "name", "token"}:
        raise ValueError("台词表参数无效")
    project = category(data.get("project", ""))
    name = text(data.get("name", "批量台词"), 60)
    cast = speech.profiles(db, project)
    rows, errors, requests = [], [], []
    seen = set()
    checked = {"root": db.root}
    engines = {}
    for i, record in enumerate(parse(data.get("script")), 1):
        if i > MAX_ROWS:
            raise ValueError(f"每批最多 {MAX_ROWS} 行，请拆分剧本")
        try:
            row, args = _line(record, project, cast, seen, checked, db)
            slug = row["model"]
            if slug not in engines:
                engines[slug] = models.inspect(slug)
            rows.append(dict(row, position=i))
            requests.append(
                dict(args, title=(row["character"] + " · " + row["line_id"])[:70], collection=name)
            )
        except (ValueError, TypeError, KeyError) as e:
            errors.append("第 " + str(i) + " 条 · " + str(e))
    takes = sum(r["count"] for r in rows)
    if not rows and not errors:
        errors.append("没有待生成的台词")
    maximum = sum(4 if r.get("audition") else r["count"] for r in rows)
    guides = sorted(
        {g["id"] for r in rows for g in acting.guides({"beats": r.get("beats", [])})}
        | {r["performance"] for r in rows if r.get("performance")}
    )
    if maximum > MAX_TAKES:
        errors.append(f"每批最多 {MAX_TAKES} 条录音")
    missing = [
        info["name"] + " · " + info["reason"] for info in engines.values() if not info["available"]
    ]
    ready = not errors and not missing
    token = fingerprint([db.workspace_id, name, rows, requests, engines]) if ready else ""
    return (
        dict(
            name=name,
            project=project,
            rows=rows,
            takes=takes,
            guides=guides,
            max_takes=maximum,
            errors=errors,
            missing=missing,
            ready=ready,
            token=token,
        ),
        requests,
        engines,
    )


def plan(db, data):
    with db.lock:
        return _compile(db, data)[0]


def start(runner, data):
    db = runner.db
    with db.lock:
        preview, requests, engines = _compile(db, data)
        if preview["errors"] or preview["missing"]:
            raise ValueError("；".join((preview["errors"] + preview["missing"])[:4]))
        if preview["token"] != data.get("token"):
            raise ValueError("剧本、角色或模型已变化，请重新预检")
        project = preview["project"]
        for job in db.jobs.values():
            info = job.get("voice_batch")
            if info and job["project"] == project and info["token"] == preview["token"]:
                return snapshot(db, project, info["id"])
        uid = key()
        tasks = []
        for row, args in zip(preview["rows"], requests, strict=True):
            job = runner.prepare(args)
            if job["model_snapshot"] != engines[row["model"]]["snapshot"]:
                raise ValueError("模型文件已变化，请重新预检")
            job["voice_batch"] = dict(
                id=uid,
                line_id=row["line_id"],
                position=row["position"],
                name=preview["name"],
                offset=0,
                rows=len(requests),
                token=preview["token"],
            )
            tasks.append(job)
        runner.enqueue_script(tasks)
        return snapshot(db, project, uid)


def _groups(db, project):
    groups = defaultdict(list)
    for job in db.jobs.values():
        if "voice_batch" in job and job["project"] == project:
            groups[job["voice_batch"]["id"]].append(job)
    return groups


def _summary(jobs, details=True):
    if not jobs:
        raise ValueError("此项目没有该台词批次")
    groups = defaultdict(list)
    for job in jobs:
        groups[job["voice_batch"]["position"]].append(job)
    m = jobs[0]["voice_batch"]
    if sorted(groups) != list(range(1, m["rows"] + 1)):
        raise ValueError("批次台词记录不完整")
    rows = []
    for position, chain in sorted(groups.items()):
        original = next((j for j in chain if not j.get("retry_of")), None)
        if original is None:
            raise ValueError("台词缺少初始任务")
        pending = {j["id"]: j for j in chain}
        ids = []
        cur = original
        total = original["count"]
        while True:
            meta = cur["voice_batch"]
            if "audition" in original:
                config = original["audition"]
                if cur.get("audition") != dict(config, offset=len(ids)) or total not in (2, 4):
                    raise ValueError("智能候选补录信息不符")
                if cur["count"] + len(ids) == 4:
                    total = 4
            elif "audition" in cur:
                raise ValueError("补录不能更改候选模式")
            if (
                meta["offset"] != len(ids)
                or cur["done"] != len(cur["ids"])
                or cur["count"] + len(ids) != total
                or cur["seed"] != audition.take_seed(original, len(ids))
                or cur["speech"] != original["speech"]
                or cur["done"] > cur["count"]
                or len(cur["ids"]) != len(set(cur["ids"]))
                or any(
                    cur[k] != original[k] for k in ("model", "revision", "task", "prompt", "caption")
                )
                or any(meta[k] != m[k] for k in ("id", "name", "rows", "token"))
                or meta["line_id"] != original["voice_batch"]["line_id"]
            ):
                raise ValueError("批次补录记录不一致")
            ids.extend(cur["ids"])
            del pending[cur["id"]]
            if not pending:
                break
            cur = next((j for j in pending.values() if j.get("retry_of") == cur["id"]), None)
            if cur is None:
                raise ValueError("补录任务关系中断")
        p = cur["speech"]["profile"]
        rows.append(
            dict(
                line_id=line_id(meta["line_id"]),
                job=cur["id"],
                status=cur["status"],
                error=cur.get("error", ""),
                count=total,
                audition="audition" in original,
                ids=ids,
                character=p["name"],
                profile=p["id"],
                version=p["version"],
                prompt=cur["prompt"],
                caption=cur["caption"],
                emotion=cur["speech"]["emotion"],
                performance=cur["speech"].get("performance", {}).get("id", ""),
                **{
                    k: cur["speech"][k]
                    for k in ("protection", "contrast", "beats")
                    if k in cur["speech"]
                },
                pronunciation=cur["speech"].get("pronunciation", ""),
                scene=cur["speech"]["scene"],
                task=cur["task"],
                seed=original["seed"],
                position=position,
            )
        )
    if len({r["line_id"].casefold() for r in rows}) != len(rows):
        raise ValueError("台词编号重复")
    return dict(
        id=m["id"],
        name=m["name"],
        project=jobs[0]["project"],
        created=min(j["created"] for j in jobs),
        lines=len(rows),
        takes=sum(r["count"] for r in rows),
        done=sum(len(r["ids"]) for r in rows),
        active=sum(r["status"] in ("queued", "running") for r in rows),
        failed=sum(r["status"] in ("error", "cancelled") for r in rows),
        **({"rows": rows} if details else {}),
    )


def history(db, project):
    with db.lock:
        groups = _groups(db, category(project))
        return sorted(
            (_summary(jobs, False) for jobs in groups.values()),
            key=lambda x: x["created"],
            reverse=True,
        )


def snapshot(db, project, uid, *, include_deliveries=True):
    project = category(project)
    with db.lock:
        batch = _summary(_groups(db, project)[ident(uid)])
        receipts = []
        if include_deliveries and batch["done"] == batch["takes"]:
            # Edits belong to their starting line, not to every candidate used as a donor.
            # Do not add them to job counts, retry offsets or batch voice assessments.
            index = {take: r for r in batch["rows"] if r.get("beats") for take in r["ids"]}
            if index:
                for item in db.items.values():
                    meta = item.get("speech", {})
                    if item["project"] != project or "edit" not in meta:
                        continue
                    try:
                        row = index.get(voice_edit.origin(db, item))
                    except (KeyError, ValueError, AttributeError, TypeError):
                        continue
                    if row is not None:
                        row.setdefault("edits", []).append(
                            dict(
                                id=item["id"],
                                title=item["title"],
                                created=item["created"],
                                method=meta["edit"]["method"],
                            )
                        )
                for row in batch["rows"]:
                    if "edits" in row:
                        row["edits"].sort(key=lambda x: x["created"], reverse=True)
            # Display saved choices even after a restart. Verify WAV/ZIP bytes on export and reveal.
            for root in subdirs(folder(db, project, DELIVERIES)):
                try:
                    rec = unseal(safe_path(root, "record.json"))
                    if rec["batch"] != uid:
                        continue
                    selection = rec["choices"]
                    if (
                        _export_id(uid, selection) != root.name
                        or _selection(db, batch, selection, check_audio=False) != selection
                    ):
                        continue
                    receipts.append(dict(id=root.name, choices=selection, created=rec["created"]))
                except (KeyError, ValueError, OSError, TypeError):
                    # Do not block playback or valid exports. Full verification reports damaged packages.
                    continue
        return dict(batch, deliveries=sorted(receipts, key=lambda r: r["created"], reverse=True))


def cancel(runner, project, uid):
    with runner.db.lock:
        for row in snapshot(runner.db, project, uid)["rows"]:
            if row["status"] in ("queued", "running"):
                runner.cancel(row["job"])
        return snapshot(runner.db, project, uid)


def retry(runner, project, uid):
    with runner.db.lock:
        rows = snapshot(runner.db, project, uid)["rows"]
        jobs = [
            runner.prepare_retry(r["job"])
            for r in rows
            if r["status"] in ("cancelled", "error") and len(r["ids"]) < r["count"]
        ]
        if not jobs:
            raise ValueError("没有需要补录的台词")
        runner.enqueue_script(jobs)
        return snapshot(runner.db, project, uid)


DELIVERIES = "voice-deliveries"


def _check_take(db, batch, row, index, uid):
    """A take must match the precise job and variant, including partial retries."""
    try:
        item = db.get(ident(uid))
        job = db.jobs[item["batch"]]
        meta = job["voice_batch"]
        variant = index - meta["offset"]
        expected = audition.recipe(job, variant)
        audition.check_take(job, item["speech"], variant)
        if (
            not 0 <= variant < len(job["ids"])
            or job["ids"][variant] != uid
            or item["variant"] != variant + 1
            or item["voice_batch"] != meta
            or meta["id"] != batch["id"]
            or meta["line_id"] != row["line_id"]
            or meta["position"] != row["position"]
            or item["project"] != batch["project"]
            or item["seed"] != audition.take_seed(job, variant)
            or any(
                item["speech"].get(k) != expected.get(k)
                for k in (
                    "profile",
                    "performance",
                    "emotion",
                    "pronunciation",
                    "pace",
                    "direction",
                    "beats",
                    "protection",
                    "contrast",
                )
            )
            or any(item[k] != job[k] for k in ("model", "revision", "prompt", "caption", "task"))
        ):
            raise ValueError("录音与台词批次不匹配")
    except (TypeError, KeyError, IndexError, ValueError) as exc:
        raise ValueError("候选与台词记录不匹配 · " + row["line_id"]) from exc


def _selection(db, batch, choices, *, check_audio=True):
    if batch["active"] or batch["done"] != batch["takes"]:
        raise ValueError("请先完成或补录所有台词")
    if not isinstance(choices, dict) or set(choices) - {r["line_id"] for r in batch["rows"]}:
        raise ValueError("台词选版参数无效")
    selected = {}
    for row in batch["rows"]:
        code = row["line_id"]
        uid = ident(choices.get(code, row["ids"][0]))
        source = uid
        if uid not in row["ids"]:
            try:
                source = voice_edit.origin(db, db.get(uid), check_audio=check_audio)
            except (KeyError, ValueError, AttributeError, IndexError, TypeError, OSError) as exc:
                raise ValueError("编辑候选与台词编号不匹配 · " + code) from exc
            if source not in row["ids"]:
                raise ValueError("候选与台词编号不匹配 · " + code)
        _check_take(db, batch, row, row["ids"].index(source), source)
        selected[code] = uid
    return selected


def _export_id(uid, selected):
    return fingerprint([uid, selected])[:20]


def exported(db, project, export_id):
    root = safe_path(folder(db, project, DELIVERIES), ident(export_id))
    receipt = unseal(safe_path(root, "record.json"))
    path = safe_path(root, "dialogue.zip")
    uid = receipt["batch"]
    if (
        _export_id(uid, receipt["choices"]) != export_id
        or receipt["choices"]
        != _selection(db, snapshot(db, project, uid, include_deliveries=False), receipt["choices"])
        or digest(path) != receipt["sha256"]
    ):
        raise ValueError("台词包及记录不一致")
    return dict(receipt, id=export_id, path=str(path))


def export(db, project, uid, choices):
    project = category(project)
    batch = snapshot(db, project, uid)
    selected = _selection(db, batch, choices)
    export_id = _export_id(uid, selected)
    with db.render_lock:
        base = folder(db, project, DELIVERIES, write=True)
        if not safe_path(base, export_id).exists():
            with publish(base, export_id) as dest:
                path = dest / "dialogue.zip"
                lines = []
                with ZipFile(path, "w") as z:
                    for code, item_id in selected.items():
                        item = db.get(item_id)
                        speech_output.validate(item)
                        meta = item["speech"]
                        p = meta["profile"]
                        wav = db.source(item_id)
                        if digest(wav) != item["sha256"]:
                            raise ValueError("录音已变化 · " + code)
                        z.write(wav, f"audio/{code}.wav")
                        z.writestr(f"subtitles/{code}.srt", speech_output.subtitles(item))
                        lines.append(
                            dict(
                                line_id=code,
                                item_id=item_id,
                                profile=p["id"],
                                character=p["name"],
                                version=p["version"],
                                speaker=p["speaker"],
                                reference_sha256=p.get("reference", {}).get("sha256"),
                                scene=meta["scene"],
                                emotion=meta["emotion"],
                                performance=meta.get("performance", {}).get("id"),
                                performance_sha256=meta.get("performance", {}).get("sha256"),
                                pronunciation=meta.get("pronunciation", ""),
                                **{
                                    k: meta[k] for k in ("protection", "contrast", "beats") if k in meta
                                },
                                **(
                                    dict(edit=meta["edit"], segments=meta["segments"])
                                    if "edit" in meta
                                    else dict(candidate=meta["screening"]["index"] + 1)
                                    if "screening" in meta
                                    else {}
                                ),
                                **{
                                    k: item[k]
                                    for k in (
                                        "prompt",
                                        "caption",
                                        "seed",
                                        "task",
                                        "duration",
                                        "sha256",
                                        "model",
                                        "revision",
                                    )
                                },
                            )
                        )
                    z.writestr(
                        "manifest.json",
                        json.dumps(
                            dict(schema=1, project=project, batch=uid, name=batch["name"], lines=lines),
                            ensure_ascii=False,
                            indent=2,
                        )
                        + "\n",
                    )
                seal(
                    dest / "record.json",
                    as_record(dict(batch=uid, sha256=digest(path), choices=selected, lines=len(lines))),
                )
        return exported(db, project, export_id)


def verify(db):
    errors = []
    total = 0
    deliveries = 0
    for project in db.registry.by_id.values():
        try:
            for uid, jobs in _groups(db, project).items():
                batch = _summary(jobs)
                ident(uid)
                for row in batch["rows"]:
                    for index, item_id in enumerate(row["ids"]):
                        _check_take(db, batch, row, index, item_id)
                total += 1
            for path in subdirs(folder(db, project, DELIVERIES)):
                exported(db, project, path.name)
                deliveries += 1
        except (KeyError, TypeError, ValueError, AttributeError, OSError, IndexError) as exc:
            errors.append(f"台词批次异常 {project} · {exc}")
    return errors, total, deliveries
