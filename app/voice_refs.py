"""Immutable reference audio and its exact spoken transcript, owned by one project."""

from __future__ import annotations

import re
import secrets
import shutil
import wave

import numpy as np
from scipy.signal import resample_poly

from . import dsp
from .model_catalog import DESIGN, builtin
from .production import as_record, fingerprint, folder, publish, seal, subdirs, unseal
from .records import SCHEMA, category, digest, directory, ident, key, numeric, safe_path

RATE = 24000
ROOT = "voice-references"


def _line(value, limit):
    from .speech import _plain

    line = _plain(value, limit)
    if not any(c.isalnum() for c in line):
        raise ValueError("请填写可朗读的文本")
    return line


def design_spec(data):
    if set(data) - {"label", "style", "prompt", "project", "seed"}:
        raise ValueError("请用设定和短句设计原创声线")
    category(data.get("project", ""))
    _line(data.get("label"), 60)
    style = _line(data.get("style"), 360)
    prompt = _line(data.get("prompt"), 72)
    seed = numeric(data.get("seed", secrets.randbits(32)), 0, 2**32 - 1, "种子", True)
    return dict(
        task="design",
        seed=seed,
        caption=prompt,
        prompt=prompt,
        speech=dict(
            profile={},
            scene="设计",
            instruct=style,
            language="chinese",
            pause_ms=0,
            segments=[dict(line=1, text=prompt, spoken=prompt)],
        ),
    )


def _read(path, pid, *, check=True):
    try:
        row = unseal(safe_path(path, "record.json"))
        wav = safe_path(path, "sample.wav")
        if (
            row["schema"] != SCHEMA
            or ident(row["id"]) != path.name
            or row["project_id"] != pid
            or row["origin"] not in ("design", "library")
            or not wav.is_file()
            or not re.fullmatch("[0-9a-f]{64}", row["sha256"])
        ):
            raise ValueError("样声记录不匹配")
        _line(row["prompt"], 180)
        _line(row["label"], 60)
        numeric(row["duration"], 3, 20, "样声时长")
        if row["origin"] == "design":
            _line(row["style"], 360)
            numeric(row["seed"], 0, 2**32 - 1, "种子", True)
            if row["model"] != builtin(DESIGN).repo or not re.fullmatch(
                "[0-9a-f]{40}", row["revision"]
            ):
                raise ValueError("设计模型修订异常")
        else:
            ident(row["item"])
            _line(row["rights"], 220)
            if row["consent"] is not True:
                raise ValueError("缺少使用授权记录")
        if check:
            if digest(wav) != row["sha256"]:
                raise ValueError("样声 WAV 摘要不符")
            with wave.open(str(wav), "rb") as reader:
                if (
                    reader.getframerate(),
                    reader.getnchannels(),
                    reader.getsampwidth(),
                    reader.getnframes(),
                ) != (RATE, 1, 2, round(row["duration"] * RATE)):
                    raise ValueError("样声格式不符")
        return row, wav
    except (ValueError, KeyError, TypeError, OSError, wave.Error, EOFError) as e:
        raise ValueError("样声不可用 · " + path.name + " · " + str(e)) from e


def listing(db, project, *, check=False, errors=None):
    if project and project not in db.registry.records:
        return []
    pid = db.registry.pid(project)
    rows = []
    for path in subdirs(folder(db, project, ROOT)):
        try:
            rows.append(_read(path, pid, check=check)[0])
        except ValueError as exc:
            if errors is None:
                raise
            errors[path.name] = str(exc)
    return sorted(rows, key=lambda r: r["created"], reverse=True)


def _sample(db, project, uid):
    return _read(safe_path(folder(db, project, ROOT), ident(uid)), db.registry.pid(project))


def audio(db, project, uid):
    return _sample(db, category(project), uid)[1]


def _link(row):
    # No file path, reference transcript, or authorization text in a take or its export.
    return dict(id=row["id"], label=row["label"], sha256=row["sha256"], record_sha256=fingerprint(row))


def bind(db, project, data):
    if "reference" not in data:
        return data
    if data.get("speaker", "reference") != "reference":
        raise ValueError("预设音色与样声只能选择一种")
    row, _ = _sample(db, project, data["reference"])
    return dict(data, speaker="reference", reference=_link(row))


def resolve(root, profile):
    pid = profile["project_id"]
    base = safe_path(safe_path(root, "projects"), ident(pid) if pid else "common")
    ref = profile["reference"]
    row, path = _read(safe_path(safe_path(base, ROOT), ident(ref["id"])), pid)
    if _link(row) != ref:
        raise ValueError("样声或逐字稿已变化，请核对角色版本")
    return path, row["prompt"]


def stage_preview(root, target, profile):
    """The isolated probe can read only a verified reference in its temporary workspace."""
    src, _ = resolve(root, profile)
    dest = directory(
        directory(directory(directory(target, "projects"), profile["project_id"] or "common"), ROOT),
        profile["reference"]["id"],
    )
    for part in ("sample.wav", "record.json"):
        shutil.copyfile(safe_path(src.parent, part), dest / part)


def _publish(db, data, source, details):
    project = category(data.get("project", ""))
    label = _line(data.get("label"), 60)
    transcript = _line(data.get("prompt"), 180)
    with source.open("rb") as stream:
        _, _, rate, _, frames = dsp._header(stream)
        numeric(frames / rate, 3, 20, "样声时长（秒），请使用 3–20 秒的独立人声")
    rate, sound = dsp._read(source)
    mono = sound.mean(axis=1)
    if rate != RATE:
        mono = resample_poly(mono, RATE, rate)
    if not np.isfinite(mono).all() or np.std(mono) < 0.0001:
        raise ValueError("样声过轻或没有有效声音")
    with db.lock:
        db.enroll(project)
        parent = folder(db, project, ROOT, write=True)
        uid = key()
        with publish(parent, uid) as dest:
            path = dest / "sample.wav"
            if details["origin"] == "design":
                shutil.copyfile(source, path)
            else:
                pcm = np.rint(mono * (32767 / max(1, float(np.max(np.abs(mono)))))).astype("<i2")
                with wave.open(str(path), "wb") as w:
                    w.setparams((1, 2, RATE, len(pcm), "NONE", ""))
                    w.writeframes(pcm.tobytes())
            record = as_record(
                dict(
                    id=uid,
                    project_id=db.registry.pid(project),
                    label=label,
                    prompt=transcript,
                    sha256=digest(path),
                    duration=len(mono) / RATE,
                    **details,
                )
            )
            seal(dest / "record.json", record)
        db.touch()
    return record


def designed(db, data, spec, source, revision):
    return _publish(
        db,
        data,
        source,
        dict(
            origin="design",
            model=builtin(DESIGN).repo,
            revision=revision,
            seed=spec["seed"],
            style=spec["speech"]["instruct"],
        ),
    )


def from_item(db, data):
    if (
        set(data) - {"project", "item", "label", "prompt", "consent", "rights"}
        or data.get("consent") is not True
    ):
        raise ValueError("请确认你有权将该声音和文本用于语音合成")
    rights = _line(data.get("rights"), 220)
    project = category(data.get("project", ""))
    item = db.get(ident(data.get("item")))
    if item["project"] != project:
        raise ValueError("只能使用本项目原件")
    src = db.source(item["id"])
    if digest(src) != item["sha256"]:
        raise ValueError("原始音频已变化")
    return _publish(
        db,
        data,
        src,
        dict(
            origin="library", item=item["id"], source_sha256=item["sha256"], rights=rights, consent=True
        ),
    )
