"""Frame-accurate speech exports from the stored PCM. No inference or disk caches."""

import json
import wave
from io import BytesIO
from zipfile import ZipFile

from . import acting, models, speech
from .production import as_record, folder, publish, seal, subdirs, unseal
from .records import digest, ident, numeric, safe_path


def validate(item):
    """Validate cue boundaries against the recorded take before indexing or slicing."""
    try:
        meta = item["speech"]
        profile = meta["profile"]
        ident(profile["id"])
        if profile.get("reference"):
            if item.get("model") != models.VOICE_CLONE.id:
                raise ValueError("固定声线必须使用 Base 模型")
            speech.check_profile(profile)
        numeric(profile["version"], 1, 2**31, "音色版本", True)
        if profile["project_id"] != item["project_id"] or item["task"] != item["type"]:
            raise ValueError("音色项目或任务不匹配")
        if item["channels"] != 1 or item["sample_rate"] != speech.RATE:
            raise ValueError("配音应为 24 kHz 单声道")
        expected = speech.prepare(profile, dict(meta, prompt=item["prompt"], task=item["task"]))
        if expected["caption"] != item["caption"] or expected["speech"]["instruct"] != meta["instruct"]:
            raise ValueError("配音原文、读法或表演设置不一致")
        total = round(speech.RATE * item["duration"])
        start = 0
        for key in ("beats", "protection", "contrast"):
            if expected["speech"].get(key) != meta.get(key):
                raise ValueError("分句或声线策略与原文不一致")
        for index, (line, cue) in enumerate(
            zip(expected["speech"]["segments"], meta["segments"], strict=True)
        ):
            if any(cue[k] != v for k, v in line.items()):
                raise ValueError("台词与录制分段不符")
            numeric(cue["start_frame"], start, start, "分段起点", True)
            last = numeric(cue["end_frame"], start + 1, total, "分段终点", True)
            numeric(cue["seed"], 0, 2**32 - 1, "分段种子", True)
            start = last + acting.pause_after(meta, index) * speech.RATE // 1000
        if start != total:
            raise ValueError("配音时长不匹配")
    except (KeyError, TypeError, AttributeError, ValueError) as exc:
        raise ValueError(f"配音清单无效 · {exc}") from exc


def _time(frame):
    seconds, ms = divmod(round(frame * 1000 / speech.RATE), 1000)
    minutes, ss = divmod(seconds, 60)
    return f"00:{minutes:02}:{ss:02},{ms:03}"


def subtitles(item):
    return "".join(
        f"{i}\n{_time(cue['start_frame'])} --> {_time(cue['end_frame'])}\n{cue['text']}\n\n"
        for i, cue in enumerate(item["speech"]["segments"], 1)
    )


def bundle(db, uid):
    item = db.get(ident(uid))
    if item["type"] not in speech.LIMITS:
        raise ValueError("请选择配音或旁白素材")
    validate(item)
    if "edit" in item["speech"]:
        from . import voice_edit

        voice_edit.verify(db, item)
    source = db.source(uid)
    if digest(source) != item["sha256"]:
        raise ValueError("原始配音 WAV 已变化")
    package = BytesIO()
    with ZipFile(package, "w") as z, wave.open(str(source), "rb") as audio:
        if (audio.getnchannels(), audio.getsampwidth(), audio.getframerate(), audio.getnframes()) != (
            1,
            2,
            speech.RATE,
            round(item["duration"] * speech.RATE),
        ):
            raise ValueError("配音 WAV 与清单不一致")
        z.write(source, "full.wav")
        manifest = {
            k: v for k, v in item.items() if k not in ("peaks", "projects", "project_ids", "favorite")
        }
        z.writestr("manifest.json", json.dumps(manifest, ensure_ascii=False, indent=2) + "\n")
        for index, cue in enumerate(item["speech"]["segments"], 1):
            start, end = cue["start_frame"], cue["end_frame"]
            audio.setpos(start)
            line = BytesIO()
            with wave.open(line, "wb") as wav:
                wav.setparams(audio.getparams())
                wav.writeframes(audio.readframes(end - start))
            z.writestr(f"lines/{index:03}.wav", line.getvalue())
        z.writestr("subtitles.srt", subtitles(item))
    return package.getvalue()


def exported(db, project, uid):
    root = safe_path(folder(db, project, "voice-exports"), ident(uid))
    info = unseal(safe_path(root, "record.json"))
    path = safe_path(root, uid + ".zip")
    item = db.get(uid)
    if (
        item["project"] != project
        or info["item_id"] != uid
        or info["source"] != item["sha256"]
        or digest(path) != info["sha256"]
    ):
        raise ValueError("配音导出包与记录不符")
    return dict(info, path=str(path))


def export(db, uid):
    """One immutable package per original take, beside its project and on the same disk."""
    item = db.get(ident(uid))
    if item["type"] not in speech.LIMITS:
        raise ValueError("请选择角色配音或旁白")
    project = item["project"]
    with db.render_lock:
        root = folder(db, project, "voice-exports", write=True)
        if not safe_path(root, uid).exists():
            with publish(root, uid) as dest:
                output = dest / (uid + ".zip")
                output.write_bytes(bundle(db, uid))
                seal(
                    dest / "record.json",
                    as_record(
                        dict(
                            item_id=uid,
                            source=item["sha256"],
                            sha256=digest(output),
                            segments=len(item["speech"]["segments"]),
                        )
                    ),
                )
        return exported(db, project, uid)


def verify(db):
    errors = []
    count = 0
    for project in db.registry.by_id.values():
        try:
            for path in subdirs(folder(db, project, "voice-exports")):
                exported(db, project, path.name)
                count += 1
        except (ValueError, KeyError, OSError, TypeError) as exc:
            errors.append(f"配音导出包异常 {project} · {exc}")
    return errors, count
