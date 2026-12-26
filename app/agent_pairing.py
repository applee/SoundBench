"""Portable public connection kit. It never contains a token or server private key."""

import base64
import hashlib
import io
import json
import re
import ssl
import subprocess
from pathlib import Path
from zipfile import ZIP_DEFLATED, ZipFile

from .records import BASE, directory, safe_path


def identity(runtime, python, host):
    parent = directory(directory(runtime, "agents"), "tls")
    folder = safe_path(parent, host)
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
    return dict(cert=str(safe_path(folder, "server.crt")), key=str(safe_path(folder, "server.key")))


def bundle(gateway):
    with gateway.lock:
        status = gateway.status()
        if not status["active"]:
            raise ValueError("请先启动 MCP 连接")
        settings = {"url": status["url"]}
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
            archive.writestr("soundbench_client.py", (BASE / "soundbench_client.py").read_bytes())
            archive.writestr("README.md", (BASE / "docs" / "client.md").read_bytes())
        raw = data.getvalue()
        return dict(sha256=hashlib.sha256(raw).hexdigest(), data=base64.b64encode(raw).decode("ascii"))
