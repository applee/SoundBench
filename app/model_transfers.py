"""One explicit installation at a time. Interrupted jobs never reconnect at startup."""

from __future__ import annotations

import shutil
import subprocess
import sys
import threading
import time
from contextlib import ExitStack
from pathlib import Path

from . import model_catalog, model_download, model_library, models
from .model_store import CONTROL, file_in, local_directory
from .production import seal, unseal
from .records import directory, ident, key, now, safe_path

RUNNING = ("running", "pausing", "cancelling", "publishing")
RESUMABLE = ("paused", "failed")


class Stopped(Exception):
    pass


def _output(path):
    if path.is_symlink() or (path.exists() and (not path.is_file() or path.stat().st_nlink != 1)):
        raise ValueError("暂存区不允许链接或其他类型的文件")
    return path


def _copy(spec, folder, partial, check, progress):
    path = file_in(local_directory(folder), spec.path)
    if not path.is_file() or path.stat().st_size != spec.size:
        raise ValueError("本地文件已变化，请检查来源或重新预览")
    # On APFS a copy-on-write clone saves space without linking the old weights.
    # The fallback is streamed so a different or slow volume remains pausable.
    if (
        sys.platform == "darwin"
        and spec.size > 8 * 1024**2
        and not partial.exists()
        and path.stat().st_dev == partial.parent.stat().st_dev
    ):
        check()
        try:
            result = subprocess.run(
                ["/bin/cp", "-c", "-n", str(path), str(partial)],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                timeout=3,
            )
            if result.returncode == 0 and _output(partial).is_file():
                progress(partial.stat().st_size)
                return
        except (OSError, subprocess.TimeoutExpired):
            pass
        _output(partial).unlink(missing_ok=True)
    with path.open("rb") as src, partial.open("wb") as dest:
        while chunk := src.read(2 * 1024**2):
            check()
            dest.write(chunk)
            progress(dest.tell())


def _public(job):
    info = {k: v for k, v in job.items() if k not in ("package", "plan")}
    for name in (
        "mode",
        "model",
        "revision",
        "target",
        "source",
        "activate",
        "size",
        "download_bytes",
        "reuse_bytes",
        "source_bytes",
    ):
        info[name] = job["plan"][name]
    return info


class Transfers:
    def __init__(self, library, changed):
        self.library = library
        self.store = library.store
        self.changed = changed
        self.lock = threading.RLock()
        self.thread = None
        self.active = None
        self.closing = False
        self.intent = ""
        self._recover()

    def _path(self, uid):
        return safe_path(safe_path(self.store.control(), "transfers"), ident(uid) + ".json")

    def _load(self, uid):
        path = self._path(uid)
        if not path.is_file():
            raise ValueError("找不到安装任务")
        job = unseal(path)
        if job.get("id") != uid:
            raise ValueError("安装记录不一致")
        return job

    def _save(self, job):
        job["updated"] = now()
        seal(self._path(job["id"]), job)

    def _recover(self):
        try:
            pending = [j for j in self.jobs() if j["status"] in RUNNING]
            if not pending:
                return
            with self.store.writer():
                state = self.store.state()
                for row in pending:
                    job = self._load(row["id"])
                    if job["id"] in state["versions"]:
                        job.update(status="done", completed=job["plan"]["size"], error="")
                    elif job["status"] in RUNNING:
                        job.update(status="paused", error="上次安装已中断，确认后可继续")
                    self._save(job)
        except (OSError, ValueError):
            # A disconnected drive or another workspace must not block the studio.
            return

    def get(self, uid):
        with self.lock:
            if self.active and self.active["id"] == uid:
                return _public(self.active)
        return _public(self._load(uid))

    def jobs(self, warnings=None):
        folder = safe_path(self.store.control(), "transfers")
        result = []
        for path in folder.glob("*.json"):
            try:
                row = self.get(path.stem)
                result.append(row)
            except (OSError, ValueError, KeyError, TypeError):
                if warnings is not None:
                    warnings.append("已跳过无法读取的安装记录 " + path.name)
        return sorted(result, key=lambda j: j["created"], reverse=True)

    def start(self, request):
        plan = self.library.plan(request)
        if request.get("token") != plan["token"]:
            raise ValueError("安装预览缺失或已变化，请重新预览并确认")
        if not plan["fits"]:
            raise ValueError("可用空间不足，请更换安装目录")
        pkg = self.library.package(plan["model"], plan["revision"])
        row = dict(id=key(), created=now(), plan=plan, package=pkg.record(), completed=0)
        return self._launch(row)

    def resume(self, uid):
        return self._launch(None, ident(uid))

    def _location(self, plan):
        path = Path(plan["target"])
        loc = self.store.location("" if path == self.store.root else str(path))
        if loc != path:
            raise ValueError("安装目录已更改，请重新确认")
        return loc

    def _launch(self, job, uid=None):
        with self.lock, ExitStack() as stack:
            if self.closing or self.active:
                raise ValueError("请等待当前安装结束或暂停后再试")
            stack.enter_context(self.store.writer())
            if uid:
                job = self._load(uid)
                if job["status"] not in RESUMABLE:
                    raise ValueError("只能继续已暂停或失败的安装")
            elif self.store.target() != self._location(job["plan"]):
                raise ValueError("存储位置发生变化，请重新预览")
            self._location(job["plan"])
            directory(self.store.control(), "transfers")
            job.update(status="running", phase="prepare", file="", error="")
            self._save(job)
            self.active = job
            self.intent = ""
            # Keep the same cross-process lock from admission through publication.
            owner = stack.pop_all()
            self.thread = threading.Thread(target=self._work, args=(job, owner), name="model-install")
            try:
                self.thread.start()
            except Exception:
                owner.close()
                self.active = None
                job.update(status="paused")
                self._save(job)
                raise
            return _public(job)

    def _stop(self, uid, cancel=False):
        with self.lock:
            if self.active and self.active["id"] == uid:
                if self.active["status"] != "running":
                    raise ValueError("正在完成当前操作")
                self.intent = "cancel" if cancel else "pause"
                self.active.update(status="cancelling" if cancel else "pausing")
                return _public(self.active)
            if cancel:
                with self.store.writer():
                    job = self._load(uid)
                    if job["status"] in RESUMABLE:
                        self._discard(job)
                        self._save(job)
                        return _public(job)
            raise ValueError("安装任务状态已经变化，请刷新")

    def pause(self, uid):
        return self._stop(uid)

    def cancel(self, uid):
        return self._stop(uid, True)

    def _discard(self, job):
        loc = self._location(job["plan"])
        path = safe_path(safe_path(safe_path(loc, CONTROL), "incoming"), ident(job["id"]))
        if path.is_dir():
            shutil.rmtree(path)
        job.update(status="cancelled", error="", completed=0)

    def close(self):
        with self.lock:
            self.closing = True
            if self.active and not self.intent:
                self.intent = "pause"
        if self.thread:
            self.thread.join()

    def _check(self):
        if self.intent:
            raise Stopped()

    def _work(self, job, owner):
        try:
            self._install(job)
            job.update(status="done", phase="complete", file="", completed=job["plan"]["size"])
        except Stopped:
            job.update(status="paused")
        except Exception as exc:
            msg = str(exc) if isinstance(exc, ValueError) else "安装未完成，请检查磁盘、权限和文件来源"
            job.update(status="failed", error=msg)
        finally:
            with self.lock, owner:
                try:
                    if self.intent == "cancel" and job["status"] != "done":
                        try:
                            self._discard(job)
                        except (OSError, ValueError):
                            job.update(status="failed", error="临时文件未清理，请重新连接磁盘后取消")
                    elif self.intent == "pause" and job["status"] == "failed":
                        job.update(status="paused")
                    self._save(job)
                except (OSError, ValueError):
                    # Last durable checkpoint is recovered as paused on next launch.
                    pass
                finally:
                    self.active = None

    def _install(self, job):
        pkg = model_catalog.unpack(job["package"])
        plan = job["plan"]
        loc = self._location(plan)
        uid = job["id"]
        if not loc.is_dir():
            raise ValueError("请先连接安装磁盘")
        work = self.store.resume_stage(loc, uid, pkg)
        dest = directory(work, pkg.folder)
        base = 0
        downloaded = 0
        last = time.monotonic()

        def progress(n):
            nonlocal last
            job["completed"] = base + n
            job["downloaded"] = downloaded + (n if job["phase"] == "download" else 0)
            if time.monotonic() - last > 1:
                self._save(job)
                last = time.monotonic()

        for spec, item in zip(pkg.files, plan["inputs"], strict=True):
            self._check()
            if item["path"] != spec.path:
                raise ValueError("传输清单与模型不一致")
            job.update(file=spec.path, phase="verify")
            out = _output(file_in(dest, spec.path, create=True))
            part = _output(safe_path(out.parent, out.name + ".part"))
            if out.exists():
                try:
                    spec.verify(out, self._check)
                except ValueError:
                    out.unlink()
            if not out.exists():
                offset = part.stat().st_size if part.exists() else 0
                if model_library.free_bytes(loc) + offset < spec.size:
                    raise ValueError("目标磁盘空间不足，可在腾出空间后重试")
                job.update(phase=item["kind"])
                if item["kind"] == "download" and plan["mode"] == "download":
                    model_download.receive(pkg, spec, part, self._check, progress)
                elif item["kind"] in ("source", "reuse"):
                    _copy(spec, item["folder"], part, self._check, progress)
                else:
                    raise ValueError("离线任务不能访问网络")
                job.update(phase="verify")
                try:
                    spec.verify(part, self._check)
                except ValueError:
                    part.unlink(missing_ok=True)
                    raise
                part.replace(out)
            if item["kind"] == "download":
                downloaded += spec.size
            base += spec.size
            progress(0)
        job.update(file="", phase="verify")
        self._save(job)
        if pkg.slug != model_catalog.AUX:
            models.validate_config(models.resolve(pkg.slug), file_in(dest, "config.json"))

        def begin_publish():
            with self.lock:
                self._check()
                job.update(status="publishing")

        self.store.publish(pkg, uid, loc, self._check, activate=plan["activate"], ready=begin_publish)
        self.changed()
