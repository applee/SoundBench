"""Application files, optional models and each workspace have different lifetimes."""

from __future__ import annotations

import os
from contextlib import contextmanager
from hashlib import sha256
from pathlib import Path

from .records import BASE, SCHEMA, ident, read_json

RELEASE = "0.1.0"
DATA = Path(os.environ.get("SOUNDBENCH_DATA", "~/SoundBenchData")).expanduser().absolute()
HOME = Path(os.environ.get("SOUNDBENCH_HOME", DATA / "workspace")).expanduser().absolute()
MODELS = Path(os.environ.get("SOUNDBENCH_MODELS", DATA / "models")).expanduser().absolute()
PORT = int(os.environ.get("SOUNDBENCH_PORT", "8797"))
HOST = f"127.0.0.1:{PORT}"
URL = "http://" + HOST + "/"
MODEL = "mlx-community/stable-audio-3-medium"


def outside_code(path):
    path = Path(path).absolute()
    if path.is_symlink() or path.resolve().is_relative_to(BASE):
        raise ValueError("工作数据必须放在源码目录之外，且不要使用符号链接")
    if path.parts[:2] == ("/", "Volumes"):
        if len(path.parts) < 4 or not Path(*path.parts[:3]).is_mount():
            raise ValueError("请先挂载外置盘，已停止操作")
    return path.resolve()


def require_workspace(path=HOME):
    path = outside_code(path)
    if not (path / "workspace.json").is_file():
        raise ValueError("工作区未就绪，请确认数据盘已连接，再使用 init 或 migrate 初始化空目录")
    marker = read_json(path / "workspace.json")
    if marker.get("app") != "SoundBench" or marker.get("schema") != SCHEMA:
        raise ValueError("不兼容的工作区")
    ident(marker["id"])
    return path


def instance():
    """A restored backup has the original logical ID, but must not control that running server."""
    root = require_workspace()
    marker = read_json(root / "workspace.json")
    return sha256(f"{root}\n{BASE}\n{marker['id']}".encode()).hexdigest()[:24]


@contextmanager
def exclusive_workspace(root):
    import fcntl

    with (require_workspace(root) / "workspace.json").open("rb") as fp:
        try:
            fcntl.flock(fp, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError as exc:
            raise ValueError("工作区正在使用，请先停止本工作区的服务") from exc
        yield


def model_info():
    from importlib.util import find_spec
    from platform import machine, system

    path = MODELS / "stable-audio-3-medium"
    manifest = MODELS / "stable-audio-3-medium.manifest.json"
    info = dict(
        id=MODEL,
        name="Stable Audio 3 Medium",
        revision=None,
        available=False,
        translation=(MODELS / "translation" / "model.bin").is_file()
        and bool(find_spec("ctranslate2") and find_spec("sentencepiece")),
    )
    if system() != "Darwin" or machine() != "arm64":
        info["reason"] = "本地生成需要 Apple 芯片的 Mac"
    elif not (find_spec("mlx_audio") and find_spec("mlx")):
        info["reason"] = "未安装可选 MLX 依赖"
    elif not all(
        (path / filename).is_file()
        for filename in (
            "model.safetensors",
            "config.json",
            "t5gemma-b-b-ul2/model.safetensors",
            "t5gemma-b-b-ul2/tokenizer.json",
        )
    ):
        info["reason"] = "未配置本地音效模型"
    else:
        if manifest.is_file():
            try:
                source = read_json(manifest)
                if source.get("id") != MODEL:
                    raise ValueError("模型名与清单不符")
                info["revision"] = source.get("sha")
            except (AttributeError, OSError, ValueError):
                return {**info, "reason": "模型来源清单无效"}
        info.update(available=True, reason="")
    return info
