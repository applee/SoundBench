"""Project-owned casting, immutable versions and literal Chinese script preparation."""

from __future__ import annotations

import re
from collections import defaultdict

from . import acting, models, pronunciation, voice_refs
from .model_catalog import CLONE, DESIGN, TTS
from .production import folder, seal, unseal
from .records import SCHEMA, category, ident, key, now, numeric, safe_path, text

SPEAKERS = {
    "uncle_fu": "成熟低沉男声 · 中文",
    "serena": "温柔女声 · 中文",
    "vivian": "明亮女声 · 中文",
    "dylan": "清晰青年男声 · 北京话",
    "eric": "略带沙哑男声 · 四川话",
    "ryan": "有节奏感的男声 · 英语",
    "aiden": "明快男声 · 英语",
    "ono_anna": "轻巧女声 · 日语",
    "sohee": "柔和女声 · 韩语",
}
PACES = ("自然", "从容", "急促")
SCENES = ("剧情", "登场", "技能", "受伤", "胜利", "败退", "交互", "其他")
LIMITS = {"voice": 160, "narration": 1200}
MAX_SEGMENTS = 48
RATE = 24000
PROFILE_FIELDS = {"reference", "name", "speaker", "style", "emotion", "pace", "readings"}
LINE_FIELDS = {
    "task",
    "project",
    "profile",
    "prompt",
    "pause_ms",
    "emotion",
    "pace",
    "scene",
    "direction",
    "pronunciation",
    "performance",
    "beats",
    "audition",
    "protection",
    "contrast",
    "split",
}
GENERATION_FIELDS = {"title", "collection", "seed", "count", "model"}


def _plain(value, limit, required=True, *, multiline=False):
    if not isinstance(value, str) or "<|" in value or "|>" in value:
        raise ValueError("请输入普通文本，不支持模型控制符")
    if multiline:
        value = value.replace("\r\n", "\n").replace("\r", "\n")
    if not all(ch.isprintable() or (multiline and ch == "\n") or ch == "　" for ch in value):
        raise ValueError("请移除不可见的控制字符")
    return text(value, limit, required)


def _pace(value):
    if value not in PACES:
        raise ValueError("请选择自然、从容或急促")
    return value


def _settings(data):
    speaker = data.get("speaker")
    ref = data.get("reference")
    if ref is not None:
        if (
            speaker != "reference"
            or not isinstance(ref, dict)
            or set(ref) != {"id", "sha256", "record_sha256", "label"}
            or not ident(ref["id"])
            or not _plain(ref["label"], 60)
            or not all(
                isinstance(ref[k], str) and re.fullmatch("[0-9a-f]{64}", ref[k])
                for k in ("sha256", "record_sha256")
            )
        ):
            raise ValueError("样声绑定不完整")
        if (
            data.get("emotion", "随样声") != "随样声"
            or data.get("pace", "自然") != "自然"
            or data.get("style", "")
        ):
            raise ValueError("克隆模式沿用样声的语气和节奏")
    elif not isinstance(speaker, str) or speaker not in SPEAKERS:
        raise ValueError("请选择支持的预设音色")
    rules = data.get("readings", {})
    if not isinstance(rules, dict) or len(rules) > 40:
        raise ValueError("读音词典最多 40 条")
    readings = {}
    for spelling, spoken in rules.items():
        word = _plain(spelling, 20)
        alias = _plain(spoken, 32)
        if word in readings or not word.isalnum() or not alias.isalnum():
            raise ValueError("请使用不重复的词条，原词和读法限汉字、字母或数字")
        readings[word] = alias
    return dict(
        name=_plain(data.get("name"), 32),
        speaker=speaker,
        style=_plain(data.get("style", ""), 160, False),
        emotion=_plain(data.get("emotion", "随样声" if ref else "平静"), 24),
        **({"reference": ref} if ref else {}),
        pace=_pace(data.get("pace", "自然")),
        readings=readings,
    )


def check_profile(row):
    """Check the persisted settings without consulting a working model or reference file."""
    if any(row.get(k) != v for k, v in _settings(row).items()):
        raise ValueError("音色设置不一致")


def profiles(db, project):
    """Validate chains instead of inferring the newest entry from timestamps."""
    with db.lock:
        if project and project not in db.registry.records:
            return []
        pid = db.registry.pid(project)
        versions = defaultdict(list)
        for path in folder(db, project, "voices").glob("*.json"):
            try:
                row = unseal(path)
                check_profile(row)
                if (
                    row["schema"] != SCHEMA
                    or row["project_id"] != pid
                    or ident(row["id"]) != path.stem
                    or type(row["version"]) is not int
                    or not text(row["created"], 64)
                    or not isinstance(row["previous"], str)
                ):
                    raise ValueError("清单不一致")
                versions[row["name"].casefold()].append(row)
            except (KeyError, AttributeError, OSError, TypeError, ValueError) as exc:
                raise ValueError(f"音色版本无法读取 · {path.name}") from exc
        rows = []
        for chain in versions.values():
            previous = ""
            for index, v in enumerate(sorted(chain, key=lambda r: r["version"]), 1):
                if v["version"] != index or v["previous"] != previous:
                    raise ValueError("音色版本缺失或分叉 · " + v["name"])
                previous = v["id"]
                rows.append(v)
        return sorted(rows, key=lambda r: (r["name"].casefold(), -r["version"]))


def save(db, data):
    if set(data) - PROFILE_FIELDS - {"project", "previous"}:
        raise ValueError("音色参数无效")
    project = category(data.get("project", ""))
    settings = _settings(voice_refs.bind(db, project, data))
    with db.lock:
        latest = next(
            (v for v in profiles(db, project) if v["name"].casefold() == settings["name"].casefold()),
            {},
        )
        if data.get("previous", "") != latest.get("id", ""):
            raise ValueError("请选中该角色的最新版本，再另存新版本")
        if latest:
            settings["name"] = latest["name"]
        db.enroll(project)
        row = dict(
            settings,
            schema=SCHEMA,
            id=key(),
            created=now(),
            project_id=db.registry.pid(project),
            version=latest.get("version", 0) + 1,
            previous=latest.get("id", ""),
        )
        dest = safe_path(folder(db, project, "voices", write=True), row["id"] + ".json")
        if dest.exists():
            raise ValueError("音色编号冲突，请重试")
        seal(dest, row)
        db.touch()
        return row


def bank(db, project):
    project = category(project)
    errors = {}
    references = voice_refs.listing(db, project, errors=errors)
    actors = profiles(db, project)
    ids = {r["id"] for r in references}
    for actor in actors:
        ref = actor.get("reference")
        if ref and ref["id"] not in ids:
            errors.setdefault(ref["id"], "样声目录缺失")
    return dict(
        project=project,
        profiles=actors,
        speakers=SPEAKERS,
        paces=PACES,
        polyphones=pronunciation.POLYPHONES,
        scenes=SCENES,
        limits=LIMITS,
        max_segments=MAX_SEGMENTS,
        model=models.inspect(TTS),
        design=models.inspect(DESIGN),
        clone=models.inspect(CLONE),
        references=[r for r in references if r["origin"] != "rehearsal"],
        performances=[r for r in references if r["origin"] == "rehearsal"],
        rehearsals=voice_refs.REHEARSALS,
        protection=acting.PROTECTION,
        weights=acting.WEIGHTS,
        directions=acting.directions(db, project, {a["id"]: a for a in actors}),
        max_beats=acting.MAX_BEATS,
        reference_errors=errors,
    )


def _chunks(line, rules, offset, hints):
    atoms = list(pronunciation.atoms(line, offset, rules, hints))
    while atoms:
        width = 0
        stop = natural = 0
        for raw, spoken in atoms:
            width += max(len(raw), len(spoken))
            if width > 90:
                break
            stop += 1
            if raw in "。！？；，、,.!?; \n" and stop >= 12:
                natural = stop
        if stop < len(atoms):
            # Without a natural break, leave room for the last word and punctuation.
            stop = natural or max(1, stop - 8)
        chunk = atoms[:stop]
        atoms = atoms[stop:]
        original = "".join(r[0] for r in chunk)
        spoken = "".join(r[1] for r in chunk)
        if not any(c.isalnum() for c in spoken):
            raise ValueError("每段须有可朗读的文字，请检查标点或换行")
        yield dict(text=original, spoken=spoken)


def prepare(profile, data):
    """Expand a specific version to a self-contained script without MLX or translation."""
    task = data.get("task")
    if task not in models.SPEECH.tasks:
        raise ValueError("请选择角色配音或旁白")
    narration = task == "narration"
    scene = data.get("scene", "旁白" if narration else "剧情")
    if scene not in (("旁白",) if narration else SCENES):
        raise ValueError("台词用途与任务不匹配")
    emotion = _plain(data.get("emotion", profile["emotion"]), 24)
    pace = _pace(data.get("pace", profile["pace"]))
    direction = _plain(data.get("direction", ""), 160, False)
    pause = numeric(data.get("pause_ms", 400 if narration else 200), 0, 3000, "段间停顿（毫秒）", True)
    prompt = _plain(data.get("prompt"), LIMITS[task], multiline=True)
    split = data.get("split", "line")
    if split != "line" and not (narration and split == "paragraph"):
        raise ValueError("角色台词按行分段，旁白也可以按空行分段")
    paragraphs = split == "paragraph"
    lines = re.split(r"\n[ 　]*\n(?:[ 　]*\n)*", prompt) if paragraphs else prompt.split("\n")
    cues = []
    spoken = []
    control, hints = pronunciation.compile_rules(prompt, data.get("pronunciation", ""))
    cursor = 0
    for index, line in enumerate(lines, 1):
        clean = line.strip()
        start = prompt.index(clean, cursor)
        cursor = start + len(clean)
        chunks = list(_chunks(clean, profile["readings"], start, hints)) if clean else []
        cues.extend(dict(part, line=index) for part in chunks)
        spoken.append("".join(c["spoken"] for c in chunks))
    if not 1 <= len(cues) <= MAX_SEGMENTS:
        raise ValueError(f"每次支持 1–{MAX_SEGMENTS} 段，请分批生成")
    caption = text(("\n\n" if paragraphs else "\n").join(spoken), 1600)
    tone = "以旁白的口吻叙述" if narration else "像角色在现场说话"
    parts = [profile["style"], f"{tone}，情绪{emotion}，语速{pace}", direction]
    instruction = "。".join(s.rstrip("。") for s in parts if s) + "。"
    if "performance" in data:
        acting.validate_guide(profile, data["performance"], emotion)
    mode = acting.protection(data)
    if "beats" in data:
        beats, cues = acting.direct(profile, data, prompt, hints, pause)
        caption = "".join(c["spoken"] for c in cues)
    if profile.get("reference"):
        if (emotion != "随样声" and "performance" not in data) or pace != "自然" or direction:
            raise ValueError("请使用匹配的表演样声，固定声线不接受语速或自由表演指令")
        instruction = ""
    meta = dict(
        profile=profile,
        split=split,
        scene=scene,
        emotion=emotion,
        pace=pace,
        direction=direction,
        pause_ms=pause,
        instruct=instruction,
        language="chinese",
        segments=cues,
    )
    if "performance" in data:
        meta["performance"] = data["performance"]
    if "contrast" in data:
        meta["contrast"] = data["contrast"]
    if mode != "natural":
        meta["protection"] = mode
    if "beats" in data:
        meta["beats"] = beats
    if control:
        meta["pronunciation"] = control
    return dict(task=task, prompt=prompt, caption=caption, speech=meta)


def preview(data, db=None):
    if set(data) - PROFILE_FIELDS - {"prompt", "project"}:
        raise ValueError("试音参数无效")
    short = _plain(data.get("prompt"), 60)
    if "reference" in data:
        project = category(data.get("project", ""))
        settings = _settings(dict(voice_refs.bind(db, project, data), name="试音"))
        settings["project_id"] = db.registry.pid(project)
    else:
        settings = _settings(dict(data, name="试音"))
    return prepare(settings, dict(task="voice", prompt=short))


def plan(db, data):
    if set(data) - LINE_FIELDS - GENERATION_FIELDS:
        raise ValueError("配音参数无效，请使用原文、音色和表演设置")
    project = category(data.get("project", ""))
    uid = ident(data.get("profile"))
    profile = next((r for r in profiles(db, project) if r["id"] == uid), None)
    if not profile:
        raise ValueError("所选音色版本不属于当前项目")
    if profile.get("reference"):
        voice_refs.resolve(db.root, profile)
    from . import audition

    spec = prepare(profile, voice_refs.acting(db, project, profile, data))
    audition.requested(data, spec["speech"])
    return spec


def check_job(job, project_id, profiles_by_id):
    """A retry must never synthesize edited cue text or silently switch speakers."""
    try:
        meta = job["speech"]
        frozen = meta["profile"]
        if frozen["project_id"] != project_id or profiles_by_id.get(frozen["id"]) != frozen:
            raise ValueError("缺少任务引用的音色版本")
        expected = models.VOICE_CLONE if frozen.get("reference") else models.SPEECH
        if job["model"] != expected.id:
            raise ValueError("任务模型不匹配")
        if "audition" in job:
            from . import audition

            audition.validate(job, profiles_by_id)
        prepared = prepare(frozen, dict(meta, prompt=job["prompt"], task=job["task"]))
        if prepared["caption"] != job["caption"] or prepared["speech"] != {"split": "line", **meta}:
            raise ValueError("原文、分段或表演设置已变化")
    except (ValueError, KeyError, AttributeError, TypeError) as exc:
        raise ValueError(f"配音任务记录不一致 · {exc}") from exc


def search_terms(item):
    s = item.get("speech")
    if not s:
        return ""
    p = s["profile"]
    return " ".join(
        [
            p["name"],
            p["speaker"],
            p.get("reference", {}).get("label", ""),
            item.get("voice_batch", {}).get("line_id", ""),
            item.get("voice_batch", {}).get("name", ""),
            f"v{p['version']}",
            s["scene"],
            "分句表演" if "beats" in s else "",
            "同种子对照" if acting.paired(s) else "",
            "局部重录"
            if s.get("edit", {}).get("method") == "retake"
            else "片段组合"
            if "edit" in s
            else "",
            "智能候选" if "screening" in s else "",
            s.get("pronunciation", ""),
            s["emotion"],
            s["pace"],
            s["instruct"],
            *(word for g in acting.guides(s) for word in (g["id"], g["emotion"])),
            *(
                acting.PROTECTION[b.get("protection", "natural")]
                for b in s.get("beats", [s])
                if "performance" in b
            ),
            *(b["stress"] for b in s.get("beats", []) if b.get("stress")),
        ]
    )
