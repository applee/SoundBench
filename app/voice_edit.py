"""Non-destructive local retakes and comping of immutable speech cues."""

import tempfile
from pathlib import Path

import numpy as np

from . import audition, speech_output, voice_scores
from . import voice_timing as timing
from .production import fingerprint
from .records import category, digest, ident, numeric, read_json, safe_path, text


def link(item):
    # Titles, annotations and favorites may change after a take was made.
    return dict(id=item["id"], sha256=item["sha256"], recipe=fingerprint(item["speech"]))


def _directed(item):
    s = item.get("speech", {})
    return (
        item.get("type") == "voice"
        and bool(s.get("profile", {}).get("reference"))
        and bool(s.get("beats"))
    )


def _compatible(a, b):
    if not _directed(b) or any(
        a.get(k) != b.get(k) for k in ("project_id", "model", "revision", "prompt")
    ):
        return False
    old, new = a["speech"], b["speech"]
    return (
        old["profile"] == new["profile"]
        and old.get("pronunciation") == new.get("pronunciation")
        and [v["text"] for v in old["beats"]] == [v["text"] for v in new["beats"]]
    )


def origin(db, item, *, check_audio=False):
    """Follow only the base of each edit. A donor does not acquire the edited line."""
    seen = set()
    while "edit" in item.get("speech", {}):
        if item["id"] in seen:
            raise ValueError("编辑来源形成循环")
        seen.add(item["id"])
        edit = item["speech"]["edit"]
        if not isinstance(edit, dict) or edit.get("method") not in ("retake", "compose"):
            raise ValueError("编辑来源无效")
        base = db.get(ident(edit["base"]["id"]))
        if (
            edit["base"] != link(base)
            or not _compatible(base, item)
            or item["speech"]["scene"] != base["speech"]["scene"]
        ):
            raise ValueError("编辑来源和台词不符")
        if check_audio:
            verify(db, item)
        item = base
    return item["id"]


def _read_pcm(path, item):
    speech_output.validate(item)
    data = voice_scores.read_audio(path, item["sha256"])
    if len(data) != item["speech"]["segments"][-1]["end_frame"]:
        raise ValueError("来源配音长度已改变")
    return np.rint(data * 32768).astype("<i2")


def _source(db, data):
    item = db.get(ident(data.get("id")))
    if not _directed(item) or item["project"] != category(data.get("project", "")):
        raise ValueError("请在原项目选择已分句的固定角色对白")
    return item, _read_pcm(db.source(item["id"]), item)


def editor(db, data):
    item, x = _source(db, data)
    meta = item["speech"]
    with db.lock:
        candidates = [
            dict(
                id=v["id"],
                title=v["title"],
                seed=v.get("seed"),
                created=v["created"],
                beats=[
                    dict(
                        emotion=b.get("performance", {}).get("emotion", "原声"),
                        protection=b["protection"],
                        pause_ms=b["pause_ms"],
                        stress=b["stress"],
                    )
                    for b in v["speech"]["beats"]
                ],
            )
            for v in db.items.values()
            if _compatible(item, v)
        ]
    candidates.sort(key=lambda v: v["created"], reverse=True)
    return dict(
        id=item["id"],
        sha256=item["sha256"],
        candidates=candidates,
        edit=meta.get("edit"),
        segments=[dict(c, **timing.inspect(timing.clip(x, c))) for c in meta["segments"]],
    )


def _assemble(db, data):
    if set(data) - {"project", "id", "parts", "title"}:
        raise ValueError("组合参数无效")
    base, pcm = _source(db, data)
    rows = data.get("parts")
    s = base["speech"]
    n = len(s["beats"])
    if not isinstance(rows, list) or len(rows) != n:
        raise ValueError("每段都需要对应的录音")
    assets = {base["id"]: (base, pcm)}
    parts = []
    lines = []
    beats = []
    for i, row in enumerate(rows):
        if not isinstance(row, dict) or set(row) - {"source", "pause_ms", "cuts"}:
            raise ValueError("片段来源或调整参数无效")
        uid = ident(row.get("source"))
        if uid not in assets:
            take = db.get(uid)
            if not _compatible(base, take):
                raise ValueError("请用同项目、音色版本、读音、台词和分句一致的候选")
            assets[uid] = (take, _read_pcm(db.source(uid), take))
        source, raw = assets[uid]
        m = source["speech"]
        cue = m["segments"][i]
        pause = numeric(
            row.get("pause_ms", s["beats"][i]["pause_ms"]),
            0,
            3000 if i + 1 < n else 0,
            "段后停顿",
            True,
        )
        x, cuts = timing.shorten(timing.clip(raw, cue), row.get("cuts", []))
        lines.append((cue, x))
        beats.append(dict(m["beats"][i], pause_ms=pause))
        parts.append(dict(source=link(source), pause_ms=pause, cuts=cuts))
    wave, cues = timing.join(lines, beats)
    edit = dict(method="compose", base=link(base), parts=parts)
    recipe = {
        k: v for k, v in s.items() if k not in ("sampling", "screening", "gain", "edit", "edge_fade_ms")
    }
    recipe.update(beats=beats, segments=cues, edit=edit)
    return base, list(assets), wave, recipe


def compose(db, data, *, preview=False):
    with db.render_lock:
        base, parents, x, recipe = _assemble(db, data)
        audio = timing.encode(x)
        if preview:
            return audio
        if len(parents) == 1 and all(
            not p["cuts"] and p["pause_ms"] == b["pause_ms"]
            for p, b in zip(recipe["edit"]["parts"], base["speech"]["beats"], strict=True)
        ):
            raise ValueError("请先更换片段或调整停顿")
        props = {k: base[k] for k in ("project", "type", "task", "model", "revision", "prompt")}
        title = text(data.get("title", ""), 80, False) or (base["title"][:68] + " · 组合")
        props.update(
            kind="generated",
            engine="soundbench-edit",
            parents=parents,
            title=title,
            caption="".join(c["spoken"] for c in recipe["segments"]),
            speech=recipe,
        )
        with tempfile.TemporaryDirectory(dir=db.runtime) as tmp:
            path = Path(tmp) / "comp.wav"
            path.write_bytes(audio)
            return db.add(path, props)


def prepare_retake(runner, data):
    if set(data) - {
        "id",
        "project",
        "part",
        "seed",
        "title",
        "protection",
        "performance",
        "stress",
        "contrast",
        "count",
        "collection",
    }:
        raise ValueError("局部重录参数无效")
    base, _ = _source(runner.db, data)
    s = base["speech"]
    part = numeric(data.get("part"), 1, len(s["beats"]), "重录段号", True)
    beats = []
    for i, b in enumerate(s["beats"], 1):
        row = {k: v for k, v in b.items() if k not in ("performance", "contrast")}
        if "performance" in b:
            row["performance"] = b["performance"]["id"]
        if i == part:
            for k in ("performance", "stress", "protection", "contrast"):
                if k in data:
                    row[k] = data[k]
            if row.get("performance") == "":
                del row["performance"]
                if "protection" not in data:
                    row["protection"] = "natural"
        beats.append(row)
    pairs = "contrast" in data
    spec = dict(
        task="voice",
        project=base["project"],
        prompt=base["prompt"],
        scene=s["scene"],
        profile=s["profile"]["id"],
        beats=beats,
        pronunciation=s.get("pronunciation", ""),
        seed=data.get(
            "seed",
            base.get("seed")
            if base.get("seed") is not None
            else (s["segments"][part - 1]["seed"] - (part - 1) * 0x9E3779B9) % 2**32,
        ),
        count=data.get("count", 2 if pairs else 1),
        audition=pairs,
        collection=data.get("collection", ""),
        title=data.get("title") or (base["title"][:54] + f" · 重录 {part}"),
    )
    job = runner.prepare(spec)
    if job["revision"] != base["revision"]:
        raise ValueError("重录要求使用相同的模型修订")
    job["retake"] = dict(method="retake", base=link(base), part=part)
    return job


def retake(runner, data):
    return runner._enqueue(prepare_retake(runner, data))


def locked(root, job, recipe):
    """Read on the worker again. Never accept a user-provided path or an unbound cue."""
    spec = job["retake"]
    uid = ident(spec["base"]["id"])
    library = safe_path(root, "library")
    source = read_json(safe_path(library, uid + ".json"))
    if (
        not _directed(source)
        or source["id"] != uid
        or spec["base"] != link(source)
        or spec.get("method") != "retake"
        or set(spec) != {"method", "base", "part"}
        or any(source[k] != job[k] for k in ("model", "revision", "task", "prompt"))
    ):
        raise ValueError("局部重录来源不匹配")
    original = source["speech"]
    pcm = _read_pcm(safe_path(library, uid + ".wav"), source)
    position = numeric(spec["part"], 1, len(original["beats"]), "重录段号", True) - 1
    if (
        recipe["profile"] != original["profile"]
        or recipe.get("pronunciation") != original.get("pronunciation")
        or len(recipe["beats"]) != len(original["beats"])
    ):
        raise ValueError("重录须保留原角色版本和分句")
    for i, (a, b) in enumerate(zip(original["beats"], recipe["beats"], strict=True)):
        required = (
            ("text", "pause_ms")
            if i == position
            else ("text", "pause_ms", "performance", "protection", "stress")
        )
        if any(a.get(k) != b.get(k) for k in required) or (i != position and "contrast" in b):
            raise ValueError("锁定段表演或时间已改变")
    return spec, original, pcm


def splice(pickup, recipe, new, recording, path):
    spec, old, pcm = pickup
    position = spec["part"] - 1
    lines = [(cue, timing.clip(pcm, cue)) for cue in old["segments"]]
    lines[position] = (new["segments"][0], recording)
    result, cues = timing.join(lines, recipe["beats"])
    path.write_bytes(timing.encode(result))
    return dict(
        recipe,
        segments=cues,
        edit=spec,
        sampling=new["sampling"],
        edge_fade_ms=new["edge_fade_ms"],
        gain=new["gain"],
    )


def check_result(root, job, meta, index, path):
    recipe = audition.recipe(job, index)
    spec, old, pcm = locked(root, job, recipe)
    if meta.get("edit") != spec or any(meta.get(k) != v for k, v in recipe.items() if k != "segments"):
        raise ValueError("重录设置与任务不匹配")
    x = voice_scores.read_audio(path, digest(path))
    lines = []
    for i, (a, b, target) in enumerate(
        zip(old["segments"], meta["segments"], recipe["segments"], strict=True)
    ):
        if i == spec["part"] - 1:
            if b["seed"] != (audition.take_seed(job, index) + i * 0x9E3779B9) % 2**32 or any(
                b.get(k) != v for k, v in target.items()
            ):
                raise ValueError("重录的种子或文字与任务不符")
            lines.append((b, np.rint(timing.clip(x, b) * 32768).astype("<i2")))
        else:
            lines.append((a, timing.clip(pcm, a)))
    expected, cues = timing.join(lines, recipe["beats"])
    if cues != meta["segments"] or not np.array_equal(x * 32768, expected):
        raise ValueError("局部重录覆盖了锁定段")


def verify(db, item):
    """Reconstruct every non-generated sample from its pinned source at backup/restore."""
    meta = item["speech"]
    edit = meta.get("edit")
    if edit is None:
        if item.get("engine") == "soundbench-edit" or "retake" in db.jobs.get(item.get("batch"), {}):
            raise ValueError("缺少剪辑来源")
        return
    if edit["method"] == "retake":
        job = db.jobs[ident(item["batch"])]
        index = item["variant"] - 1
        if (
            index < 0
            or job["ids"][index] != item["id"]
            or item["parents"] != [edit["base"]["id"]]
            or item["seed"] != audition.take_seed(job, index)
        ):
            raise ValueError("重录任务与记录不符")
        check_result(db.root, job, meta, index, db.source(item["id"]))
        return
    if edit["method"] != "compose" or item.get("engine") != "soundbench-edit":
        raise ValueError("未知的声音编辑")
    data = dict(
        id=edit["base"]["id"],
        project=item["project"],
        parts=[
            dict(
                source=p["source"]["id"],
                pause_ms=p["pause_ms"],
                cuts=[dict(index=c["index"], remove_ms=c["remove_ms"]) for c in p["cuts"]],
            )
            for p in edit["parts"]
        ],
    )
    base, parents, x, recipe = _assemble(db, data)
    if (
        not _compatible(base, item)
        or recipe != meta
        or item["parents"] != parents
        or not np.array_equal(x, _read_pcm(db.source(item["id"]), item))
    ):
        raise ValueError("组合录音与原片段不匹配")
