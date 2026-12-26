"""Idempotent submissions share the existing persistent Runner and its local cancellation path."""

import hashlib
import json
import re
import threading
from itertools import islice

from . import voice_edit
from .agent_tools import GENERATION
from .records import ident, numeric

WRITES = {
    "generate_sfx": "sfx",
    "generate_music": "music",
    "generate_voice": "voice",
    "retake_voice": "retake",
}
ACTIVE = ("queued", "running")
GLOBAL_LIMIT = 16


def public_job(task):
    fields = (
        "id",
        "task",
        "model",
        "status",
        "created",
        "started",
        "finished",
        "done",
        "count",
        "segment",
        "retry_of",
    )
    data = {k: task[k] for k in fields if k in task}
    data.update(ids=list(task["ids"]), request_id=task["agent"]["request_id"])
    if task["status"] == "error":
        data["error"] = "任务中断或生成失败。请在对应的本机工作台查看详情。"
    return data


def belongs(task, grant, project):
    return task.get("agent", {}).get("client") == grant["id"] and task.get("project") == project


class AgentJobs:
    def __init__(self, runner, keys):
        self.runner = runner
        self.db = runner.db
        self.keys = keys
        self.submissions = threading.Lock()

    def _owned(self, grant, project, uid):
        job = self.db.jobs.get(ident(uid))
        if not job or not belongs(job, grant, project):
            raise ValueError("找不到此客户端的任务")
        return job

    def query(self, grant, project, tool, args):
        with self.db.lock:
            if tool == "list_jobs":
                limit = numeric(args.get("limit", 10), 1, 30, "数量", True)
                rows = (j for j in reversed(self.db.jobs.values()) if belongs(j, grant, project))
                return dict(jobs=[public_job(j) for j in islice(rows, limit)])
            job = self._owned(grant, project, args["id"])
            if tool == "cancel_job":
                job = self.runner.cancel(job["id"])
            return public_job(job)

    def _prepare(self, project, kind, args):
        if not isinstance(kind, str) or kind not in GENERATION or not isinstance(args, dict):
            raise ValueError("未知生成类型")
        fields, required = GENERATION[kind]
        if set(args) - fields.keys() or set(required) - args.keys():
            raise ValueError("生成参数无效")
        numeric(args.get("count", 1), 1, 4, "候选数量", True)
        data = dict(args, project=project)
        if kind == "retake":
            return voice_edit.prepare_retake(self.runner, data)
        if kind == "voice":
            if data.setdefault("task", "voice") not in ("voice", "narration"):
                raise ValueError("配音用途无效")
        else:
            data["task"] = kind
        return self.runner.prepare(data)

    def _build(self, grant, project, tool, args):
        if tool == "retry_job":
            with self.db.lock:
                old = self._owned(grant, project, args["id"])
                if any(j.get("retry_of") == old["id"] for j in self.db.jobs.values()):
                    raise ValueError("此任务已有重试记录，请查看最近任务")
                return [self.runner.prepare_retry(old["id"])]
        if tool == "batch_generate":
            rows = args["rows"]
            if (
                not isinstance(rows, list)
                or not 1 <= len(rows) <= 8
                or not all(isinstance(r, dict) for r in rows)
            ):
                raise ValueError("一次请提交 1 至 8 行")
            jobs = []
            for row in rows:
                data = row.copy()
                jobs.append(self._prepare(project, data.pop("kind", None), data))
            return jobs
        return [self._prepare(project, WRITES[tool], args)]

    def _capacity(self, grant, count):
        active = [
            j["agent"]["client"]
            for j in self.db.jobs.values()
            if j["status"] in ACTIVE and "agent" in j
        ]
        if (
            active.count(grant["id"]) + count > grant["max_pending"]
            or len(active) + count > GLOBAL_LIMIT
            or self.runner.q.qsize() + count > 24
        ):
            raise ValueError("智能体队列已满或超出客户端配额，请减小批次或稍后再试")

    def submit(self, token, project, tool, args):
        request = args.pop("request_id")
        if not isinstance(request, str) or not re.fullmatch(
            r"[A-Za-z0-9][A-Za-z0-9._:-]{0,79}", request
        ):
            raise ValueError("request_id 格式无效")
        raw = json.dumps(
            [project, tool, args], sort_keys=True, separators=(",", ":"), allow_nan=False
        ).encode()
        digest = hashlib.sha256(raw).hexdigest()
        batch = tool == "batch_generate"

        def response(tasks, replayed):
            if batch:
                return dict(replayed=replayed, jobs=[public_job(t) for t in tasks])
            return dict(public_job(tasks[0]), replayed=replayed)

        # A timeout after persistence is safe to retry even after a full server restart.
        # Serialize admission, never block the library lock on translation or generation.
        with self.submissions:
            with self.db.lock:
                grant = self.keys.authenticate(token)
                prior = [
                    j
                    for j in self.db.jobs.values()
                    if j.get("agent", {}).get("client") == grant["id"]
                    and j["agent"]["request_id"] == request
                ]
                if prior:
                    if any(j["agent"]["digest"] != digest for j in prior):
                        raise ValueError("request_id 已用于其他请求，不能更换参数")
                    prior.sort(key=lambda row: row["agent"]["index"])
                    if any(
                        j["agent"]["size"] != len(prior) or j["agent"]["index"] != i
                        for i, j in enumerate(prior)
                    ):
                        raise ValueError("批次记录不完整，请在本机检查后再试")
                    return response(prior, True)
                rows = args.get("rows")
                self._capacity(grant, len(rows) if batch and isinstance(rows, list) else 1)
            jobs = self._build(grant, project, tool, args)
            with self.db.lock:
                grant = self.keys.authenticate(token)
                self._capacity(grant, len(jobs))
                for index, job in enumerate(jobs):
                    job["agent"] = dict(
                        client=grant["id"],
                        request_id=request,
                        digest=digest,
                        index=index,
                        size=len(jobs),
                    )
                self.runner.enqueue_script(jobs)
                return response(jobs, False)
