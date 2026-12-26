"""The workstation owns jobs, keys and the optional, short-lived HTTP listener."""

import importlib.util
import ipaddress
import json
import os
import re
import select
import subprocess
import sys
import threading
from pathlib import Path

from . import agent_pairing
from .agent_jobs import public_job
from .agent_keys import AccessDenied, PeerGrant
from .agent_tools import TOOLS, WRITES
from .agents import Agents
from .config import DATA, PORT, outside_code
from .records import BASE, ident, numeric, safe_path

PRIVATE = tuple(
    ipaddress.ip_network(net)
    for net in ("10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16", "100.64.0.0/10")
)
LOCAL = "127.0.0.1"
DEFAULT_PORT = PORT + 100 if 1024 <= PORT + 100 <= 65535 else 8897


def runtime():
    custom = os.environ.get("SOUNDBENCH_MCP_PYTHON")
    path = Path(custom) if custom else DATA / ".mcp-venv/bin/python"
    if path.is_absolute() and path.is_file() and os.access(path, os.X_OK):
        return str(path)
    if not custom and all(importlib.util.find_spec(m) for m in ("mcp", "uvicorn", "starlette")):
        return sys.executable
    return None


def endpoint(host=LOCAL, port=DEFAULT_PORT, cert=None, key=None, *, auto=None):
    numeric(port, 1024, 65535, "MCP 端口", True)
    if port == PORT:
        raise ValueError("请为 MCP 使用单独的端口")
    if not isinstance(host, str) or not re.fullmatch(r"[0-9.]{7,15}", host):
        raise ValueError("请填写本机的内网 IPv4 地址")
    address = ipaddress.IPv4Address(host)
    if host != LOCAL and not any(address in net for net in PRIVATE):
        raise ValueError("仅允许 127.0.0.1、私有局域网或专用组网 IPv4 地址")
    if auto:
        if cert or key or not runtime():
            raise ValueError("自动签发需要 MCP 环境，不能同时指定证书或私钥")
        pair = agent_pairing.identity(auto, runtime(), host)
        cert, key = pair["cert"], pair["key"]
    if bool(cert) != bool(key) or (host != LOCAL and not cert):
        raise ValueError("局域网须使用 HTTPS，请同时指定 TLS 证书与私钥")
    if cert:
        for path in (cert, key):
            if (
                not isinstance(path, str)
                or not Path(path).is_absolute()
                or not outside_code(path).is_file()
            ):
                raise ValueError("请选择源码目录外的证书和私钥")
        if Path(key).stat().st_mode & 0o077:
            raise ValueError("TLS 私钥权限过宽，请使用 chmod 600")
    return dict(host=host, port=port, cert=cert, key=key)


class Gateway:
    def __init__(self, db):
        self.db = db
        self.lock = threading.RLock()
        self.proc = None
        self.bind = endpoint()

    def status(self):
        with self.lock:
            host, port, tls = self.bind["host"], self.bind["port"], bool(self.bind["cert"])
            return dict(
                active=self.proc is not None and self.proc.poll() is None,
                available=bool(runtime()),
                host=host,
                port=port,
                tls=tls,
                url=f"{'https' if tls else 'http'}://{host}:{port}/mcp",
                default_port=DEFAULT_PORT,
            )

    def start(self, config):
        with self.lock:
            python = runtime()
            if not python:
                raise ValueError("请先安装 requirements-mcp.txt 并检查 MCP 的 Python 路径")
            if self.status()["active"]:
                if self.bind != config:
                    raise ValueError("已有监听服务，请先停止后再切换地址")
                return self.status()
            env = {
                k: v
                for k, v in os.environ.items()
                if k
                in (
                    "PATH",
                    "LANG",
                    "LC_ALL",
                    "HOME",
                    "TMPDIR",
                    "TEMP",
                    "TMP",
                    "XDG_CACHE_HOME",
                    "SOUNDBENCH_DATA",
                    "SOUNDBENCH_HOME",
                    "SOUNDBENCH_PORT",
                    "PYTHONNOUSERSITE",
                )
            }
            with safe_path(self.db.runtime / "logs", "mcp.log").open("ab") as log:
                self.proc = subprocess.Popen(
                    [python, "-B", "-m", "app.mcp_gateway", "http"],
                    cwd=BASE,
                    stdin=subprocess.PIPE,
                    stdout=subprocess.PIPE,
                    stderr=log,
                    start_new_session=True,
                    env=env,
                )
            try:
                with self.proc.stdin as pipe:
                    pipe.write(json.dumps(dict(config, parent=os.getpid())).encode() + b"\n")
                with self.proc.stdout as ready:
                    if not select.select([ready], [], [], 15)[0] or ready.readline(32) != b"ready\n":
                        raise ValueError(
                            "MCP 启动失败，请检查依赖、地址、端口、证书和 runtime/logs/mcp.log"
                        )
                self.bind = config
                return self.status()
            except Exception:
                self.stop()
                raise

    def stop(self):
        with self.lock:
            if self.proc and self.proc.poll() is None:
                self.proc.terminate()
                try:
                    self.proc.wait(6)
                except subprocess.TimeoutExpired:
                    self.proc.kill()
                    self.proc.wait()
            self.proc = None
            self.bind = endpoint()
            return self.status()


class AgentService:
    def __init__(self, runner):
        self.runner = runner
        self.db = runner.db
        self.gateway = Gateway(self.db)
        self._api = None

    @property
    def api(self):
        # Optional runtime state never blocks loading an offline project or its history.
        with self.db.lock:
            if self._api is None:
                self._api = Agents(self.runner)
            return self._api

    def status(self):
        info = self.gateway.status()
        info["libraries"] = self.api.libraries.describe(
            self.api.libraries.snapshot(), local=True, studio=True
        )
        with self.db.lock:
            pending = {}
            latest = []
            for job in reversed(self.db.jobs.values()):
                if "agent" in job and (len(latest) < 6 or job["status"] in ("queued", "running")):
                    latest.append(
                        dict(
                            public_job(job),
                            title=job["title"],
                            project=job["project"],
                            client=job["agent"]["client"],
                        )
                    )
                if "agent" in job and job["status"] in ("queued", "running"):
                    uid = job["agent"]["client"]
                    pending[uid] = pending.get(uid, 0) + 1
            return dict(
                info,
                projects=sorted(p for p in self.db.registry.records if p),
                recent=latest,
                keys=[dict(k, pending=pending.get(k["id"], 0)) for k in self.api.keys.listing()],
                pending=sum(pending.values()),
                read_tools=len(TOOLS) - len(WRITES),
                tools=len(TOOLS),
            )

    def manage(self, data):
        action = data.get("action")
        if action == "attach":
            return self.api.libraries.attach(data.get("label"), data.get("path"), data.get("port"))
        if action == "detach":
            return self.api.libraries.detach(data.get("id"))
        if action == "issue":
            all_assets = data.get("all_assets", False)
            if type(all_assets) is not bool:
                raise ValueError("请确认全部素材授权")
            return self.api.keys.issue(
                data.get("label"),
                data.get("projects", []),
                libraries=self.api.libraries.snapshot()
                if all_assets or data.get("scope") == "studio"
                else [],
                scope=data.get("scope", "read"),
                hours=data.get("hours", 24),
                max_pending=data.get("max_pending", 4),
            )
        if action == "revoke":
            result = self.api.keys.revoke(data.get("id"))
            self.api.files.purge(result["revoked"])
            return result
        if action == "kit":
            return agent_pairing.bundle(self.gateway)
        if action == "start":
            if self.runner.closing:
                raise ValueError("工作台正在退出")
            with self.gateway.lock:
                config = endpoint(
                    **{k: data[k] for k in ("host", "port", "cert", "key") if k in data},
                    auto=self.db.runtime if data.get("self_signed") is True else None,
                )
                return self.gateway.start(config)
        if action == "stop":
            return self.gateway.stop()
        raise ValueError("未知的智能体管理操作")

    def peer(self, data):
        # Only entered by a local, instance-pinned peer. Do not chain workspaces.
        args = data["arguments"]
        if not isinstance(args, dict) or "workspace" in args or "project" not in args:
            raise AccessDenied()
        token = PeerGrant(
            ident(data["client"]),
            numeric(data["expires"], 1, 2**40, "过期时间", True),
            numeric(data["max_pending"], 1, 8, "配额", True),
        )
        return self.api.call(token, data["name"], args)

    def bridge(self, handler, data, *, peer=False):
        headers = handler.headers.get_all("Authorization", [])
        if not peer and (len(headers) != 1 or not headers[0].startswith("Bearer ")):
            return handler.send_data({"error": "缺少访问凭据"}, code=403)
        token = headers[0][7:] if not peer else None
        try:
            if peer:
                return handler.send_data(self.peer(data))
            action = data.get("action")
            if action == "authenticate":
                result = dict(scope=self.api.keys.authenticate(token)["scope"])
            elif action == "tools":
                result = self.api.tools(token)
            elif action == "call":
                result = self.api.call(token, data["name"], data["arguments"])
            elif action == "file":
                path, entry = self.api.files.resolve(token, data["download_id"])
                return handler.media(
                    path, "application/zip" if entry["filename"].endswith(".zip") else "audio/wav"
                )
            else:
                raise ValueError("未知操作")
            return handler.send_data(result)
        except AccessDenied:
            return handler.send_data({"error": "密钥无效、已过期或无此项目和操作权限"}, code=403)
        except (ConnectionError, TimeoutError):
            raise
        except (
            ValueError,
            KeyError,
            TypeError,
            AttributeError,
            OverflowError,
            OSError,
            RuntimeError,
        ) as exc:
            msg = str(exc) if isinstance(exc, ValueError) else ""
            if not msg or any(ch in msg for ch in ("/", "\\", "\n", "sb_")):
                msg = "参数或资源无效，请检查项目、模型与任务状态"
            return handler.send_data({"error": msg[:240]}, code=400)
