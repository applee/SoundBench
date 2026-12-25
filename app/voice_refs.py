"""Immutable reference audio and its exact spoken transcript, owned by one project."""

from __future__ import annotations

import re
import secrets
import shutil
import wave

import numpy as np
from scipy.signal import resample_poly

from . import dsp
from .model_catalog import CLONE, DESIGN, builtin
from .production import as_record, fingerprint, folder, publish, seal, subdirs, unseal
from .records import SCHEMA, category, digest, directory, ident, key, numeric, safe_path

RATE = 24000
ROOT = "voice-references"

# These short rehearsal lines are spoken by the original actor. They are never
# appended to the user's text or sent as a Base model instruction.
REHEARSALS = {
    "激昂": "杀！杀！杀！冲啊！杀啊！弟兄们，快跟我上啊！",
    "蓄力怒喝": "来啊！还有谁？还有谁敢与我一战！来！接我一刀！",
    "震声军令": "不许退！听见没有？顶住！顶住啊！众将士，随我杀！",
    "紧迫": "箭来了！快，快，快！快举盾！敌人在山上！",
    "愤怒": "大胆！你敢再说一遍？给我拿下！来人！",
    "轻声": "嘘，小点声。不要惊动他们，跟我走，快。",
    "低落": "他走了。只剩下我一个人了。回不去了……",
    "欣喜": "哈哈哈哈！真是太好了！我们赢了！哈哈哈哈！",
}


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
            or row["origin"] not in ("design", "library", "rehearsal")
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
        elif row["origin"] == "rehearsal":
            ident(row["profile"])
            _line(row["emotion"], 24)
            _line(row["script"], 72)
            if row["tail_pad_ms"] not in (0, 160):
                raise ValueError("表演样声补白记录不符")
            numeric(row["seed"], 0, 2**32 - 1, "种子", True)
            if (
                row["emotion"] == "随样声"
                or row["model"] != builtin(CLONE).repo
                or not re.fullmatch("[0-9a-f]{40}", row["revision"])
                or not re.fullmatch("[0-9a-f]{64}", row["source_sha256"])
            ):
                raise ValueError("表演样声来源不完整")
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
    if row["origin"] == "rehearsal":
        raise ValueError("表演样声只能供原音色版本使用")
    return dict(data, speaker="reference", reference=_link(row))


def _source(root, pid, uid):
    base = safe_path(safe_path(root, "projects"), ident(pid) if pid else "common")
    return _read(safe_path(safe_path(base, ROOT), ident(uid)), pid)


def resolve(root, profile):
    ref = profile["reference"]
    row, path = _source(root, profile["project_id"], ref["id"])
    if row["origin"] == "rehearsal" or _link(row) != ref:
        raise ValueError("样声或逐字稿已变化，请核对角色版本")
    return path, row["prompt"]


def performance_link(row, profile):
    if (
        row["origin"] != "rehearsal"
        or row["profile"] != profile["id"]
        or row["project_id"] != profile["project_id"]
        or row["source_sha256"] != profile.get("reference", {}).get("sha256")
    ):
        raise ValueError("表演样声与角色版本不匹配")
    return dict(_link(row), profile=profile["id"], emotion=row["emotion"])


def acting(db, project, profile, data):
    """Accept a project-owned ID or one unambiguous emotion. Never accept a client snapshot."""
    if "beats" in data:
        beats = data["beats"]
        if not isinstance(beats, list) or not 1 <= len(beats) <= 8 or "performance" in data:
            raise ValueError("请提供 1–8 段独立的分句表演")
        pinned = []
        for beat in beats:
            if not isinstance(beat, dict):
                raise ValueError("分句须为对象")
            if "performance" in beat:
                row, _ = _sample(db, project, ident(beat["performance"]))
                beat = dict(beat, performance=performance_link(row, profile))
            pinned.append(beat)
        return dict(data, beats=pinned)
    uid = data.get("performance")
    emotion = data.get("emotion", "随样声")
    if "performance" not in data:
        if not profile.get("reference") or emotion == "随样声":
            return data
        matches = [
            r
            for r in listing(db, project, errors={})
            if r.get("profile") == profile["id"] and r.get("emotion") == emotion
        ]
        if len(matches) != 1:
            raise ValueError("请先为此音色排练该情绪。有多个同名版本时请指定表演样声 ID")
        uid = matches[0]["id"]
    row, _ = _sample(db, project, uid)
    link = performance_link(row, profile)
    if "emotion" in data and emotion != link["emotion"]:
        raise ValueError("情绪与表演样声不一致")
    return dict(data, performance=link, emotion=link["emotion"])


def render_sources(root, meta):
    """Resolve an immutable original and all named guides inside the same project."""
    from .acting import guides

    profile = meta["profile"]
    original = resolve(root, profile)
    sources = {}
    for ref in guides(meta):
        row, path = _source(root, profile["project_id"], ref["id"])
        if performance_link(row, profile) != ref or (
            "performance" in meta and row["emotion"] != meta["emotion"]
        ):
            raise ValueError("表演样声或逐字稿已改变")
        sources[ref["id"]] = (path, row["prompt"])
    return original, sources


def for_render(root, meta):
    original, sources = render_sources(root, meta)
    return sources[meta["performance"]["id"]] if "performance" in meta else original


def rehearse(manager, data):
    from . import speech

    if set(data) - {"project", "profile", "emotion", "seed", "prompt"}:
        raise ValueError("排练只接受项目、音色版本、情绪、示范台词和种子")
    project = category(data.get("project", ""))
    emotion = _line(data.get("emotion"), 24)
    if emotion == "随样声":
        raise ValueError("请填写具体的表演情绪")
    prompt = _line(data.get("prompt", REHEARSALS.get(emotion)), 72)
    seed = numeric(data.get("seed", 71), 0, 2**32 - 1, "种子", True)
    request = dict(project=project, task="voice", profile=data.get("profile"), prompt=prompt)
    spec = speech.plan(manager.db, request)
    actor = spec["speech"]["profile"]
    if not actor.get("reference"):
        raise ValueError("请选用固定声线。预设音色可直接填写表演指令")
    if len(spec["speech"]["segments"]) != 1 or len(spec["caption"]) > 72:
        raise ValueError("示范台词请控制在 72 字以内的单段")
    spec.update(seed=seed)
    info = manager.probe(CLONE, manager.library.store.selected(CLONE), sample=spec)
    uid = ident(info["sample"].rsplit("/", 1)[-1])
    resolve(manager.db.root, actor)
    return _publish(
        manager.db,
        dict(project=project, label=f"{actor['name']} · {emotion}", prompt=spec["caption"]),
        manager.sample(uid),
        dict(
            origin="rehearsal",
            model=builtin(CLONE).repo,
            revision=info["revision"],
            profile=actor["id"],
            source_sha256=actor["reference"]["sha256"],
            script=spec["prompt"],
            emotion=emotion,
            seed=seed,
        ),
    )


def stage_preview(root, target, profile):
    """The isolated probe can read only a verified reference in its temporary workspace."""
    src, _ = resolve(root, profile)
    dest = directory(
        directory(directory(directory(target, "projects"), profile["project_id"] or "common"), ROOT),
        profile["reference"]["id"],
    )
    for part in ("sample.wav", "record.json"):
        shutil.copyfile(safe_path(src.parent, part), dest / part)


def _rehearsal_pad(mono):
    # A guide ending in speech can leak its last syllable into the next take.
    # Preserve every sample and the 20 s limit. Check the last six 10 ms frames.
    tail = mono[-1440:].reshape(-1, 240)
    exposed = np.mean(tail**2, axis=1).max() > 10 ** (-36 / 10)
    return 160 if exposed and len(mono) + 3840 <= 20 * RATE else 0


def _publish(db, data, source, details):
    project = category(data.get("project", ""))
    label = _line(data.get("label"), 60)
    transcript = _line(data.get("prompt"), 180)
    with source.open("rb") as stream:
        kind, bits, rate, channels, frames = dsp._header(stream)
        if details["origin"] == "rehearsal" and (kind, bits, rate, channels) != (1, 16, RATE, 1):
            raise ValueError("排练需 24 kHz 单声道 PCM16 录音")
        numeric(frames / rate, 3, 20, "样声时长（秒），请使用 3–20 秒的独立人声")
    rate, sound = dsp._read(source)
    mono = sound.mean(axis=1)
    if rate != RATE:
        mono = resample_poly(mono, RATE, rate)
    if not np.isfinite(mono).all() or np.std(mono) < 0.0001:
        raise ValueError("样声过轻或没有有效声音")
    pad = 0
    if details["origin"] == "rehearsal":
        pad = _rehearsal_pad(mono)
        details = dict(details, tail_pad_ms=pad)
    with db.lock:
        db.enroll(project)
        parent = folder(db, project, ROOT, write=True)
        uid = key()
        with publish(parent, uid) as dest:
            path = dest / "sample.wav"
            if details["origin"] in ("design", "rehearsal") and not pad:
                shutil.copyfile(source, path)
            else:
                if pad:
                    pcm = np.pad((mono * 32768).astype("<i2"), (0, pad * RATE // 1000))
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
                    duration=(len(mono) + pad * RATE // 1000) / RATE,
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
