"""Install a portable, host-pinned SoundBench profile without touching other Codex servers."""

import hashlib
import json
import os
import re
import shutil
import socket
import subprocess
import sys
import tempfile
from pathlib import Path
from urllib.parse import urlsplit

HERE = Path(__file__).resolve().parent
PROGRAMS = (
    "soundbench_client.py",
    "soundbench_install.py",
    "soundbench_discovery.py",
    "soundbench_projects.py",
)
SKILL = ("SKILL.md", "agents/openai.yaml")


def atomic(path, data):
    if path.is_symlink() or (path.exists() and not path.is_file()):
        raise ValueError("请使用真实文件，不可使用符号链接")
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as out:
        tmp = Path(out.name)
        try:
            out.write(data)
            out.flush()
            os.fsync(out.fileno())
            out.close()
            os.replace(tmp, path)
        finally:
            tmp.unlink(missing_ok=True)


def validate_name(name):
    if not re.fullmatch(r"[a-zA-Z0-9_-]{1,48}", name) or re.fullmatch(
        r"(?i:con|prn|aux|nul|com\d|lpt\d)", name
    ):
        raise ValueError("请为服务使用字母、数字、短横线或下划线组成的有效名称")
    return name


def clients_root():
    base = Path.home() / ".soundbench"
    if os.name == "nt" and os.environ.get("LOCALAPPDATA"):
        base = Path(os.environ["LOCALAPPDATA"]) / "SoundBench"
    return base / "clients"


def folder(name):
    root = clients_root()
    validate_name(name)
    if root.is_dir() and any(
        item.name != name and item.name.casefold() == name.casefold() for item in root.iterdir()
    ):
        raise ValueError("已有名称仅大小写不同的客户端，请检查 --name 或 --profile")
    return root / name


def select_profile(config):
    root = clients_root()
    if config.parent.parent == root or (config.parent / "soundbench.token").exists():
        return config
    if not config.is_file() or not root.is_dir():
        return config
    current = identity(config)
    matches = []
    for entry in root.iterdir():
        candidate = entry / "soundbench.json"
        if entry.is_symlink() or not candidate.is_file() or not (entry / PROGRAMS[0]).is_file():
            continue
        if identity(candidate) == current:
            matches.append(candidate)
    if len(matches) > 1:
        raise ValueError("同一主机有多个配置，请用 --profile 指定身份")
    return matches[0] if matches else config


def identity(config):
    info = json.loads(config.read_text(encoding="utf8"))
    if not info.get("url"):
        raise ValueError("请在主机下载完整的接入包")
    if info.get("certificate"):
        if urlsplit(info["url"]).scheme != "https":
            raise ValueError("证书只能用于 HTTPS 连接")
        crt = config.parent / "soundbench.crt"
        if crt.is_symlink() or not crt.is_file():
            raise ValueError("接入包缺少独立的主机证书")
        return ("https", hashlib.sha256(crt.read_bytes()).hexdigest())
    return ("url", info["url"])


def stage(config, dest):
    """All code, certs and local data live outside the unzipped kit."""
    source_id = identity(config)
    for path in (dest.parent.parent, dest.parent, dest):
        if path.is_symlink():
            raise ValueError("不能将客户端安装到符号链接")
        path.mkdir(mode=0o700, parents=True, exist_ok=True)
    if os.name == "posix" and dest.stat().st_mode & 0o077:
        raise ValueError("客户端目录仅限本人访问，请检查目录权限")
    target = dest / "soundbench.json"
    if target.exists():
        if (
            target.is_symlink()
            or json.loads(target.read_text("utf8")).get("installed_profile") != dest.name
        ):
            raise ValueError("目录不属于此客户端，未修改")
        if source_id != identity(target):
            raise ValueError("已安装的主机身份不同，原有凭据和绑定已保留，请指定新的 --name")
    elif any(dest.iterdir()):
        raise ValueError("安装目录中已有其他文件，未覆盖")
    files = {k: (HERE / k).read_bytes() for k in PROGRAMS}
    info = json.loads(config.read_text("utf8"))
    if info.get("certificate"):
        files["soundbench.crt"] = (config.parent / "soundbench.crt").read_bytes()
    info["installed_profile"] = dest.name
    files[target.name] = json.dumps(info, indent=2).encode()
    for part in ("skills", "skills/soundbench", "skills/soundbench/agents"):
        directory = dest / part
        if directory.is_symlink():
            raise ValueError("技能目录不能为符号链接")
        directory.mkdir(mode=0o700, exist_ok=True)
    for f in SKILL:
        path = "skills/soundbench/" + f
        files[path] = (HERE / path).read_bytes()
    for name in files:
        if (dest / name).is_symlink():
            raise ValueError("安装目录中存在链接，已停止")
    for name, data in files.items():
        atomic(dest / name, data)
    return target


def codex_path():
    path = shutil.which("codex")
    if path:
        return path
    if sys.platform == "darwin":
        for name in (
            "/opt/homebrew/bin/codex",
            "/usr/local/bin/codex",
            "/Applications/Codex.app/Contents/Resources/codex",
        ):
            if os.access(name, os.X_OK):
                return name
    return None


def cli(*args):
    # Avoid project-scoped MCP overrides. No credentials are sent to the CLI.
    env = dict(os.environ)
    env.pop("SOUNDBENCH_TOKEN", None)
    binary = codex_path()
    if not binary:
        raise ValueError("未找到 Codex CLI，请安装或在 Codex 设置中添加 stdio 服务")
    return subprocess.run(
        [binary, "mcp", *args],
        cwd=Path.home(),
        env=env,
        check=True,
        capture_output=True,
        encoding="utf8",
        timeout=30,
    ).stdout


def registered(name):
    records = json.loads(cli("list", "--json"))
    if any(r["name"] != name and r["name"].casefold() == name.casefold() for r in records):
        raise ValueError("Codex 已有名称仅大小写不同的服务，请检查 --name")
    return next((r for r in records if r["name"] == name), None)


def check_registration(record, root, repair, config=None):
    """Only a known SoundBench stdio command can be repaired or removed."""
    if record is None:
        return False
    transport = record["transport"]
    argv = transport.get("args") or []
    if argv[:1] == ["-B"]:
        argv = argv[1:]
    script = root / PROGRAMS[0]
    expected = [str(script), "--config", str(config or root / "soundbench.json"), "stdio"]
    if transport["type"] != "stdio" or argv != expected:
        raise ValueError("同名 MCP 使用其他配置。未修改，请使用 --name 指定新名称")
    if record.get("enabled") is False:
        raise ValueError("此服务已在 Codex 停用，请在设置中确认")
    same = transport.get("command") == sys.executable
    if not same and not repair:
        raise ValueError("原 Python 路径不同，检查后运行 install --repair")
    if not same and (
        any(transport.get(k) for k in ("env", "env_vars", "cwd"))
        or any(
            record.get(k) is not None
            for k in ("enabled_tools", "disabled_tools", "startup_timeout_sec", "tool_timeout_sec")
        )
    ):
        raise ValueError("检测到自定义 MCP 设置，未覆盖")
    return same


def registration(name, script, config, repair=False):
    validate_name(name)
    if not codex_path():
        print("连接已验证。未找到 Codex CLI，请手动添加以下 stdio 配置。", file=sys.stderr)
        print(
            json.dumps(
                dict(command=sys.executable, args=[str(script), "--config", str(config), "stdio"]),
                ensure_ascii=False,
            )
        )
        return False
    existing = registered(name)
    if not check_registration(existing, script.parent, repair, config):
        cli("add", name, "--", sys.executable, "-B", str(script), "--config", str(config), "stdio")
        if not check_registration(registered(name), script.parent, False, config):
            raise ValueError("Codex 未找到刚才的注册，检查 CODEX_HOME")
    print(f"Codex 已注册 {name}。请重新打开 Codex 或新建会话。", file=sys.stderr)
    return True


def install_skill():
    skill = Path(os.environ.get("CODEX_HOME") or Path.home() / ".codex") / "skills" / "soundbench"
    contents = {f: (HERE / "skills" / "soundbench" / f).read_bytes() for f in SKILL}
    if skill.is_symlink() or (skill / "agents").is_symlink():
        raise ValueError("技能目录不能为符号链接")
    if skill.exists():
        if all(
            (skill / n).is_file() and (skill / n).read_bytes() == data for n, data in contents.items()
        ):
            return
        raise ValueError("已有不同的同名技能，未覆盖")
    (skill / "agents").mkdir(mode=0o700, parents=True)
    for f, data in contents.items():
        atomic(skill / f, data)


def install(client_type, args):
    dest = folder(args.name)
    if codex_path():
        check_registration(registered(args.name), dest, args.repair)
    # Validate the incoming kit before changing any installed copy.
    client_type(args.config)
    config = stage(args.config, dest)
    target = client_type(config)
    print(f"客户端目录 {dest}", file=sys.stderr)
    os.environ.pop("SOUNDBENCH_TOKEN", None)
    if args.renew or not target.key.exists():
        target.pair(args.label or socket.gethostname()[:48], renew=args.renew)
    target.doctor()
    if args.skill:
        install_skill()
    return registration(args.name, dest / PROGRAMS[0], config, args.repair)


def uninstall(name):
    dest = folder(name)
    if dest.is_symlink() or dest.parent.is_symlink() or dest.parent.parent.is_symlink():
        raise ValueError("请先检查安装目录")
    marker = dest / "soundbench.json"
    if (
        not marker.is_file()
        or marker.is_symlink()
        or json.loads(marker.read_text("utf8")).get("installed_profile") != name
    ):
        raise ValueError("没有找到对应的已安装客户端，未修改")
    current = registered(name)
    if current:
        check_registration(current, dest, True)
        cli("remove", name)
    if (dest / "soundbench.json").is_file() and (dest / PROGRAMS[0]).is_file():
        for f in PROGRAMS:
            (dest / f).unlink(missing_ok=True)
    print("已移除客户端程序和注册。设备凭据、绑定记录和素材保留。停用设备时请在主机撤销授权。")
