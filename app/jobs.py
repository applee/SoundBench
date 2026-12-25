"""Serial batches in separate Metal processes, safe cancellation from UI or CLI."""

import json
import queue
import secrets
import subprocess
import sys
import threading
import traceback
from importlib.metadata import version

from .config import model_info
from .records import BASE, category, key, label, now, numeric, text


def translate_prompt(raw):
    from .prompts import translate

    return translate(text(raw))


class Runner:
    def __init__(self, studio):
        self.db = studio
        self.q = queue.Queue()
        self.current = None
        self.process = None
        self.closing = False
        threading.Thread(target=self.loop, daemon=True, name="jobs").start()

    def submit(self, d):
        model = model_info()
        if not model["available"]:
            raise ValueError(model["reason"])
        prompt = text(d.get("prompt"))
        caption = text(d.get("caption"), 1600) if d.get("caption") else translate_prompt(prompt)
        title = text(d["title"], 70) if d.get("title") else label(prompt)
        task = dict(
            id=key(),
            created=now(),
            prompt=prompt,
            caption=caption,
            title=title,
            duration=numeric(d.get("duration", 3), 0.3, 60, "秒数"),
            count=numeric(d.get("count", 1), 1, 8, "数量", True),
            seed=numeric(d.get("seed", secrets.randbits(32)), 0, 4294967295, "种子", True),
            steps=numeric(d.get("steps", 8), 1, 32, "步数", True),
            project=category(d.get("project", "")),
            status="queued",
            done=0,
            ids=[],
            error="",
            model=model["id"],
            revision=model["revision"],
            collection=text(d.get("collection", ""), 80, False),
        )
        with self.db.lock:
            if self.closing:
                raise ValueError("正在关闭工作台")
            if self.q.qsize() >= 24:
                raise ValueError("队列已满，请稍后重试")
            self.db.enroll(task["project"])
            self.db.save_job(task)
            self.q.put(task)
            return dict(task, ids=[])

    def lookup(self, job_id):
        with self.db.lock:
            if not isinstance(job_id, str) or job_id not in self.db.jobs:
                raise ValueError("任务不存在或已结束会话")
            j = self.db.jobs[job_id]
            return dict(j, ids=j["ids"][:])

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

    def loop(self):
        while True:
            job = self.q.get()
            try:
                self.run(job)
            except Exception as e:
                traceback.print_exc()
                with self.db.lock:
                    if job["status"] != "cancelled":
                        job.update(status="error", error=str(e)[:350])
            finally:
                proc = self.process
                if proc:
                    if proc.poll() is None:
                        proc.kill()
                    proc.wait()
                    proc.stdout.close()
                for i in range(job["count"]):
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
            p.stdin.write(json.dumps(j))
            p.stdin.close()
        for line in p.stdout:
            if not line.startswith("RESULT "):
                print(line, end="", flush=True)
                continue
            info = json.loads(line[7:])
            i = info["index"]
            if i != j["done"] or not 0 <= i < j["count"]:
                raise RuntimeError("生成批次顺序异常")
            src = self.db.runtime / (j["id"] + "-" + str(i) + ".wav")
            with self.db.lock:
                if j["status"] == "cancelled":
                    return
                item = self.db.add(
                    src,
                    dict(
                        title=j["title"] + (f" · {i + 1:02}" if j["count"] > 1 else ""),
                        prompt=j["prompt"],
                        caption=j["caption"],
                        project=j["project"],
                        kind="generated",
                        seed=(j["seed"] + i) % (2**32),
                        steps=j["steps"],
                        model=info["model"],
                        revision=info["revision"],
                        requested_duration=j["duration"],
                        mlx_audio=version("mlx-audio"),
                        elapsed_s=info["seconds"],
                        device=info["device"],
                        batch=j["id"],
                        variant=i + 1,
                    ),
                )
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
