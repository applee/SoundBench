"""Application files, optional models and each workspace have different lifetimes."""

from __future__ import annotations

import os
from contextlib import contextmanager
from hashlib import sha256
from pathlib import Path

from .records import BASE, SCHEMA, ident, read_json

RELEASE = "0.10.0"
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
    return instance_for(require_workspace())


def instance_for(root):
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
    """Keep the original Medium capability in /summary for older clients."""
    from .models import inspect, translation_available

    info = inspect(MODEL)
    info["translation"] = translation_available()
    return info
