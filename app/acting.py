"""Portable, deterministic direction for fixed voices. No inference in this module."""

import re

from . import pronunciation
from .production import as_record, fingerprint, folder, seal, unseal
from .records import category, ident, numeric, safe_path, text
from .voice_modes import PROTECTION
from .voice_modes import WEIGHTS as WEIGHTS

MAX_BEATS = 8


def validate_guide(profile, guide, emotion):
    if (
        not profile.get("reference")
        or not isinstance(guide, dict)
        or set(guide) != {"id", "label", "sha256", "record_sha256", "profile", "emotion"}
        or ident(guide["profile"]) != profile.get("id")
        or not ident(guide["id"])
        or guide["emotion"] != emotion
        or not text(emotion, 24)
        or emotion == "随样声"
        or not text(guide["label"], 60)
        or not all(
            isinstance(guide[k], str) and re.fullmatch("[0-9a-f]{64}", guide[k])
            for k in ("sha256", "record_sha256")
        )
    ):
        raise ValueError("表演样声记录不匹配")


def protection(data):
    mode = data.get("protection", "natural")
    if not isinstance(mode, str) or mode not in PROTECTION:
        raise ValueError("请选择支持的声线保护策略")
    if "performance" not in data and mode != "natural":
        raise ValueError("声线保护需要同一角色版本的表演样声")
    if "contrast" in data:
        other = data["contrast"]
        if (
            "performance" not in data
            or not isinstance(other, str)
            or other not in PROTECTION
            or other == mode
        ):
            raise ValueError("对照档需要表演样声，且与首选档不同")
    return mode


def paired(meta):
    return any("contrast" in b for b in meta.get("beats", [meta]))


def _spoken(raw, words, stress):
    if not stress:
        return "".join(words.values())
    if raw.count(stress) != 1 or not all(c.isalnum() for c in stress):
        raise ValueError("重音词须在本段中只出现一次，请勿带标点")
    start = raw.index(stress)
    end = start + len(stress)
    if start not in words or (end < len(raw) and end not in words):
        raise ValueError("重音不能切开已指定读法的词")
    # Only the spoken text changes. The tokenizer receives ordinary punctuation.
    if start and raw[start - 1].isalnum():
        words[start] = "，" + words[start]
    elif end < len(raw) and raw[end].isalnum():
        words[end] = "，" + words[end]
    else:
        raise ValueError("重音词已有独立停顿，可直接设置段间停顿")
    return "".join(words.values())


def direct(profile, data, prompt, hints, pause):
    beats = data["beats"]
    if (
        not profile.get("reference")
        or data["task"] != "voice"
        or "performance" in data
        or "\n" in prompt
        or not isinstance(beats, list)
        or not 1 <= len(beats) <= MAX_BEATS
    ):
        raise ValueError("分句表演限固定角色单行对白，每次 1–8 段，表演样声请逐段选择")
    pos = 0
    atoms = iter(pronunciation.atoms(prompt, 0, profile["readings"], hints))
    parts = []
    cues = []
    for i, b in enumerate(beats, 1):
        if not isinstance(b, dict) or set(b) - {
            "text",
            "stress",
            "performance",
            "protection",
            "contrast",
            "pause_ms",
        }:
            raise ValueError("分句设置无效")
        raw = text(b.get("text"), 90)
        if not prompt.startswith(raw, pos) or not any(c.isalnum() for c in raw):
            raise ValueError("分句须按顺序完整对应原文，每段都要有可朗读文字")
        words = {}
        start = pos
        while pos < start + len(raw):
            word, spoken = next(atoms)
            words[pos - start] = spoken
            pos += len(word)
        if pos != start + len(raw):
            raise ValueError("分句不能切开已指定读法的词")
        gap = numeric(
            b.get("pause_ms", pause if i < len(beats) else 0),
            0,
            3000 if i < len(beats) else 0,
            "段后停顿",
            True,
        )
        stress = text(b.get("stress", ""), 32, False)
        setting = dict(text=raw, pause_ms=gap, stress=stress, protection=protection(b))
        if "performance" in b:
            guide = b["performance"]
            validate_guide(profile, guide, guide.get("emotion") if isinstance(guide, dict) else "")
            setting["performance"] = guide
        if "contrast" in b:
            setting["contrast"] = b["contrast"]
        parts.append(setting)
        spoken = _spoken(raw, words, stress)
        if not any(c.isalnum() for c in spoken) or len(spoken) > 90:
            raise ValueError("每段实际朗读限 1–90 字，请拆短再试")
        cues.append(dict(line=i, text=raw, spoken=spoken))
    if pos != len(prompt):
        raise ValueError("分句未覆盖全文")
    return parts, cues


def guides(meta):
    return [b["performance"] for b in meta.get("beats", [meta]) if "performance" in b]


def pause_after(meta, index):
    if "beats" in meta:
        return meta["beats"][index]["pause_ms"]
    return meta["pause_ms"] if index + 1 < len(meta["segments"]) else 0


def _preset(row):
    return {k: row[k] for k in ("profile", "project_id", "name", "steps")}


def save(db, data):
    """Keep the cadence, never the words, when moving to another script."""
    from . import speech

    if set(data) - {"name", "profile", "project", "prompt", "beats", "pause_ms", "pronunciation"}:
        raise ValueError("表演预设参数无效")
    project = category(data.get("project", ""))
    with db.lock:
        request = {k: v for k, v in data.items() if k != "name"}
        beats = request.get("beats")
        pair = isinstance(beats, list) and any(isinstance(b, dict) and "contrast" in b for b in beats)
        meta = speech.plan(db, dict(request, task="voice", audition=pair))["speech"]
        if "beats" not in meta:
            raise ValueError("请先安排分句表演")
        steps = [
            {
                k: v
                for k, v in beat.items()
                if k in ("performance", "protection", "contrast", "pause_ms")
            }
            for beat in meta["beats"]
        ]
        preset = dict(
            name=text(data.get("name"), 32),
            profile=meta["profile"]["id"],
            project_id=db.registry.pid(project),
            steps=steps,
        )
        uid = fingerprint(preset)[:20]
        dest = safe_path(folder(db, project, "voice-directions", write=True), uid + ".json")
        if dest.exists():
            existing = unseal(dest)
            if _preset(existing) != preset:
                raise ValueError("预设内容不符")
            return existing
        record = as_record(dict(preset, id=uid))
        seal(dest, record)
        db.touch()
        return record


def directions(db, project, actors, *, check=False):
    from . import voice_refs

    if project and project not in db.registry.records:
        return []
    rows = []
    for path in folder(db, project, "voice-directions").glob("*.json"):
        try:
            row = unseal(safe_path(path.parent, path.name))
            actor = actors[row["profile"]]
            if (
                ident(row["id"]) != path.stem
                or fingerprint(_preset(row))[:20] != path.stem
                or actor["project_id"] != row["project_id"]
                or not actor.get("reference")
                or not 1 <= len(row["steps"]) <= MAX_BEATS
            ):
                raise ValueError("预设与角色不符")
            for i, b in enumerate(row["steps"], 1):
                numeric(b["pause_ms"], 0, 3000 if i < len(row["steps"]) else 0, "段后停顿", True)
                protection(b)
                if "performance" in b:
                    validate_guide(actor, b["performance"], b["performance"]["emotion"])
            if check:
                voice_refs.render_sources(db.root, dict(profile=actor, beats=row["steps"]))
            rows.append(row)
        except (OSError, KeyError, TypeError, ValueError, AttributeError) as exc:
            raise ValueError("分句表演预设无效 · " + path.name) from exc
    return sorted(rows, key=lambda r: r["created"], reverse=True)
