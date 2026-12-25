"""Public identifiers and digests only. No requests on import or catalogue reads."""

from __future__ import annotations

import hashlib
import re
from dataclasses import asdict, dataclass
from pathlib import Path

from .records import read_json

LOCK = read_json(Path(__file__).with_suffix(".json"))
HUB = "https://huggingface.co"
AUDIO_CORE = (
    "config.json",
    "model.safetensors",
    "t5gemma-b-b-ul2/model.safetensors",
    "t5gemma-b-b-ul2/tokenizer.model",
)
AUX = "translation"
TTS = "qwen3-tts-customvoice"
DESIGN = "qwen3-tts-voicedesign"
CLONE = "qwen3-tts-base"
VOICE_TYPES = {TTS: "custom_voice", DESIGN: "voice_design", CLONE: "base"}


def _known(slug):
    if not isinstance(slug, str) or slug not in LOCK:
        raise ValueError("未知模型，请使用目录中的型号")
    return LOCK[slug]


def directory_name(slug):
    _known(slug)
    if slug in VOICE_TYPES:
        return LOCK[slug]["repo"].split("/")[-1].lower()
    return "translation" if slug == AUX else "stable-audio-3-" + slug


def _is_hex(value, length):
    return isinstance(value, str) and len(value) == length and re.fullmatch("[a-f0-9]+", value)


@dataclass(frozen=True)
class File:
    path: str
    size: int
    sha256: str = ""
    blob: str = ""

    def __post_init__(self):
        if type(self.size) is not int or not 0 < self.size <= 12 * 1024**3:
            raise ValueError("模型文件大小无效")
        if self.sha256:
            if not _is_hex(self.sha256, 64):
                raise ValueError("文件 SHA-256 无效")
        elif self.size > 32 * 1024**2 or not _is_hex(self.blob, 40):
            raise ValueError("模型来源缺少可核对的摘要")

    def verify(self, path, check=None):
        if path.is_symlink() or not path.is_file() or path.stat().st_size != self.size:
            raise ValueError("文件缺失或大小不符 · " + self.path)
        sha = hashlib.sha256()
        # Ordinary Hub files may have only their Git object ID in the Hub response.
        blob = (
            None
            if self.sha256
            else hashlib.sha1(b"blob " + str(self.size).encode() + b"\0", usedforsecurity=False)
        )
        with path.open("rb") as fp:
            while chunk := fp.read(4 * 1024**2):
                if check:
                    check()
                sha.update(chunk)
                if blob is not None:
                    blob.update(chunk)
        if (blob.hexdigest() if blob is not None else sha.hexdigest()) != (self.sha256 or self.blob):
            raise ValueError("摘要不匹配 · " + self.path)
        return sha.hexdigest()


@dataclass(frozen=True)
class Package:
    slug: str
    revision: str
    files: tuple[File, ...]

    def __post_init__(self):
        allowed = set(_known(self.slug)["files"])
        names = {f.path for f in self.files}
        required = allowed if self.slug in (AUX, *VOICE_TYPES) else set(AUDIO_CORE)
        if not required <= names <= allowed or len(names) != len(self.files):
            raise ValueError("型号与文件清单不一致")
        if not _is_hex(self.revision, 40) or self.size > 16 * 1024**3:
            raise ValueError("模型修订或容量无效")

    @property
    def repo(self):
        return LOCK[self.slug]["repo"]

    @property
    def prefix(self):
        return "opus-mt-zh-en/" if self.slug == AUX else ""

    @property
    def size(self):
        return sum(f.size for f in self.files)

    @property
    def folder(self):
        return directory_name(self.slug)

    @property
    def source(self):
        return f"{HUB}/{self.repo}/tree/{self.revision}" + ("/opus-mt-zh-en" if self.prefix else "")

    def url(self, file):
        if file not in self.files:
            raise ValueError("模型文件不在清单中")
        return f"{HUB}/{self.repo}/resolve/{self.revision}/{self.prefix}{file.path}"

    def record(self):
        return {"slug": self.slug, "revision": self.revision, "files": [asdict(f) for f in self.files]}


def builtin(slug):
    info = _known(slug)
    specs = tuple(File(path, **data) for path, data in info["files"].items())
    return Package(slug, info["revision"], specs)


def unpack(record):
    try:
        return Package(record["slug"], record["revision"], tuple(File(**r) for r in record["files"]))
    except (KeyError, AttributeError, TypeError) as exc:
        raise ValueError("无效的模型清单") from exc


def from_hub(slug, remote):
    """Accept public, ungated revisions of exactly one supported repository and file set."""
    base = builtin(slug)
    if (
        not isinstance(remote, dict)
        or remote.get("id") != base.repo
        or remote.get("private") is not False
        or remote.get("gated") is not False
        or remote.get("disabled")
    ):
        raise ValueError("来源不匹配，或仓库需要单独申请访问")
    try:
        files = remote["siblings"]
        by_path = {f["rfilename"]: f for f in files}
        if len(by_path) != len(files):
            raise ValueError("来源清单包含重名文件")
        specs = []
        for spec in base.files:
            row = by_path[base.prefix + spec.path]
            if "lfs" in row:
                value = File(spec.path, row["size"], row["lfs"]["sha256"])
            else:
                value = File(spec.path, row["size"], blob=row["blobId"])
            if remote["sha"] == base.revision:
                if spec.size != value.size or (value.sha256 and value.sha256 != spec.sha256):
                    raise ValueError("来源与内置修订不一致")
                value = spec
            specs.append(value)
        return Package(slug, remote["sha"], tuple(specs))
    except (KeyError, AttributeError, TypeError) as exc:
        raise ValueError("来源元数据不完整，不能用于当前工作台") from exc
