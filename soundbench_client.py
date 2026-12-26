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
from pathlib import Path
from urllib.parse import urlsplit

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
        self.protocol = None

    def token(self):
        if self.key.exists():
            if self.key.is_symlink() or (os.name == "posix" and self.key.stat().st_mode & 0o077):
                raise ValueError("请使用私有密钥文件（chmod 600 soundbench.token）")
            return check_token(self.key.read_text("ascii").strip())
        return check_token(os.environ.get("SOUNDBENCH_TOKEN", "").strip())

    def request(self, path, payload=None):
        if self.context:
            conn = http.client.HTTPSConnection(self.host, self.port, context=self.context, timeout=120)
        else:
            conn = http.client.HTTPConnection(self.host, self.port, timeout=120)
        headers = {"Authorization": "Bearer " + self.token(), "Connection": "close"}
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
                reply = self.message(msg)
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

    def doctor(self):
        def rpc(method, params, n):
            msg = dict(jsonrpc="2.0", method=method, params=params)
            if n:
                msg["id"] = n
            reply = self.message(msg)
            if n:
                if not reply or reply.get("id") != n or "result" not in reply:
                    raise ValueError("MCP 握手或工具请求失败")
                return reply["result"]

        init = rpc(
            "initialize",
            dict(
                protocolVersion="2025-11-25",
                capabilities={},
                clientInfo=dict(name="soundbench-client", version="0.10.0"),
            ),
            1,
        )
        if init["serverInfo"]["name"] != "SoundBench":
            raise ValueError("请核对 SoundBench 地址")
        rpc("notifications/initialized", {}, None)
        tools = rpc("tools/list", {}, 2)["tools"]
        reply = rpc("tools/call", dict(name="soundbench_list_projects", arguments={}), 3)
        if reply.get("isError"):
            raise ValueError("项目列表不可用")
        print(
            json.dumps(
                dict(
                    server=init["serverInfo"],
                    url=self.url,
                    tools=len(tools),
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
        if not self.key.exists() and not os.environ.get("SOUNDBENCH_TOKEN"):
            token = check_token(getpass.getpass("请粘贴本设备的 SoundBench 密钥（输入隐藏） ").strip())
            with os.fdopen(
                os.open(self.key, os.O_CREAT | os.O_WRONLY | os.O_EXCL, 0o600), "w", encoding="ascii"
            ) as f:
                f.write(token + "\n")
        self.doctor()
        if not re.fullmatch(r"[a-zA-Z0-9_-]{1,48}", name):
            raise ValueError("服务名只能包含英文字母、数字、短横线和下划线")
        codex = shutil.which("codex")
        if not codex:
            raise ValueError("已连通工作台。请在 Codex 的 MCP 设置中添加 stdio 命令，见接入说明")
        if subprocess.run([codex, "mcp", "get", name, "--json"], capture_output=True).returncode == 0:
            raise ValueError("该名称已注册。已有配置未更改，可以用 --name 指定新名称")
        subprocess.run(
            [
                codex,
                "mcp",
                "add",
                name,
                "--",
                sys.executable,
                str(HERE),
                "--config",
                str(self.config),
                "stdio",
            ],
            check=True,
        )


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--config", type=Path, default=HERE.with_name("soundbench.json"))
    commands = p.add_subparsers(dest="action", required=True)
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
        client = Client(args.config)
        if args.action == "fetch":
            print(json.dumps(client.fetch(args.download_id, args.sha256, args.out), ensure_ascii=False))
        elif args.action == "setup":
            client.setup(args.name)
        elif args.action == "stdio":
            client.stdio()
        else:
            client.doctor()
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
