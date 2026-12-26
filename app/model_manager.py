"""Local interface shared by the workbench and CLI. No background Hub polling."""

import json
import os
import subprocess
import sys
import tempfile
from contextlib import contextmanager
from pathlib import Path

from . import dsp, models, prompts, voice_refs
from .model_catalog import AUX, CLONE, DESIGN, TTS, VOICE_TYPES, builtin
from .model_library import Library
from .model_store import local_directory
from .model_transfers import Transfers
from .records import BASE, directory, ident, key, safe_path


def choose_folder():
    if sys.platform != "darwin":
        raise ValueError("请粘贴本机文件夹的完整路径")
    try:
        result = subprocess.run(
            [
                "/usr/bin/osascript",
                "-e",
                'POSIX path of (choose folder with prompt "SoundBench · 选择模型文件夹")',
            ],
            capture_output=True,
            text=True,
            timeout=120,
        )
        if not result.returncode:
            return dict(path=str(local_directory(result.stdout.rstrip("\n"))))
        if "-128" in result.stderr:
            return dict(path="")
    except (OSError, subprocess.TimeoutExpired):
        pass
    raise ValueError("未能打开文件选择器，请粘贴本机文件夹路径")


class Manager:
    def __init__(self, db, runner):
        self.db = db
        self.runner = runner
        self.library = Library(models.MODELS)
        self.transfers = Transfers(self.library, self.changed)

    def changed(self):
        with self.db.lock:
            self.db.touch()

    def listing(self):
        warnings = []
        return dict(
            self.library.listing(),
            jobs=self.transfers.jobs(warnings),
            warnings=warnings,
            picker=sys.platform == "darwin",
            testing=self.runner.probing,
        )

    def action(self, data):
        action = data.get("action")
        lib = self.library
        if data.get("root", str(lib.store.root)) != str(lib.store.root):
            raise ValueError("命令行指定的模型库与本机服务不一致")
        if self.runner.closing:
            raise ValueError("工作台正在退出")
        if action == "pick":
            return choose_folder()
        if action == "storage":
            return dict(target=lib.store.set_target(data.get("path")))
        if action == "plan":
            return lib.plan(data)
        if action == "start":
            return self.transfers.start(data)
        if action in ("pause", "cancel", "resume"):
            return getattr(self.transfers, action)(ident(data.get("id")))
        slug = builtin(data.get("model")).slug
        if action == "check":
            return lib.check(slug)
        slot = data.get("slot") or lib.store.selected(slug)
        if action == "verify":
            return lib.verify(slug, slot)
        if action == "use":
            result = lib.activate(slug, slot)
            self.changed()
            return result
        if action == "test":
            return self.probe(slug, slot)
        if action == "reveal" and sys.platform == "darwin":
            path = lib.store.path(slug, slot)
            if not path.is_dir():
                raise ValueError("请先连接模型所在磁盘")
            subprocess.Popen(["/usr/bin/open", str(path)])
            return dict(ok=True)
        raise ValueError("不支持的模型操作")

    def sample(self, uid):
        cache = safe_path(safe_path(self.db.runtime, "cache"), "model-tests")
        path = safe_path(cache, ident(uid) + ".wav")
        if not path.is_file():
            raise ValueError("试听缓存不存在，请重新测试")
        return path

    def voice_preview(self, data):
        from .speech import preview

        spec = preview(data, self.db)
        slug = CLONE if "reference" in spec["speech"]["profile"] else TTS
        return self.probe(slug, self.library.store.selected(slug), sample=spec)

    def rehearse(self, data):
        return voice_refs.rehearse(self, data)

    def design_voice(self, data):
        spec = voice_refs.design_spec(data)
        r = self.probe(DESIGN, self.library.store.selected(DESIGN), sample=spec)
        uid = ident(r["sample"].rsplit("/", 1)[-1])
        return voice_refs.designed(self.db, data, spec, self.sample(uid), r["revision"])

    def assess(self, data):
        from .voice_assessment import assess

        return assess(self, data)

    @contextmanager
    def exclusive_probe(self):
        with self.db.lock:
            if (
                self.runner.closing
                or self.runner.probing
                or self.runner.current
                or any(j["status"] in ("queued", "running") for j in self.db.jobs.values())
            ):
                raise ValueError("请等待生成或试音任务完成")
            self.runner.probing = True
        try:
            with self.runner.device():
                yield
        finally:
            with self.db.lock:
                self.runner.probing = False

    def probe(self, slug, slot, *, sample=None):
        with self.exclusive_probe():
            info = self.library.verify(slug, slot)
            if slug == AUX:
                path = self.library.store.path(slug, slot)
                phrase = "清晨，微风吹动湖边的树叶。"
                return dict(info, prompt=phrase, caption=prompts._infer([phrase], path)[0])
            return dict(info, **self._audio(slug, slot, sample))

    def _audio(self, slug, slot, sample=None):
        info = models.inspect(slug, slot=slot)
        if not info["available"]:
            raise ValueError(info["reason"])
        music = slug == "small-music"
        task = dict(
            id=key(),
            model=info["id"],
            model_slot=slot,
            model_snapshot=info["snapshot"],
            revision=info["revision"],
            task="music" if music else "sfx",
            seed=2618,
            steps=8,
            count=1,
            duration=8 if music else 2,
            caption="Soft acoustic piano playing a calm short instrumental melody, warm strings, no vocals"
            if music
            else "A single bright bronze bell chimes, clear attack, soft natural ringing decay, isolated sound effect",
        )
        if slug == DESIGN:
            task.update(
                sample
                or voice_refs.design_spec(
                    dict(
                        label="模型试音",
                        style="中年男子，声音温和平稳，咬字清楚。",
                        prompt="清晨的薄雾散开了，远处传来一声钟响。",
                        seed=2618,
                    )
                )
            )
        elif slug in (TTS, CLONE):
            from .speech import prepare

            task["base_probe"] = slug == CLONE and sample is None

            profile = dict(
                speaker="uncle_fu", pace="自然", style="咬字清晰", readings={}, emotion="平静"
            )
            task.update(
                sample
                or prepare(profile, dict(task="narration", prompt="夜幕降临，远处亮起了第一盏灯。"))
            )
        cache = directory(directory(self.db.runtime, "cache"), "model-tests")
        with tempfile.TemporaryDirectory(dir=cache) as tmp:
            runtime = directory(Path(tmp), "runtime")
            if slug == CLONE and sample:
                voice_refs.stage_preview(self.db.root, Path(tmp), sample["speech"]["profile"])
            try:
                result = subprocess.run(
                    [sys.executable, "-B", "-m", "app.engine"],
                    input=json.dumps(task),
                    cwd=BASE,
                    text=True,
                    capture_output=True,
                    timeout=300,
                    env=dict(os.environ, SOUNDBENCH_HOME=tmp),
                )
            except subprocess.TimeoutExpired as exc:
                raise ValueError("试音超时，请检查运行环境和可用内存") from exc
            meta = next(
                (json.loads(s[7:]) for s in result.stdout.splitlines() if s.startswith("RESULT ")), {}
            )
            wav = runtime / (task["id"] + "-0.wav")
            if (
                result.returncode
                or meta.get("model") != info["id"]
                or meta.get("revision") != info["revision"]
                or not wav.is_file()
            ):
                failure = next(
                    (
                        json.loads(line[10:])
                        for line in result.stdout.splitlines()
                        if line.startswith("JOB_ERROR ")
                    ),
                    None,
                )
                raise ValueError(failure or "试音未完成，请检查模型、MLX 依赖及可用内存")
            stats = dsp.analyze(wav)
            stats.pop("peaks")
            expected = (24000, 1) if slug in VOICE_TYPES else (44100, 2)
            if stats["peak_db"] <= -110 or (stats["sample_rate"], stats["channels"]) != expected:
                raise ValueError("测试输出为静音或音频格式异常")
            wav.rename(safe_path(cache, task["id"] + ".wav"))
            return dict(
                stats,
                caption=task["caption"],
                seconds=meta["seconds"],
                sample="/api/model-manager/sample/" + task["id"],
            )
