"""Local model inventory, verification and deterministic installation plans."""

from __future__ import annotations

import shutil
from functools import lru_cache
from importlib.util import find_spec

from . import model_catalog as catalog
from . import model_download, models
from .model_store import ORIGINAL, Store, file_in, local_directory, release_for
from .production import fingerprint, unseal
from .records import now, safe_path


def free_bytes(path):
    while not path.exists() and path != path.parent:
        path = path.parent
    return shutil.disk_usage(path).free


def stamp(path):
    s = path.stat()
    return s.st_dev, s.st_ino, s.st_size, s.st_mtime_ns, s.st_ctime_ns


@lru_cache(maxsize=512)
def _matching(spec, path, identity):
    # Only used for previews. The worker always checks the actual staged files.
    spec.verify(path)
    if stamp(path) != identity:
        raise ValueError("校验期间文件发生变化，请重新预览")


def matching(spec, path):
    if path.is_symlink() or not path.is_file() or path.stat().st_size != spec.size:
        raise ValueError("文件缺失或大小不符 · " + spec.path)
    _matching(spec, path, stamp(path))


def details(pkg):
    if pkg.slug == catalog.AUX:
        installed = find_spec("ctranslate2") and find_spec("sentencepiece")
        return dict(
            name="OPUS-MT 中文转英文",
            tasks=["translation"],
            hardware="CPU · CTranslate2 INT8",
            purpose="将中文提示词译成英文，辅助音效和音乐生成",
            runtime_issue="" if installed else "未安装 CTranslate2 或 SentencePiece",
            terms="Helsinki-NLP OPUS-MT · 核对署名与转换说明",
            terms_url="https://huggingface.co/Helsinki-NLP/opus-mt-zh-en",
        )
    m = models.resolve(pkg.slug)
    if pkg.slug in catalog.VOICE_TYPES:
        return dict(
            name=m.name,
            tasks=list(m.tasks),
            hardware="Apple 芯片 Mac · MLX · 8bit",
            purpose={
                catalog.TTS: "中文角色配音与分段旁白 · 9 种预设音色 · 24 kHz 单声道",
                catalog.DESIGN: "根据文字设定设计原创样声 · 搭配 Base 固定角色声线",
                catalog.CLONE: "固定角色声线 · 中文对白与旁白 · 情绪排练与声线对比",
            }[pkg.slug],
            runtime_issue=models.runtime_issue(),
            terms="Qwen3-TTS · 原模型与使用说明",
            terms_url=f"{catalog.HUB}/Qwen/" + pkg.repo.split("/")[-1].removesuffix("-8bit"),
        )
    limits = []
    if models.SFX in m.tasks:
        limits.append("音效 0.3–60 秒")
    if models.MUSIC in m.tasks:
        limits.append(f"背景音乐 4–{m.max_seconds} 秒")
    return dict(
        name=m.name,
        tasks=list(m.tasks),
        hardware="Apple 芯片 Mac · MLX",
        purpose=" · ".join(limits),
        runtime_issue=models.runtime_issue(),
        terms="Stability AI · 同时核对 Gemma 条款",
        terms_url=f"{catalog.HUB}/{pkg.repo}/tree/{pkg.revision}",
    )


class Library:
    def __init__(self, root):
        self.store = Store(root)
        self.checked = {}
        self.results = {}

    def check(self, slug):
        pkg = model_download.latest(slug)
        row = dict(revision=pkg.revision, size=pkg.size, source=pkg.source, checked=now())
        self.checked[slug] = (pkg, row)
        return row

    def package(self, slug, revision=None):
        base = catalog.builtin(slug)
        if revision is None or revision == base.revision:
            return base
        update = self.checked.get(slug)
        if update and update[0].revision == revision:
            return update[0]
        # A prior explicit installation keeps its exact lock for offline repair,
        # even after a restart or after the upstream branch advances again.
        state = self.store.state()
        for slot, row in state["versions"].items():
            if row["slug"] != slug or row["revision"] != revision:
                continue
            try:
                folder = self.store.path(slug, slot, state)
                pkg = catalog.unpack(unseal(safe_path(folder.parent, "release.json")))
            except (OSError, ValueError):
                continue
            if pkg.slug == slug and pkg.revision == revision:
                return pkg
        raise ValueError("修订不在目录中，请连接已安装的磁盘或手动检查版本")

    def installed(self, slug, slot, state=None):
        if state is None:
            state = self.store.state()
        path = self.store.path(slug, slot, state)
        if slot == ORIGINAL:
            pkg = catalog.builtin(slug)
            if slug != catalog.AUX:
                manifest = models._manifest(models.resolve(slug), path)
                if manifest and manifest["sha"] != pkg.revision:
                    pkg = self.package(slug, manifest["sha"])
        else:
            manifest = None if slug == catalog.AUX else models._manifest(models.resolve(slug), path)
            pkg = release_for(path, slug, manifest)
            if pkg.slug != slug or pkg.revision != state["versions"][slot]["revision"]:
                raise ValueError("型号与安装记录不一致")
        return pkg, path

    def _files(self, pkg, path):
        return tuple(stamp(file_in(path, f.path)) for f in pkg.files)

    def verify(self, slug, slot):
        pkg, path = self.installed(slug, slot)
        try:
            before = self._files(pkg, path)
            for f in pkg.files:
                f.verify(file_in(path, f.path))
            if self._files(pkg, path) != before:
                raise ValueError("文件发生变化，请重新校验")
            if slug != catalog.AUX:
                info = models.inspect(slug, slot=slot)
                if "snapshot" not in info or (slot != ORIGINAL and info["revision"] != pkg.revision):
                    raise ValueError(info["reason"] or "模型修订不一致")
        except (ValueError, OSError) as exc:
            message = str(exc) if isinstance(exc, ValueError) else "缺少文件或目录不可读"
            self.results[(slug, slot)] = (None, message)
            raise ValueError(message) from exc
        self.results[(slug, slot)] = (before, "")
        return dict(
            model=slug,
            slot=slot,
            verified=True,
            files=len(pkg.files),
            revision=pkg.revision,
            size=pkg.size,
        )

    def activate(self, slug, slot):
        with self.store.writer():
            result = self.verify(slug, slot)
            self.store.activate(slug, slot)
            return dict(result, active=True)

    def _slots(self, slug, state):
        yield ORIGINAL
        for slot, row in reversed(list(state["versions"].items())):
            if row["slug"] == slug:
                yield slot

    def _versions(self, slug, state):
        selected = state["active"].get(slug, ORIGINAL)
        for slot in self._slots(slug, state):
            entry = state["versions"].get(slot, {})
            row = dict(
                slot=slot,
                active=slot == selected,
                created=entry.get("created", ""),
                revision=entry.get("revision"),
                size=entry.get("size", 0),
                path="",
                issue="",
                verified=False,
            )
            try:
                path = self.store.path(slug, slot, state)
                if slot == ORIGINAL and not path.exists():
                    continue
                row["path"] = str(path)
                pkg, _ = self.installed(slug, slot, state)
                row.update(size=pkg.size, revision=pkg.revision)
                for f in pkg.files:
                    file = file_in(path, f.path)
                    if not file.is_file() or file.stat().st_size != f.size:
                        raise ValueError("文件缺失或大小不符 · " + f.path)
                before, issue = self.results.get((slug, slot), (None, ""))
                row.update(
                    verified=before is not None and before == self._files(pkg, path), issue=issue
                )
            except (OSError, ValueError) as exc:
                row["issue"] = str(exc) if isinstance(exc, ValueError) else "版本目录不可读"
            yield row

    def listing(self):
        state = self.store.state()
        root = str(self.store.root)
        result = dict(
            root=root, target=state["target"] or root, free_bytes=0, storage_error="", models=[]
        )
        try:
            result["free_bytes"] = free_bytes(self.store.target(state))
        except (ValueError, OSError):
            result["storage_error"] = "存储位置不可用，请连接磁盘或重新选择文件夹"
        for slug in catalog.LOCK:
            pkg = catalog.builtin(slug)
            update = self.checked.get(slug)
            result["models"].append(
                dict(
                    slug=slug,
                    repo=pkg.repo,
                    size=pkg.size,
                    folder=pkg.folder,
                    revision=pkg.revision,
                    source=pkg.source,
                    versions=list(self._versions(slug, state)),
                    latest=update[1] if update else None,
                    **details(pkg),
                )
            )
        return result

    def _candidates(self, pkg, state):
        for slug in dict.fromkeys([pkg.slug, *catalog.LOCK]):
            if slug != pkg.slug and (
                catalog.AUX in (slug, pkg.slug)
                or (slug in catalog.VOICE_TYPES) != (pkg.slug in catalog.VOICE_TYPES)
            ):
                continue
            for slot in self._slots(slug, state):
                try:
                    path = self.store.path(slug, slot, state)
                    if path.is_dir():
                        yield path
                except (ValueError, OSError):
                    continue

    def _offline(self, pkg, value):
        source = local_directory(value)
        primary = "model.bin" if pkg.slug == catalog.AUX else "model.safetensors"
        if not file_in(source, primary).is_file():
            for name in [pkg.folder] + ([pkg.prefix.strip("/")] if pkg.prefix else []):
                child = safe_path(source, name)
                if file_in(child, primary).is_file():
                    source = child
                    break
        for name in (primary, "config.json"):
            if not file_in(source, name).is_file():
                raise ValueError("离线目录缺少 " + name)
        return source

    def plan(self, request):
        pkg = self.package(request.get("model"), request.get("revision"))
        mode = request.get("mode", "download")
        enable = request.get("activate", False)
        if mode not in ("download", "offline") or type(enable) is not bool:
            raise ValueError("安装选项无效")
        if mode == "download" and request.get("source"):
            raise ValueError("从本机文件夹安装请使用离线模式")
        source = self._offline(pkg, request.get("source")) if mode == "offline" else None
        state = self.store.state()
        target = self.store.target(state)
        candidates = list(self._candidates(pkg, state))
        counts = dict(download_bytes=0, source_bytes=0, reuse_bytes=0)
        inputs = []
        for spec in pkg.files:
            kind, folder = "download", None
            if source and (path := file_in(source, spec.path)).exists():
                matching(spec, path)
                kind, folder = "source", source
            else:
                for candidate in candidates:
                    try:
                        matching(spec, file_in(candidate, spec.path))
                    except (ValueError, OSError):
                        continue
                    kind, folder = "reuse", candidate
                    break
            if source and not folder:
                raise ValueError("离线目录缺少 " + spec.path + "，本机也没有可复用的文件")
            inputs.append(
                dict(path=spec.path, size=spec.size, kind=kind, folder=str(folder) if folder else "")
            )
            counts[kind + "_bytes"] += spec.size
        plan = dict(
            mode=mode,
            model=pkg.slug,
            revision=pkg.revision,
            source=str(source or ""),
            origin=pkg.source,
            activate=enable,
            target=str(target),
            size=pkg.size,
            inputs=inputs,
            **counts,
        )
        token = fingerprint([plan, pkg.record()])
        free = free_bytes(target)
        return dict(plan, token=token, free_bytes=free, fits=free >= pkg.size)
