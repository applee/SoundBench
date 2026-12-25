"""Offline catalogue of supported, locally provisioned MLX models."""

from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass
from importlib.util import find_spec
from platform import machine, system

from .config import MODELS
from .model_catalog import AUDIO_CORE, AUX, CLONE, DESIGN, TTS, VOICE_TYPES, builtin, directory_name
from .model_store import ORIGINAL, Store, check_contents, file_in, release_for
from .production import fingerprint, folder, seal, unseal
from .records import category, digest, read_json, safe_path

FILES = AUDIO_CORE
SFX = "sfx"
MUSIC = "music"
TASKS = (SFX, MUSIC)


@dataclass(frozen=True)
class StableAudio:
    slug: str
    name: str
    tasks: tuple[str, ...]
    max_seconds: int

    @property
    def directory(self):
        return "stable-audio-3-" + self.slug

    @property
    def id(self):
        return "mlx-community/" + self.directory

    @property
    def path(self):
        return Store(MODELS).path(self.slug)

    def load(self, slot=None):
        # Import MLX only in the batch subprocess. A missing path must never turn
        # into a Hub lookup, even if the selected disk has been disconnected.
        from mlx_audio.music import load

        path = Store(MODELS).path(self.slug, slot)
        if not path.is_dir():
            raise ValueError("本地权重目录不可用")
        return load(path, strict=True)


@dataclass(frozen=True)
class SpeechModel:
    slug: str = TTS
    name: str = "Qwen3-TTS 1.7B CustomVoice · 8bit"
    tasks: tuple[str, ...] = ("voice", "narration")

    @property
    def directory(self):
        return directory_name(self.slug)

    @property
    def id(self):
        return builtin(self.slug).repo

    def load(self, slot=None):
        from mlx_audio.tts.utils import load_model

        path = Store(MODELS).path(self.slug, slot)
        if not path.is_dir():
            raise ValueError("请连接本地语音模型目录")
        return load_model(path, strict=True)


SPEECH = SpeechModel()
VOICE_DESIGN = SpeechModel(DESIGN, "Qwen3-TTS 1.7B VoiceDesign · 8bit", ("design",))
VOICE_CLONE = SpeechModel(CLONE, "Qwen3-TTS 1.7B Base · 8bit")
REGISTRY = (
    StableAudio("medium", "Stable Audio 3 Medium", TASKS, 380),
    StableAudio("small-sfx", "Stable Audio 3 Small SFX", (SFX,), 120),
    StableAudio("small-music", "Stable Audio 3 Small Music", (MUSIC,), 120),
)


def resolve(value):
    for model in (*REGISTRY, SPEECH, VOICE_DESIGN, VOICE_CLONE):
        if value in (model.slug, model.id, model.directory):
            return model
    raise ValueError("未知模型，请使用 models 列出的标识")


def runtime_issue():
    if system() != "Darwin" or machine() != "arm64":
        return "本地生成需要 Apple 芯片的 Mac"
    if not (find_spec("mlx_audio") and find_spec("mlx")):
        return "未安装可选 MLX 依赖"
    return ""


def translation_available():
    try:
        folder = Store(MODELS).path(AUX)
        return bool(find_spec("ctranslate2") and find_spec("sentencepiece")) and all(
            file_in(folder, f.path).is_file() for f in builtin(AUX).files
        )
    except (OSError, TypeError, KeyError, ValueError):
        return False


def _manifest(model, path):
    file = safe_path(path.parent, model.directory + ".manifest.json")
    if not file.exists():
        return {}
    data = read_json(file)
    if (
        not isinstance(data, dict)
        or data.get("id") != model.id
        or not re.fullmatch("[0-9a-f]{40}", str(data.get("sha", "")))
    ):
        raise ValueError("模型标识或修订与来源清单不符")
    return data


def validate_config(model, path):
    cfg = read_json(path)
    if model.slug in VOICE_TYPES:
        from .speech import SPEAKERS

        if not (
            isinstance(cfg, dict)
            and cfg.get("model_type") == "qwen3_tts"
            and cfg.get("tts_model_type") == VOICE_TYPES[model.slug]
            and cfg.get("tts_model_size") == "1b7"
            and cfg.get("tokenizer_type") == "qwen3_tts_tokenizer_12hz"
            and isinstance(cfg.get("quantization"), dict)
            and cfg["quantization"].get("bits") == 8
            and isinstance(cfg.get("talker_config"), dict)
            and (
                model.slug != TTS
                or (
                    isinstance(cfg["talker_config"].get("spk_id"), dict)
                    and set(SPEAKERS) <= cfg["talker_config"]["spk_id"].keys()
                )
            )
            and (
                model.slug != CLONE
                or (
                    isinstance(cfg.get("speaker_encoder_config"), dict)
                    and cfg["speaker_encoder_config"]
                )
            )
        ):
            raise ValueError("请选择完整的语音模型 · " + model.name)
        return
    if (
        not isinstance(cfg, dict)
        or cfg.get("model_type") != "stable_audio_3"
        or cfg.get("sample_rate") != 44100
        or cfg.get("audio_channels") != 2
        or type(cfg.get("sample_size")) is not int
        or cfg["sample_size"] // 44100 != model.max_seconds
    ):
        raise ValueError("模型配置与所选型号不符")


def inspect(value, *, verify=False, slot=None):
    """Quick readiness for the picker. Hash all inference inputs before loading."""
    model = resolve(value)
    info = dict(
        id=model.id,
        slug=model.slug,
        name=model.name,
        tasks=list(model.tasks),
        max_seconds=getattr(model, "max_seconds", None),
        limits={t: (60 if t == SFX else model.max_seconds) for t in model.tasks if t in TASKS},
        engine="mlx-audio",
        available=False,
        verified=False,
        reason="",
        revision=None,
        bytes=0,
    )
    try:
        store = Store(MODELS)
        current = store.selected(model.slug) if slot is None else slot
        info["slot"] = current
        path = store.path(model.slug, current)
        manifest = _manifest(model, path)
        info["revision"] = manifest.get("sha")
        expected = {r["rfilename"]: r for r in manifest.get("siblings", [])}
        checks = {}
        stamps = {}
        inputs = FILES
        if current != ORIGINAL:
            release_for(path, model.slug, manifest)
            inputs = tuple(expected)
        elif model.slug in VOICE_TYPES:
            # A manually placed TTS directory has no legacy unpinned variants.
            pkg = builtin(model.slug)
            if manifest and manifest["sha"] != pkg.revision:
                raise ValueError("请通过模型管理安装此语音修订")
            check_contents(path, pkg)
            info["revision"] = pkg.revision
            expected = {f.path: {"size": f.size, "lfs": {"sha256": f.sha256}} for f in pkg.files}
            inputs = tuple(expected)
        for rel in inputs:
            p = file_in(path, rel)
            if not p.is_file() or not p.stat().st_size:
                raise ValueError("缺少本地文件 " + rel)
            st = p.stat()
            ref = expected.get(rel, {})
            if ref.get("size", st.st_size) != st.st_size:
                raise ValueError("模型文件大小不符 " + rel)
            stamps[rel] = [st.st_size, st.st_mtime_ns, st.st_ctime_ns, st.st_ino]
            info["bytes"] += st.st_size
            if rel == "config.json":
                validate_config(model, p)
            if verify:
                actual = digest(p)
                want = ref.get("lfs", {}).get("sha256")
                if want and want != actual:
                    raise ValueError("模型权重摘要不匹配 " + rel)
                if not want and ref.get("blobId"):
                    if st.st_size > 32 * 1024**2:
                        raise ValueError("大文件清单缺少 SHA-256")
                    blob = hashlib.sha1(
                        b"blob " + str(st.st_size).encode() + b"\0" + p.read_bytes(),
                        usedforsecurity=False,
                    )
                    if ref["blobId"] != blob.hexdigest():
                        raise ValueError("模型文件摘要不匹配 " + rel)
                checks[rel] = actual
        info.update(snapshot=fingerprint([stamps, manifest]), reason=runtime_issue())
        if verify:
            info.update(
                hashes=checks,
                weights_sha256=checks["model.safetensors"],
                verified=bool(expected.get("model.safetensors", {}).get("lfs", {}).get("sha256")),
            )
        info["available"] = not info["reason"]
    except (ValueError, TypeError, AttributeError, KeyError, OSError) as exc:
        info["reason"] = str(exc) if isinstance(exc, ValueError) else "模型目录或清单不可用"
    return info


def preferences(db, project):
    if project and project not in db.registry.records:
        return {}
    path = folder(db, project, "settings")
    f = safe_path(path, "models.json")
    if not f.exists():
        return {}
    rec = unseal(f)
    if rec.get("project_id") != db.registry.pid(project) or not isinstance(rec.get("defaults"), dict):
        raise ValueError("项目模型设置异常")
    for task, value in rec["defaults"].items():
        if task not in resolve(value).tasks:
            raise ValueError("项目默认模型不支持该任务")
    return rec["defaults"]


def inventory(db, project, *, verify=False):
    project = category(project)
    rows = [inspect(m.id, verify=verify) for m in REGISTRY]
    with db.lock:
        chosen = preferences(db, project)
    defaults = dict(chosen)
    for task, order in ((SFX, ("medium", "small-sfx")), (MUSIC, ("small-music", "medium"))):
        ready = {r["slug"] for r in rows if r["available"]}
        slug = next((v for v in order if v in ready), order[0])
        defaults.setdefault(task, resolve(slug).id)
    return dict(
        project=project,
        models=rows,
        speech=inspect(TTS, verify=verify),
        design=inspect(DESIGN, verify=verify),
        clone=inspect(CLONE, verify=verify),
        defaults=defaults,
        preferences=chosen,
        translation=translation_available(),
    )


def set_default(db, data):
    project = category(data.get("project", ""))
    task = data.get("task")
    if task not in TASKS:
        raise ValueError("任务类型无效")
    model = None if data.get("model") == "auto" else resolve(data.get("model"))
    if model:
        if task not in model.tasks:
            raise ValueError("所选模型不支持此任务")
        row = inspect(model.id)
        if not row["available"]:
            raise ValueError(row["reason"])
    with db.lock:
        db.enroll(project)
        chosen = preferences(db, project)
        if model:
            chosen[task] = model.id
        else:
            chosen.pop(task, None)
        f = safe_path(folder(db, project, "settings", write=True), "models.json")
        seal(f, dict(project_id=db.registry.pid(project), defaults=chosen))
        db.touch()
    return inventory(db, project)


def for_task(db, project, task, value=None, *, slot=None):
    if task in SPEECH.tasks:
        if value is None:
            value = TTS
    elif task not in TASKS:
        raise ValueError("请选择音效、背景音乐、角色配音或旁白")
    if value is None:
        value = inventory(db, project)["defaults"][task]
    info = inspect(value, slot=slot)
    if task not in info["tasks"]:
        raise ValueError("所选模型不支持此任务")
    if not info["available"]:
        raise ValueError(info["reason"])
    return info


def pin(job, cache=None):
    """The worker receives only a previous in-memory match from the serial runner."""
    reuse = cache is not None and cache.get("snapshot") == job["model_snapshot"]
    info = inspect(job["model"], verify=not reuse, slot=job.get("model_slot"))
    if not info["available"]:
        raise ValueError(info["reason"])
    if (
        job["task"] not in info["tasks"]
        or info["revision"] != job["revision"]
        or info["snapshot"] != job["model_snapshot"]
    ):
        raise ValueError("排队后模型文件或修订发生变化，请重新核对模型")
    if reuse:
        info.update(hashes=cache["hashes"], weights_sha256=cache["hashes"]["model.safetensors"])
    return info
