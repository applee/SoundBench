"""Optional macOS login restore. No background installer and no implicit network activation."""

import ipaddress
import json
import os
import plistlib
import re
import socket
import subprocess
import sys
import time
from hashlib import sha256
from pathlib import Path

from soundbench_discovery import private

from .agent_discovery import address
from .config import DATA, HOME, MODELS, PORT, instance_for, outside_code, require_workspace
from .records import BASE, digest, numeric, read_json, safe_path

LABEL = "io.github.applee.soundbench.mcp"
PROFILE = "SOUNDBENCH_LOGIN_PROFILE"

# The Python interpreter may be on the same removable drive as the workspace.
# No user-supplied strings or arguments are interpolated in this shell program.
_BOOT = """set -eu
umask 077
unset PYTHONPATH PYTHONHOME SOUNDBENCH_TOKEN
for ((i=0; i<30; i++)); do
  if [[ -x "$SOUNDBENCH_PYTHON" && -f "$SOUNDBENCH_HOME/workspace.json" ]]; then
    exec "$SOUNDBENCH_PYTHON" -B -m app.agent_startup
  fi
  /bin/sleep 2
done
exit 1
"""


def register(actions):
    parser = actions.add_parser("autostart", help="macOS login restore for the selected LAN only")
    parser.add_argument("autostart", choices=("enable", "disable", "status"))


def _path():
    return Path.home() / "Library" / "LaunchAgents" / (LABEL + ".plist")


def runtime():
    from .agent_service import runtime as mcp_runtime

    return mcp_runtime()


def _interface(host):
    return next((name for _, name in socket.if_nameindex() if address(name) == host), None)


def _network(interface):
    host = address(interface)
    if not host:
        return None
    rows = subprocess.run(
        ["/sbin/ifconfig", interface, "inet"],
        text=True,
        capture_output=True,
        timeout=2,
        check=True,
    ).stdout
    mask = re.search(r"\binet\s+" + re.escape(host) + r"\s+netmask\s+(0x[0-9a-fA-F]{1,8})\b", rows)
    if not mask:
        raise ValueError("无法确定局域网掩码")
    value = ipaddress.IPv4Address(int(mask[1], 16))
    subnet = ipaddress.IPv4Network(f"{host}/{value}", strict=False)
    if not (private(str(subnet.network_address)) and private(str(subnet.broadcast_address))):
        raise ValueError("仅允许登录后恢复私有局域网")
    return host, str(subnet)


def _load():
    path = _path()
    if path.is_symlink() or path.parent.is_symlink() or path.parent.parent.is_symlink():
        raise ValueError("不能通过符号链接管理登录项")
    if not path.exists():
        return None
    if not path.is_file() or path.stat().st_uid != os.getuid():
        raise ValueError("已有同名登录项，未修改")
    try:
        item = plistlib.loads(path.read_bytes())
        if item["Label"] == LABEL and PROFILE in item["EnvironmentVariables"]:
            return item
    except (plistlib.InvalidFileException, ValueError, TypeError, KeyError):
        pass
    raise ValueError("已有其他登录项占用此文件，未修改")


def _targets(mcp_port):
    # Only producer peers previously approved on the host; never open read-only archives.
    if not outside_code(DATA).is_dir() or not outside_code(MODELS).is_dir():
        raise ValueError("请确认数据盘和模型目录已就绪")
    main = require_workspace(HOME)
    agents = safe_path(safe_path(main, "runtime"), "agents")
    tls = safe_path(agents, "tls")
    anchor = read_json(safe_path(tls, "discovery.json"))["identity_host"]
    if not private(anchor):
        raise ValueError("登录启动需要已登记的主机证书")
    folder = safe_path(tls, anchor)
    if not safe_path(folder, "server.key").is_file():
        raise ValueError("请检查主机的 TLS 私钥")
    cert = digest(safe_path(folder, "server.crt"))
    registry = safe_path(agents, "libraries.json")
    rows = read_json(registry) if registry.exists() else {}
    targets = [(main, PORT)]
    ports = {PORT, mcp_port}
    for record in rows.values():
        if record["port"] is None:
            continue
        port = numeric(record["port"], 1024, 65535, "工作区端口", True)
        root = require_workspace(record["path"])
        if (
            port in ports
            or str(root) != record["path"]
            or read_json(root / "workspace.json")["id"] != record["workspace"]
        ):
            raise ValueError("工作区端口或身份不一致，请检查工作区登记")
        ports.add(port)
        targets.append((root, port))
    pinned = [(instance_for(root), port) for root, port in targets]
    signature = sha256(json.dumps([cert, pinned]).encode()).hexdigest()
    return targets, signature


def _make(info):
    host = info.get("host")
    if not (info.get("active") and info.get("tls") and info.get("discovery") and private(host)):
        raise ValueError("请先启动带自动发现的局域网 HTTPS 服务")
    interface = _interface(host)
    network = _network(interface) if interface else None
    interpreter = runtime()
    if not network or network[0] != host or not interpreter:
        raise ValueError("无法核实网卡、局域网或 MCP 环境")
    port = numeric(info["port"], 1024, 65535, "MCP 端口", True)
    targets, pinned = _targets(port)
    profile = dict(
        interface=interface, network=network[1], port=port, workspaces=len(targets), pinned=pinned
    )
    # Allow-list only the paths needed at login. Never serialize the CLI environment or device data.
    return dict(
        Label=LABEL,
        RunAtLoad=True,
        WorkingDirectory=str(BASE),
        ProgramArguments=["/bin/bash", "-c", _BOOT],
        EnvironmentVariables={
            "SOUNDBENCH_DATA": str(DATA),
            "SOUNDBENCH_HOME": str(HOME),
            "SOUNDBENCH_PORT": str(PORT),
            "SOUNDBENCH_MODELS": str(MODELS),
            "SOUNDBENCH_PYTHON": sys.executable,
            "SOUNDBENCH_MCP_PYTHON": interpreter,
            "PYTHONNOUSERSITE": "1",
            PROFILE: json.dumps(profile, sort_keys=True),
        },
    )


def run(args, request):
    if sys.platform != "darwin":
        raise ValueError("登录启动仅支持 macOS 制作主机")
    item = _load()
    path = _path()
    if args.autostart == "disable" and item:
        path.unlink()
        item = None
    elif args.autostart == "enable":
        expected = _make(request("agents"))
        if item and item != expected:
            raise ValueError("登录配置不同，请先停用原登录项，核对后再次启用")
        if not item:
            path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
            data = plistlib.dumps(expected)
            with os.fdopen(os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "wb") as f:
                f.write(data)
            item = expected
    if not item:
        return dict(enabled=False)
    profile = json.loads(item["EnvironmentVariables"][PROFILE])
    return dict(
        enabled=True, **{key: profile[key] for key in ("interface", "network", "port", "workspaces")}
    )


def restore():
    """One bounded attempt. Recheck approval and subnet immediately before LAN publication."""
    item = _load()
    if not item or item["WorkingDirectory"] != str(BASE):
        raise ValueError("未启用此工作台的登录启动")
    profile = json.loads(item["EnvironmentVariables"][PROFILE])
    port = profile["port"]
    targets, pinned = _targets(port)
    if pinned != profile["pinned"]:
        raise ValueError("主机证书或制作工作区已更改，请重新确认登录设置")
    interface = profile["interface"]
    network = _network(interface)
    for _ in range(10):
        if network:
            break
        time.sleep(2)
        network = _network(interface)
    if not network or network[1] != profile["network"]:
        raise ValueError("网卡或网段变化，未开启网络监听")
    deadline = time.monotonic() + 150

    def start(cmd, root, local):
        wait = deadline - time.monotonic()
        if wait <= 0:
            raise TimeoutError("启动工作区超时")
        env = dict(os.environ, SOUNDBENCH_HOME=str(root), SOUNDBENCH_PORT=str(local))
        env.pop(PROFILE, None)
        env.pop("SOUNDBENCH_TOKEN", None)
        subprocess.run(cmd, cwd=BASE, env=env, check=True, timeout=min(wait, 60))

    for root, local in targets:
        start([str(BASE / "service"), "start"], root, local)
    if _load() != item or _network(interface) != network or _targets(port)[1] != pinned:
        raise ValueError("登录配置或网络发生变化，未开启网络监听")
    start(
        [
            str(BASE / "soundbench"),
            "mcp",
            "start",
            "--host",
            network[0],
            "--port",
            str(port),
            "--self-signed",
            "--discovery",
        ],
        HOME,
        PORT,
    )


if __name__ == "__main__":
    if sys.platform != "darwin" or not os.environ.get(PROFILE):
        raise SystemExit("请先在主工作台通过 mcp autostart 显式启用")
    restore()
