"""Portable public connection kit. It never contains a token or server private key."""

import base64
import hashlib
import io
import json
import re
import ssl
import subprocess
from pathlib import Path
from zipfile import ZIP_DEFLATED, ZipFile, ZipInfo

from .records import BASE, directory, safe_path, write_json


def identity(runtime, python, host, *, discovery=False):
    parent = directory(directory(runtime, "agents"), "tls")
    # Discovery has a single reference IP per workspace. It names the original
    # certificate in TLS, independently of the current network interface address.
    if discovery:
        from soundbench_discovery import private

        if not private(host):
            raise ValueError("自动发现仅支持私有局域网 IPv4 地址")
        marker = safe_path(parent, "discovery.json")
        if marker.exists():
            settings = json.loads(marker.read_text("utf8"))
            host = settings.get("identity_host") if isinstance(settings, dict) else None
            if not private(host):
                raise ValueError("自动发现身份文件无效")
    folder = safe_path(parent, host)
    if discovery and marker.exists() and not folder.exists():
        raise ValueError("自动发现身份已丢失，请恢复证书或重新配置")
    if not folder.exists():
        try:
            subprocess.run(
                [python, "-B", "-m", "app.mcp_certificate", host, str(folder)],
                cwd=BASE,
                timeout=12,
                stdin=subprocess.DEVNULL,
                capture_output=True,
                check=True,
            )
        except (OSError, subprocess.SubprocessError) as exc:
            raise ValueError("未能创建本机证书，请检查 MCP 环境与数据盘") from exc
    cert = safe_path(folder, "server.crt")
    key = safe_path(folder, "server.key")
    if discovery:
        if not cert.is_file() or not key.is_file():
            raise ValueError("自动发现需要完整的原始证书和私钥")
        if not marker.exists():
            write_json(marker, {"identity_host": host})
    return dict(cert=str(cert), key=str(key))


def bundle(gateway):
    with gateway.lock:
        status = gateway.status()
        if not status["active"]:
            raise ValueError("请先启动 MCP 连接")
        settings = {"url": status["url"]}
        if gateway.bind.get("discovery"):
            settings.update(discovery=True, identity_host=Path(gateway.bind["cert"]).parent.name)
        data = io.BytesIO()
        with ZipFile(data, "w", compression=ZIP_DEFLATED) as archive:
            if status["tls"]:
                raw = Path(gateway.bind["cert"]).read_bytes()
                certs = re.findall(
                    rb"-----BEGIN CERTIFICATE-----\s+[A-Za-z0-9+/=\s]+?-----END CERTIFICATE-----", raw
                )
                if not certs:
                    raise ValueError("无法提取 TLS 公钥证书")
                # Strictly re-encode just certificates, even for a combined PEM file.
                pem = "".join(
                    ssl.DER_cert_to_PEM_cert(ssl.PEM_cert_to_DER_cert(c.decode("ascii"))) for c in certs
                )
                archive.writestr("soundbench.crt", pem)
                settings["certificate"] = "soundbench.crt"
            archive.writestr("soundbench.json", json.dumps(settings, indent=2))
            for name in (
                "soundbench_client.py",
                "soundbench_install.py",
                "soundbench_projects.py",
                "soundbench_discovery.py",
                "skills/soundbench/SKILL.md",
                "skills/soundbench/agents/openai.yaml",
            ):
                archive.writestr(name, (BASE / name).read_bytes())
            launcher = ZipInfo.from_file(BASE / "client/Connect.command", "Connect.command")
            launcher.create_system = 3
            launcher.external_attr = 0o100755 << 16
            archive.writestr(launcher, (BASE / "client/Connect.command").read_bytes())
            archive.writestr(
                "Connect.cmd",
                (BASE / "client/Connect.cmd").read_text(encoding="ascii").replace("\n", "\r\n"),
            )
            archive.writestr("binding.md", (BASE / "docs/binding.md").read_bytes())
            archive.writestr("README.md", (BASE / "docs" / "client.md").read_bytes())
        raw = data.getvalue()
        return dict(sha256=hashlib.sha256(raw).hexdigest(), data=base64.b64encode(raw).decode("ascii"))
