"""Serial batches in separate Metal processes, safe cancellation from UI or CLI."""

import fcntl
import json
import queue
import secrets
import subprocess
import sys
import threading
import time
import traceback
from collections import OrderedDict, deque
from contextlib import contextmanager
from importlib.metadata import version

from . import audition, models, speech, voice_edit, voice_refs
from .records import BASE, category, key, label, now, numeric, safe_path, text


def translate_prompt(raw):
    from .prompts import translate

    return translate(text(raw))


def music_caption(base, settings):
    style = {
        "loop": "Loopable game underscore, steady pulse, no final cadence",
        "theme": "Game theme, memorable motif, development and a resolved ending",
        "ambient": "Evolving atmospheric game underscore, soft dynamics",
    }[settings["structure"]]
    parts = [base.strip().rstrip("."), style, "instrumental only, no vocals"]
    if settings["meter"] != "free":
        parts.append(settings["meter"] + " time")
    if "bpm" in settings:
        parts.append(f"{settings['bpm']:g} BPM")
    return text(". ".join(parts) + ".", 2000)


class JobQueue(queue.Queue):
    """Round-robin between clients. Each lane, including the local UI, stays FIFO."""

    def _init(self, maxsize):
        self.queue = OrderedDict()
        self.last = None
        self.last_model = None
        self.grouped = False

    def _qsize(self):
        return sum(map(len, self.queue.values()))

    def _put(self, item):
        client = item.get("agent", {}).get("client", "local")
        self.queue.setdefault(client, deque()).append(item)

    def _get(self):
        if len(self.queue) > 1 and next(iter(self.queue)) == self.last:
            self.queue.move_to_end(self.last)
        # At most one model match may pass the oldest lane. Never reorder a client's rows.
        first = next(iter(self.queue))
        selected = first
        if self.last_model and not self.grouped:
            selected = next(
                (name for name, lane in self.queue.items() if lane[0].get("model") == self.last_model),
                first,
            )
        self.grouped = selected != first
        self.last = selected
        lane = self.queue.pop(selected)
        task = lane.popleft()
        self.last_model = task.get("model")
        if lane:
            self.queue[self.last] = lane
        return task


class Runner:
    def __init__(self, studio, *, device_root=None):
        self.device_root = device_root
        self.db = studio
        self.q = JobQueue()
        self._file_checks = {}
        self.current = None
        self.process = None
        self.closing = False
        self.probing = False
        threading.Thread(target=self.loop, daemon=True, name="jobs").start()

    def submit(self, d):
        return self._enqueue(self.prepare(d))

    def prepare(self, d):
        project = category(d.get("project", ""))
        task_type = d.get("task", "sfx")
        is_speech = task_type in models.SPEECH.tasks
        if is_speech:
            spec = speech.plan(self.db, d)
            profile = spec["speech"]["profile"]
            expected = models.VOICE_CLONE if profile.get("reference") else models.SPEECH
            if d.get("model") is not None and models.resolve(d["model"]) != expected:
                raise ValueError("所选模型与角色音色类型不匹配")
            model = models.for_task(self.db, project, task_type, expected.slug)
            title = f"{profile['name']} · {label(spec['prompt'])}"
        else:
            model = models.for_task(self.db, project, task_type, d.get("model"))
            spec = self._audio(d, task_type, model)
            title = label(spec["prompt"])
        task = dict(
            spec,
            id=key(),
            created=now(),
            base_caption=spec.get("base_caption", spec["caption"]),
            title=text(d["title"], 70) if d.get("title") else title,
            count=numeric(
                d.get("count", 2 if d.get("audition") else 1), 1, 4 if is_speech else 8, "数量", True
            ),
            seed=numeric(d.get("seed", secrets.randbits(32)), 0, 4294967295, "种子", True),
            project=project,
            status="queued",
            done=0,
            ids=[],
            error="",
            task=task_type,
            model=model["id"],
            revision=model["revision"],
            model_snapshot=model["snapshot"],
            model_slot=model["slot"],
            collection=text(d.get("collection", ""), 80, False),
        )
        if is_speech and d.get("audition"):
            task["audition"] = audition.freeze(speech.profiles(self.db, project), profile)
        return task

    @staticmethod
    def _audio(d, task_type, model):
        if set(d) - {
            "task",
            "model",
            "prompt",
            "caption",
            "title",
            "project",
            "duration",
            "steps",
            "count",
            "seed",
            "collection",
            "bpm",
            "meter",
            "structure",
        }:
            raise ValueError("生成参数无效")
        prompt = text(d.get("prompt"))
        music = {}
        is_music = task_type == "music"
        duration = numeric(
            d.get("duration", 30 if is_music else 3),
            4 if is_music else 0.3,
            model["limits"][task_type],
            "秒数",
        )
        if is_music:
            structure = d.get("structure", "loop")
            meter = d.get("meter", "4/4")
            if structure not in ("loop", "theme", "ambient") or meter not in (
                "2/4",
                "3/4",
                "4/4",
                "6/8",
                "free",
            ):
                raise ValueError("音乐结构或拍号无效")
            music.update(meter=meter, structure=structure)
            if "bpm" in d:
                music["bpm"] = numeric(d["bpm"], 30, 240, "BPM")
        elif {"meter", "bpm", "structure"} & set(d):
            raise ValueError("只有背景音乐支持节奏和结构")
        base = text(d["caption"], 1600) if d.get("caption") else text(translate_prompt(prompt), 1600)
        caption = music_caption(base, music) if is_music else base
        return dict(
            prompt=prompt,
            base_caption=base,
            caption=caption,
            duration=duration,
            music=music,
            steps=numeric(d.get("steps", 8), 1, 32, "步数", True),
        )

    def retry(self, job_id):
        with self.db.lock:
            return self._enqueue(self.prepare_retry(job_id))

    def prepare_retry(self, job_id):
        old = self.lookup(job_id)
        if ("voice_batch" in old or "audition" in old) and any(
            j.get("retry_of") == job_id for j in self.db.jobs.values()
        ):
            raise ValueError("此台词已补录，请查看最近任务")
        if (
            old.get("archived")
            or old["status"] not in ("error", "cancelled")
            or old["done"] >= old["count"]
        ):
            raise ValueError("只可重试仍有缺项的中断或取消任务")
        mode = old.get("task", "sfx")
        if mode in models.SPEECH.tasks:
            project = old["project"]
            if old.get("speech", {}).get("profile", {}).get("reference"):
                voice_refs.for_render(self.db.root, old["speech"])
            speech.check_job(
                old,
                self.db.registry.pid(project),
                {p["id"]: p for p in speech.profiles(self.db, project)},
            )
        model = models.for_task(
            self.db, old["project"], mode, old["model"], slot=old.get("model_slot", models.ORIGINAL)
        )
        if (
            old.get("revision") != model["revision"]
            or old.get("model_snapshot", model["snapshot"]) != model["snapshot"]
        ):
            raise ValueError("原模型已变化，请核对参数后重新生成")
        task = {
            k: old[k]
            for k in (
                "project",
                "model",
                "revision",
                "prompt",
                "caption",
                "title",
                "steps",
                "duration",
                "collection",
                "speech",
                "music",
            )
            if k in old
        }
        task.update(
            id=key(),
            created=now(),
            status="queued",
            done=0,
            ids=[],
            error="",
            task=mode,
            base_caption=old.get("base_caption", old["caption"]),
            count=old["count"] - old["done"],
            seed=audition.take_seed(old, old["done"]),
            model_snapshot=model["snapshot"],
            model_slot=model["slot"],
            retry_of=job_id,
        )
        if "retake" in old:
            voice_edit.locked(self.db.root, old, old["speech"])
            task["retake"] = old["retake"]
        if "audition" in old:
            task["audition"] = dict(old["audition"], offset=old["audition"]["offset"] + old["done"])
        if "voice_batch" in old:
            meta = old["voice_batch"]
            task["voice_batch"] = dict(meta, offset=meta["offset"] + old["done"])
        return task

    def enqueue_script(self, tasks):
        """Check and persist all rows before making any of them runnable."""
        from .records import safe_path

        with self.db.lock:
            if self.closing or self.probing or self.q.qsize() + len(tasks) > 64:
                raise ValueError("队列容量不足或工作台忙，请稍后再试")
            paths = {t["id"]: safe_path(self.db.job_folder, t["id"] + ".json") for t in tasks}
            if len(paths) != len(tasks) or any(
                p.exists() or uid in self.db.jobs for uid, p in paths.items()
            ):
                raise ValueError("任务 ID 冲突，请重试")
            try:
                for t in tasks:
                    self.db.save_job(t)
            except (OSError, ValueError):
                for uid, path in paths.items():
                    self.db.jobs.pop(uid, None)
                    path.unlink(missing_ok=True)
                self.db.touch()
                raise
            for t in tasks:
                self.q.put(t)

    def _enqueue(self, task):
        with self.db.lock:
            if self.closing:
                raise ValueError("正在关闭工作台")
            if self.probing:
                raise ValueError("正在进行模型试音，请稍后生成")
            if self.q.qsize() >= 24:
                raise ValueError("队列已满，请稍后重试")
            self.db.enroll(task["project"])
            self.db.save_job(task)
            self.q.put(task)
            return dict(task, ids=[])

    def lookup(self, job_id, *, include_takes=False):
        with self.db.lock:
            if not isinstance(job_id, str) or job_id not in self.db.jobs:
                raise ValueError("任务不存在或已结束会话")
            j = self.db.jobs[job_id]
            view = dict(j, ids=j["ids"][:])
            if include_takes and "audition" in j and "voice_batch" not in j:
                view["audition_ids"] = audition.take_ids(self.db.jobs, j)
            return view

    def cancel(self, job_id):
        with self.db.lock:
            self.lookup(job_id)
            j = self.db.jobs[job_id]
            if j["status"] in ("running", "queued") and j["done"] < j["count"]:
                j.update(status="cancelled")
                if self.current == job_id and self.process and self.process.poll() is None:
                    self.process.terminate()
                self.db.save_job(j)
            return self.lookup(job_id)

    @contextmanager
    def device(self, job=None):
        """One Metal process per data directory, across independently running workspaces."""
        if self.device_root is None:
            yield True
            return
        from .config import outside_code

        root = outside_code(self.device_root)
        root.mkdir(parents=True, exist_ok=True)
        with safe_path(root, ".soundbench-inference.lock").open("a") as lock:
            while True:
                if job is not None and (job["status"] == "cancelled" or self.closing):
                    yield False
                    return
                try:
                    fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
                    break
                except BlockingIOError:
                    if job is None:
                        raise ValueError("其他工作区正在生成或试音，请稍后重试") from None
                    time.sleep(0.15)
            yield True

    def loop(self):
        while True:
            job = self.q.get()
            try:
                with self.device(job) as acquired:
                    if acquired:
                        try:
                            self.run(job)
                        finally:
                            proc = self.process
                            if proc:
                                if proc.poll() is None:
                                    proc.kill()
                                proc.wait()
                                proc.stdout.close()
            except Exception as e:
                traceback.print_exc()
                with self.db.lock:
                    if job["status"] != "cancelled":
                        job.update(status="error", error=str(e)[:350])
            finally:
                for i in range(4 if "audition" in job else job["count"]):
                    (self.db.runtime / (job["id"] + "-" + str(i) + ".wav")).unlink(missing_ok=True)
                with self.db.lock:
                    self.process = self.current = None
                    self.db.save_job(job)
                self.q.task_done()

    def run(self, j):
        with self.db.lock:
            if j["status"] == "cancelled":
                return
            j.update(status="running", started=now())
            self.db.save_job(j)
            self.current = j["id"]
            self.process = p = subprocess.Popen(
                [sys.executable, "-B", "-u", "-m", "app.engine"],
                cwd=BASE,
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                text=True,
            )
            p.stdin.write(json.dumps(dict(j, checked_files=self._file_checks.get(j["model"]))))
            p.stdin.close()
        for line in p.stdout:
            if line.startswith("JOB_ERROR "):
                raise RuntimeError(json.loads(line[10:]))
            if line.startswith("CUE ") and "speech" in j:
                with self.db.lock:
                    j["segment"] = int(line[4:])
                    self.db.touch()
                continue
            if not line.startswith("RESULT "):
                print(line, end="", flush=True)
                continue
            info = json.loads(line[7:])
            if info["model"] != j["model"] or info["revision"] != j["revision"]:
                raise RuntimeError("推理结果与任务模型不一致")
            self._file_checks[j["model"]] = dict(
                snapshot=j["model_snapshot"], hashes=info["model_files"]
            )
            i = info["index"]
            if i != j["done"] or not 0 <= i < j["count"]:
                raise RuntimeError("生成批次顺序异常")
            src = self.db.runtime / (j["id"] + "-" + str(i) + ".wav")
            with self.db.lock:
                if j["status"] == "cancelled":
                    return
                if "audition" in j:
                    screening = info["speech"]["screening"]
                    audition.check_take(j, info["speech"], i)
                    previous = j["count"]
                    audition.expand(j, screening)
                    if j["count"] != previous:
                        self.db.save_job(j)
                if "retake" in j:
                    voice_edit.check_result(self.db.root, j, info["speech"], i, src)
                item = self.db.add(
                    src,
                    dict(
                        title=j["title"] + (f" · {i + 1:02}" if j["count"] > 1 else ""),
                        prompt=j["prompt"],
                        caption=j["caption"],
                        project=j["project"],
                        kind="generated",
                        type="source" if j["task"] == "sfx" else j["task"],
                        task=j["task"],
                        **(
                            {"speech": info["speech"]}
                            if "speech" in j
                            else {"music": j.get("music", {})}
                        ),
                        base_caption=j["base_caption"],
                        engine="mlx-audio",
                        weights_sha256=info["weights_sha256"],
                        model_files=info["model_files"],
                        retry_of=j.get("retry_of", ""),
                        seed=audition.take_seed(j, i),
                        steps=j.get("steps"),
                        model=info["model"],
                        revision=info["revision"],
                        requested_duration=j.get("duration"),
                        mlx_audio=version("mlx-audio"),
                        elapsed_s=info["seconds"],
                        device=info["device"],
                        batch=j["id"],
                        **({"voice_batch": j["voice_batch"]} if "voice_batch" in j else {}),
                        variant=i + 1,
                        **({"parents": [j["retake"]["base"]["id"]]} if "retake" in j else {}),
                    ),
                )
                j.pop("segment", None)
                j["ids"].append(item["id"])
                j["done"] += 1
                self.db.save_job(j)
                if j["collection"]:
                    self.db.annotate(item["id"], j["project"], {"collection": j["collection"]})
        code = p.wait()
        with self.db.lock:
            if j["status"] == "cancelled":
                return
            if code != 0 or j["done"] != j["count"]:
                raise RuntimeError("模型运行中断，请缩短时长或检查 runtime/logs/server.log")
            j.update(status="done", finished=now())
            self.db.save_job(j)
