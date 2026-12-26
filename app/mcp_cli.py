"""Local control plane. Never put a bearer token in process arguments or normal CLI output."""

import base64
import hashlib
import os
import stat
from pathlib import Path

from .config import outside_code


def commands(parser):
    group = parser.add_parser("mcp", help="Manage scoped MCP clients on this workstation")
    actions = group.add_subparsers(dest="operation", required=True)
    actions.add_parser("status")
    actions.add_parser("stop")
    start = actions.add_parser("start", help="Start a temporary Streamable HTTP listener")
    start.add_argument("--host", default="127.0.0.1")
    start.add_argument("--port", type=int)
    start.add_argument("--cert")
    start.add_argument("--key")
    start.add_argument(
        "--self-signed", action="store_true", help="Create or reuse a private per-address TLS identity"
    )
    actions.add_parser("kit").add_argument("--out", required=True)
    stdio = actions.add_parser("stdio", help="Serve on stdio with a private file or SOUNDBENCH_TOKEN")
    stdio.add_argument("--token-file")
    actions.add_parser("revoke").add_argument("id")
    attach = actions.add_parser(
        "attach", help="Register a library. Optionally enable project operations via its local port."
    )
    attach.add_argument("--name", required=True)
    attach.add_argument("--path", required=True)
    attach.add_argument("--port", type=int)
    actions.add_parser("detach").add_argument("id")
    issue = actions.add_parser("issue")
    issue.add_argument("--name", required=True)
    issue.add_argument("--project", action="append", default=[])
    issue.add_argument(
        "--all-assets",
        action="store_true",
        help="Include shared audio and current registered libraries",
    )
    issue.add_argument("--scope", choices=("read", "generate", "studio"), default="read")
    issue.add_argument("--hours", type=int, default=24)
    issue.add_argument("--max-pending", type=int, default=4)
    issue.add_argument("--out", required=True, help="New file outside the checkout, mode 0600")


def protected_token(path):
    if path.is_symlink() or not path.is_file() or stat.S_IMODE(path.stat().st_mode) & 0o077:
        raise ValueError("请使用仅所有者可读的密钥文件（chmod 600）")
    with path.open(encoding="ascii") as f:
        return f.read(128).strip()


def run(args, request, local_file):
    cmd = args.operation
    if cmd == "status":
        return request("agents")
    if cmd == "stdio":
        from .agent_service import runtime

        python = runtime()
        if not python:
            raise ValueError("请先安装 requirements-mcp.txt")
        if args.token_file:
            os.environ["SOUNDBENCH_TOKEN"] = protected_token(local_file(args.token_file))
        if not os.environ.get("SOUNDBENCH_TOKEN"):
            raise ValueError("请提供 --token-file 或 SOUNDBENCH_TOKEN")
        os.execv(python, [python, "-B", "-m", "app.mcp_gateway", "stdio"])
    data = dict(action=cmd)
    if cmd == "issue":
        target = outside_code(local_file(args.out))
        data.update(
            label=args.name,
            projects=args.project,
            all_assets=args.all_assets,
            scope=args.scope,
            hours=args.hours,
            max_pending=args.max_pending,
        )
        fd = os.open(target, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
        result = None
        try:
            with os.fdopen(fd, "w", encoding="ascii") as f:
                result = request("agents", data)
                f.write(result.pop("token") + "\n")
                f.flush()
                os.fsync(f.fileno())
            return result
        except BaseException:
            target.unlink(missing_ok=True)
            if result:
                request("agents", dict(action="revoke", id=result["id"]))
            raise
    if cmd == "kit":
        target = outside_code(local_file(args.out))
        result = request("agents", data)
        raw = base64.b64decode(result["data"], validate=True)
        digest = hashlib.sha256(raw).hexdigest()
        if digest != result["sha256"]:
            raise ValueError("接入包校验失败")
        with target.open("xb") as f:
            f.write(raw)
        return dict(sha256=digest, bytes=len(raw))
    if cmd == "start":
        data["self_signed"] = args.self_signed
        data["host"] = args.host
        if args.port is not None:
            data["port"] = args.port
        for key in ("cert", "key"):
            value = getattr(args, key)
            if value:
                data[key] = str(Path(local_file(value)).absolute())
    if cmd == "attach":
        data.update(label=args.name, path=str(local_file(args.path).absolute()), port=args.port)
    if cmd in ("revoke", "detach"):
        data["id"] = args.id
    return request("agents", data)
