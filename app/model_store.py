"""Model library on disk. Original v0.3 folders are read-only fallback slots."""

from __future__ import annotations

import fcntl
from contextlib import contextmanager
from pathlib import Path

from .config import HOME, outside_code
from .model_catalog import directory_name, unpack
from .production import seal, unseal
from .records import directory, ident, now, safe_path, write_json

ORIGINAL = "original"
CONTROL = ".soundbench"
DEFAULT = ""


def local_directory(value):
    if not isinstance(value, str) or not value or "\0" in value:
        raise ValueError("请选择本机文件夹")
    p = Path(value)
    if not p.is_absolute() or ".." in p.parts or p == Path("/") or not p.is_dir():
        raise ValueError("需要已存在的本机绝对目录")
    if any(d.is_symlink() for d in [p, *p.parents]):
        raise ValueError("模型文件夹不能使用符号链接")
    return outside_code(p)


def file_in(folder, rel, create=False):
    """The file names always come from the built-in catalogue, never a request."""
    parts = rel.split("/")
    for name in parts[:-1]:
        folder = (directory if create else safe_path)(folder, name)
    return safe_path(folder, parts[-1])


def check_contents(path, pkg):
    # Some inference libraries discover weight shards by listing the directory.
    allowed = {f.path for f in pkg.files}
    parents = {str(Path(name).parent) for name in allowed}
    for p in path.rglob("*"):
        relative = p.relative_to(path).as_posix()
        expected = relative in parents if p.is_dir() else relative in allowed or p.name == ".DS_Store"
        if p.is_symlink() or not expected:
            raise ValueError("托管目录包含清单之外的文件，请重新安装")


def release_for(path, slug, manifest=None):
    record = unseal(safe_path(path.parent, "release.json"))
    pkg = unpack(record)
    if pkg.slug != slug:
        raise ValueError("模型版本与目录不一致")
    if manifest is not None:
        rows = {f["rfilename"]: f for f in manifest.get("siblings", [])}
        if pkg.revision != manifest.get("sha") or len(rows) != len(pkg.files):
            raise ValueError("安装清单与修订不一致")
        for spec in pkg.files:
            row = rows.get(spec.path, {})
            sha = spec.sha256 or record.get("hashes", {}).get(spec.path)
            if not sha or row.get("size") != spec.size or row.get("lfs", {}).get("sha256") != sha:
                raise ValueError("安装清单摘要不符 · " + spec.path)
    check_contents(path, pkg)
    return pkg


class Store:
    def __init__(self, root):
        self.root = Path(root)

    def control(self, *, create=False):
        path = outside_code(self.root)
        if create:
            path.mkdir(parents=True, exist_ok=True)
        return (directory if create else safe_path)(path, CONTROL)

    @contextmanager
    def writer(self):
        """Serialize transfers and pointer changes across workspaces using one library."""
        lock = safe_path(self.control(create=True), "library.lock")
        with lock.open("a") as fp:
            try:
                fcntl.flock(fp, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError as exc:
                raise ValueError("模型库正被其他任务占用，请稍后重试") from exc
            yield

    def state(self):
        path = safe_path(self.control(), "library.json")
        if not path.exists():
            return dict(target=DEFAULT, active={}, versions={})
        row = unseal(path)
        if not isinstance(row.get("active"), dict) or not isinstance(row.get("versions"), dict):
            raise ValueError("模型库索引异常")
        return row

    def _save(self, state):
        seal(safe_path(self.control(), "library.json"), state)

    def selected(self, slug):
        directory_name(slug)
        return self.state()["active"].get(slug, ORIGINAL)

    def target(self, state=None):
        value = (self.state() if state is None else state)["target"]
        return self.location(value)

    def location(self, value):
        if value == DEFAULT:
            return outside_code(self.root)
        p = local_directory(value)
        if p.is_relative_to(HOME.resolve()) or CONTROL in p.parts:
            raise ValueError("请选择工作区和模型内部目录以外的文件夹")
        return p

    def set_target(self, value):
        target = self.location(value)
        base = outside_code(self.root)
        if target != base and target.is_relative_to(base):
            raise ValueError("请勿将模型子目录作为新的存储位置")
        with self.writer():
            directory(target, CONTROL)
            state = self.state()
            state["target"] = DEFAULT if target == base else str(target)
            self._save(state)
        return str(target)

    def _version(self, slug, slot, state):
        entry = state["versions"].get(ident(slot))
        if not entry or entry["slug"] != slug:
            raise ValueError("型号与安装版本不符")
        loc = self.location(entry["location"])
        return safe_path(safe_path(safe_path(loc, CONTROL), "packages"), slot)

    def path(self, slug, slot=None, state=None):
        folder = directory_name(slug)
        state = self.state() if state is None else state
        if slot is None:
            slot = state["active"].get(slug, ORIGINAL)
        base = outside_code(self.root) if slot == ORIGINAL else self._version(slug, slot, state)
        return safe_path(base, folder)

    def stage(self, location, slot):
        ident(slot)
        base = directory(location, CONTROL)
        return directory(directory(base, "incoming"), slot)

    def resume_stage(self, loc, slot, pkg):
        # The process might have exited after rename, before the library update.
        ident(slot)
        control = directory(loc, CONTROL)
        final = safe_path(safe_path(control, "packages"), slot)
        if final.exists():
            work = safe_path(directory(control, "incoming"), slot)
            if (
                slot in self.state()["versions"]
                or work.exists()
                or unpack(unseal(safe_path(final, "release.json"))) != pkg
            ):
                raise ValueError("安装目录与当前任务不符")
            final.rename(work)
        return self.stage(loc, slot)

    def publish(self, pkg, slot, loc, check=None, *, activate=False, ready=None):
        """The caller owns writer(). A crash cannot expose a partial package to inference."""
        state = self.state()
        slot = ident(slot)
        if slot in state["versions"]:
            raise ValueError("同名安装记录已存在")
        work = self.stage(loc, slot)
        final = safe_path(directory(directory(loc, CONTROL), "packages"), slot)
        if final.exists():
            raise ValueError("目标安装目录已存在")
        source = safe_path(work, pkg.folder)
        check_contents(source, pkg)
        hashes = {f.path: f.verify(file_in(source, f.path), check) for f in pkg.files}

        write_json(
            safe_path(work, pkg.folder + ".manifest.json"),
            dict(
                id=pkg.repo,
                sha=pkg.revision,
                siblings=[
                    dict(rfilename=f.path, size=f.size, lfs=dict(sha256=hashes[f.path]))
                    for f in pkg.files
                ],
            ),
        )
        seal(safe_path(work, "release.json"), dict(pkg.record(), hashes=hashes))
        if check:
            check()
        if ready:
            ready()
        state["versions"][slot] = dict(
            slug=pkg.slug,
            revision=pkg.revision,
            location=DEFAULT if loc == outside_code(self.root) else str(loc),
            created=now(),
            size=pkg.size,
        )
        if activate:
            state["active"][pkg.slug] = slot
        work.rename(final)
        try:
            self._save(state)
        except Exception:
            final.rename(work)
            raise

    def activate(self, slug, slot):
        """Commit a verified version with a single pointer swap under writer()."""
        state = self.state()
        if not self.path(slug, slot, state).is_dir():
            raise ValueError("目标版本目录不在本机")
        state["active"][slug] = slot
        self._save(state)
