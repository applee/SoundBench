#!/usr/bin/env python3
"""Portable Codex connector and verified download helper. Python 3.11+, no pip install."""

import argparse
import getpass
import hashlib
import http.client
import json
import os
import re
import shutil
import ssl
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from urllib.parse import urlsplit

import soundbench_install as installer
import soundbench_projects as projects

HERE = Path(__file__).resolve()
MAX_BYTES = 256 * 1024**2
TOKEN = re.compile(r"sb_[0-9a-f]{20}_[A-Za-z0-9_-]{43}")


def check_token(value):
    if not TOKEN.fullmatch(value):
        raise ValueError("请为这台设备配置有效的 SoundBench 密钥")
    return value


class Client:
    def __init__(self, config):
        folder = config.absolute().parent
        settings = json.loads(config.read_text("utf8")) if config.exists() else {}
        self.config = config.absolute()
        self.key = folder / "soundbench.token"
        self.managed = (
            bool(settings.get("installed_profile")) or folder.parent == installer.clients_root()
        )
        if self.managed or settings.get("certificate"):
            installer.identity(config)
        self.url = settings.get("url") or os.getenv("SOUNDBENCH_URL", "")
        address = urlsplit(self.url)
        if (
            address.scheme not in ("https", "http")
            or not address.hostname
            or not address.port
            or address.username is not None
            or address.path != "/mcp"
            or address.query
            or address.fragment
            or address.scheme == "http"
            and address.hostname != "127.0.0.1"
        ):
            raise ValueError("请使用包含端口的 HTTPS /mcp 地址。仅 127.0.0.1 允许 HTTP")
        self.host, self.port = address.hostname, address.port
        self.context = None
        if address.scheme == "https":
            ca = (
                folder / "soundbench.crt" if settings.get("certificate") else os.getenv("SOUNDBENCH_CA")
            )
            # When a trust file is supplied, do not fall back to other CAs.
            self.context = ssl.create_default_context(cafile=ca)
        self.discovery = self.context is not None and settings.get("discovery") is True
        self.protocol = None
        self.serial = 0

    def token(self):
        if self.key.exists():
            if self.key.is_symlink() or (os.name == "posix" and self.key.stat().st_mode & 0o077):
                raise ValueError("请使用私有密钥文件（chmod 600 soundbench.token）")
            return check_token(self.key.read_text("ascii").strip())
        if self.managed or self.key.is_symlink():
            raise ValueError("此客户端缺少设备凭据，请检查配置后重新配对")
        return check_token(os.environ.get("SOUNDBENCH_TOKEN", "").strip())

    def connection(self):
        if self.discovery:
            from soundbench_discovery import connect

            return connect(self)
        if self.context:
            return http.client.HTTPSConnection(self.host, self.port, context=self.context, timeout=120)
        return http.client.HTTPConnection(self.host, self.port, timeout=120)

    def pair_request(self, params):
        conn = self.connection()
        try:
            conn.request(
                "POST",
                "/pair",
                json.dumps(params, ensure_ascii=False).encode(),
                headers={"Connection": "close", "Content-Type": "application/json"},
            )
            with conn.getresponse() as r:
                if r.status != 200:
                    message = {
                        403: "请在主机点击「添加开发机」，配对窗口可能已关闭或过期",
                        404: "此主机未提供配对功能，请检查版本或用 setup 手动配置",
                        429: "配对请求过多，请稍后再试",
                    }.get(r.status, "配对失败，请检查主机状态")
                    raise ValueError(message)
                return json.loads(r.read(8192))
        finally:
            conn.close()

    def pair(self, label, *, renew=False):
        if self.key.is_symlink():
            raise ValueError("不能使用符号链接存放密钥")
        if self.key.exists() and not renew:
            raise ValueError("已有设备凭据，请使用 install --renew 续期")
        old = self.token() if self.key.exists() else None
        if renew and not old:
            raise ValueError("未发现可续期的设备，请重新配对")
        params = dict(action="begin", label=label)
        if old:
            params["renew_token"] = old
        start = self.pair_request(params)
        code = start["code"]
        if not re.fullmatch("[A-Z]{4}-[A-Z]{4}", code):
            raise ValueError("配对响应异常")
        print(f"请在主机「智能体连接」核对 {code} 并批准本次配对。", file=sys.stderr, flush=True)
        if old:
            print(
                f"续期时请在主机选择原设备 …{old[17:23]}，保留原有任务。", file=sys.stderr, flush=True
            )
        deadline = time.monotonic() + 300
        while time.monotonic() < deadline:
            time.sleep(2)
            response = self.pair_request(dict(action="poll", secret=start["secret"]))
            if response["state"] == "waiting":
                continue
            if response["state"] != "approved":
                raise ValueError("配对被拒绝或已过期，未更改本机凭据")
            token = check_token(response["token"])
            if old and old[:23] != token[:23]:
                raise ValueError("主机选择了其他设备，请撤销错误授权后重新续期。原凭据已保留")
            installer.atomic(self.key, (token + "\n").encode("ascii"))
            return
        raise ValueError("配对超时，请在主机重新开启配对窗口")

    def request(self, path, payload=None):
        headers = {"Authorization": "Bearer " + self.token(), "Connection": "close"}
        conn = self.connection()
        try:
            if payload is None:
                conn.request("GET", path, headers=headers)
            else:
                headers.update(
                    {
                        "Content-Type": "application/json",
                        "Accept": "application/json, text/event-stream",
                    }
                )
                if self.protocol:
                    headers["MCP-Protocol-Version"] = self.protocol
                conn.request("POST", path, payload, headers)
            response = conn.getresponse()
            if response.status not in ((200, 202) if payload else (200,)):
                raise ValueError(
                    "服务拒绝请求 (HTTP %d)，请检查地址、证书、密钥有效期与下载编号" % response.status
                )
            return response
        finally:
            conn.close()

    def message(self, msg):
        payload = json.dumps(msg, ensure_ascii=False, allow_nan=False, separators=(",", ":")).encode()
        with self.request("/mcp", payload) as r:
            if r.status == 202:
                return None
            reply = json.load(r)
        if msg.get("method") == "initialize" and "result" in reply:
            self.protocol = reply["result"]["protocolVersion"]
        return reply

    def stdio(self):
        # One JSON-RPC message per line. No logging or setup prompts on stdout.
        for line in sys.stdin.buffer:
            if not line.strip():
                continue
            msg = json.loads(line)
            try:
                reply = self.dispatch(msg)
            except (OSError, ValueError, http.client.HTTPException) as exc:
                if "id" not in msg:
                    continue
                reply = dict(
                    jsonrpc="2.0", id=msg["id"], error=dict(code=-32000, message=str(exc)[:200])
                )
            if reply is not None:
                sys.stdout.buffer.write(
                    json.dumps(reply, ensure_ascii=False, separators=(",", ":")).encode() + b"\n"
                )
                sys.stdout.buffer.flush()

    def dispatch(self, msg):
        method = msg.get("method")
        if method == "tools/call" and msg.get("params", {}).get("name", "").startswith(projects.PREFIX):
            return projects.call(self, msg)
        reply = self.message(msg)
        if reply and "result" in reply:
            if method == "tools/list":
                catalog = reply["result"]
                catalog["tools"] = [
                    t for t in catalog["tools"] if not t["name"].startswith(projects.PREFIX)
                ]
                return projects.augment(self, reply)
            if method == "initialize":
                info = reply["result"]
                info["instructions"] = (
                    info.get("instructions", "")
                    + " Use soundbench_local_bindings first for local delivery. Match the repository and project before using soundbench_local_pull. Local destination paths are never sent to the host."
                )
        return reply

    def rpc(self, method, params):
        if not self.protocol and method != "initialize":
            self.initialize()
        self.serial += 1
        n = self.serial
        reply = self.message(dict(jsonrpc="2.0", id=n, method=method, params=params))
        if not reply or reply.get("id") != n or "result" not in reply:
            raise ValueError("MCP 握手或工具请求失败")
        return reply["result"]

    def initialize(self):
        init = self.rpc(
            "initialize",
            dict(
                protocolVersion="2025-11-25",
                capabilities={},
                clientInfo=dict(name="soundbench-client", version="0.11.0"),
            ),
        )
        if init["serverInfo"]["name"] != "SoundBench":
            raise ValueError("请核对 SoundBench 地址")
        self.message(dict(jsonrpc="2.0", method="notifications/initialized", params={}))
        return init

    def doctor(self):
        init = self.initialize()
        tools = self.rpc("tools/list", {})["tools"]
        reply = self.rpc("tools/call", dict(name="soundbench_list_projects", arguments={}))
        if reply.get("isError"):
            raise ValueError("项目列表不可用")
        extra = projects.augment(self, {"result": {"tools": []}})["result"]["tools"]
        print(
            json.dumps(
                dict(
                    server=init["serverInfo"],
                    url=self.url,
                    tools=len(tools),
                    local_tools=len(extra),
                    **reply["structuredContent"],
                ),
                ensure_ascii=False,
            )
        )

    def fetch(self, uid, expected, target):
        if not re.fullmatch(r"[0-9a-f]{20}", uid) or not re.fullmatch(r"[a-f0-9]{64}", expected):
            raise ValueError("请输入下载编号和完整 SHA-256")
        if target.exists() or target.is_symlink():
            raise FileExistsError("目标文件已存在")
        digest = hashlib.sha256()
        count = 0
        tmp = None
        try:
            with (
                self.request("/files/" + uid) as src,
                tempfile.NamedTemporaryFile(dir=target.parent, suffix=".part", delete=False) as f,
            ):
                tmp = Path(f.name)
                while chunk := src.read(128 * 1024):
                    count += len(chunk)
                    if count > MAX_BYTES:
                        raise ValueError("超过允许的传输大小")
                    digest.update(chunk)
                    f.write(chunk)
                if not count or digest.hexdigest() != expected:
                    raise ValueError("下载摘要不符，已丢弃临时文件")
                f.flush()
                os.fsync(f.fileno())
            try:
                os.link(tmp, target)
            except FileExistsError:
                raise
            except OSError:
                # Filesystems without hard links still get exclusive creation.
                with tmp.open("rb") as src, target.open("xb") as out:
                    try:
                        shutil.copyfileobj(src, out)
                        out.flush()
                    except BaseException:
                        out.close()
                        target.unlink(missing_ok=True)
                        raise
        finally:
            if tmp is not None:
                tmp.unlink(missing_ok=True)
        return dict(bytes=count, sha256=expected, file=str(target))

    def setup(self, name):
        if self.managed:
            raise ValueError("已安装客户端请用 install，setup 仅适用于独立目录")
        if not self.key.exists() and not os.environ.get("SOUNDBENCH_TOKEN"):
            token = check_token(getpass.getpass("请粘贴本设备的 SoundBench 密钥（输入隐藏） ").strip())
            with os.fdopen(
                os.open(self.key, os.O_CREAT | os.O_WRONLY | os.O_EXCL, 0o600), "w", encoding="ascii"
            ) as f:
                f.write(token + "\n")
        self.doctor()
        return installer.registration(name, HERE, self.config)


def main():
    p = argparse.ArgumentParser(description=__doc__)
    source = p.add_mutually_exclusive_group()
    source.add_argument("--config", type=Path)
    source.add_argument(
        "--profile", help="Use a named installed profile for project or diagnostic commands"
    )
    commands = p.add_subparsers(dest="action", required=True)
    install = commands.add_parser("install", help="Pair or update a persistent Codex profile")
    install.add_argument("--name", default="soundbench")
    install.add_argument("--label")
    install.add_argument(
        "--renew", action="store_true", help="Rotate this device credential after host approval"
    )
    install.add_argument("--repair", action="store_true", help="Repair a changed Python executable")
    install.add_argument(
        "--skill", action="store_true", help="Install the optional bundled Codex skill"
    )
    commands.add_parser("uninstall").add_argument("--name", default="soundbench")
    projects.register(commands)
    for cmd in ("doctor", "stdio"):
        commands.add_parser(cmd)
    setup = commands.add_parser(
        "setup", help="Verify the connection, then register a named Codex MCP server"
    )
    setup.add_argument("--name", default="soundbench")
    fetch = commands.add_parser("fetch", help="Verify a WAV or ZIP and save it to a new file")
    fetch.add_argument("download_id")
    fetch.add_argument("--sha256", required=True)
    fetch.add_argument("--out", required=True, type=Path)
    args = p.parse_args()
    try:
        if args.profile and args.action in ("install", "uninstall"):
            raise ValueError("安装或移除时请用 --name 指定服务名")
        if args.profile:
            args.config = installer.folder(args.profile) / "soundbench.json"
            if not args.config.is_file():
                raise ValueError("没有该本机配置，请先安装客户端")
        elif args.config is None:
            args.config = HERE.with_name("soundbench.json")
            if args.action in ("bind", "bindings", "unbind", "doctor", "fetch") and not os.getenv(
                "SOUNDBENCH_TOKEN"
            ):
                args.config = installer.select_profile(args.config)
        if args.action == "install":
            return 0 if installer.install(Client, args) else 2
        if args.action == "uninstall":
            installer.uninstall(args.name)
            return 0
        client = Client(args.config)
        if args.action == "fetch":
            print(json.dumps(client.fetch(args.download_id, args.sha256, args.out), ensure_ascii=False))
        elif args.action == "setup":
            return 0 if client.setup(args.name) else 2
        elif args.action == "stdio":
            client.stdio()
        elif args.action == "doctor":
            client.doctor()
        else:
            projects.run(client, args)
    except ssl.SSLError:
        print("主机证书校验失败，请核对配对包和主机身份。不要跳过校验。", file=sys.stderr)
        return 1
    except (ConnectionError, TimeoutError):
        print("无法连接工作台，请检查主机唤醒状态、外置盘、地址和 MCP 服务。", file=sys.stderr)
        return 1
    except (
        ValueError,
        KeyError,
        EOFError,
        RuntimeError,
        OSError,
        http.client.HTTPException,
        subprocess.SubprocessError,
    ) as exc:
        print(str(exc), file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
