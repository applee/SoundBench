"""Explicit, read-only public Hub requests. The rest of SoundBench stays offline."""

import json
from http.client import HTTPException
from urllib.error import HTTPError, URLError
from urllib.parse import urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener

from . import model_catalog as catalog

MAX_METADATA = 12 * 1024**2
CHUNK = 512 * 1024


def check_url(url):
    u = urlsplit(url)
    host = u.hostname or ""
    if (
        u.scheme != "https"
        or u.username is not None
        or u.password is not None
        or u.port not in (None, 443)
        or not (host == "huggingface.co" or host.endswith((".huggingface.co", ".hf.co")))
    ):
        raise ValueError("已阻止非公开模型来源的跳转")


class HubRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        check_url(newurl)
        return super().redirect_request(req, fp, code, msg, headers, newurl)


client = build_opener(HubRedirect())


def open_public(url, offset=0):
    check_url(url)
    headers = {"Accept-Encoding": "identity", "User-Agent": "SoundBench/model-manager"}
    if offset:
        headers["Range"] = f"bytes={offset}-"
    try:
        return client.open(Request(url, headers=headers), timeout=15)
    except HTTPError as exc:
        exc.close()
        raise ValueError(f"模型源返回 HTTP {exc.code}，请检查访问权限或使用离线安装") from None
    except (URLError, OSError, HTTPException):
        raise ValueError("无法连接公开模型源，请检查网络或使用离线安装") from None


def latest(slug):
    pkg = catalog.builtin(slug)
    try:
        with open_public(f"{catalog.HUB}/api/models/{pkg.repo}?blobs=true") as response:
            raw = response.read(MAX_METADATA + 1)
        if len(raw) <= MAX_METADATA:
            return catalog.from_hub(slug, json.loads(raw))
    except (HTTPException, OSError, UnicodeDecodeError, json.JSONDecodeError):
        pass
    raise ValueError("未收到完整的模型版本信息")


def receive(pkg, spec, path, check, progress):
    """Append only a matching range. A server that ignores Range restarts this file."""
    check()
    if path.is_symlink() or (path.exists() and (not path.is_file() or path.stat().st_nlink != 1)):
        raise ValueError("临时文件不允许链接")
    offset = path.stat().st_size if path.exists() else 0
    if offset > spec.size:
        raise ValueError("已下载文件超出清单大小")
    if offset == spec.size:
        return
    with open_public(pkg.url(spec), offset) as response:
        check()
        if response.status == 200:
            offset = 0
        elif (
            response.status != 206
            or response.headers.get("Content-Range") != f"bytes {offset}-{spec.size - 1}/{spec.size}"
        ):
            raise ValueError("断点与模型源返回的数据范围不符")
        length = response.headers.get("Content-Length")
        if (length is not None and length != str(spec.size - offset)) or response.headers.get(
            "Content-Encoding", "identity"
        ) != "identity":
            raise ValueError("下载大小或编码与模型清单不符")
        progress(offset)
        with path.open("ab" if offset else "wb") as fp:
            while offset < spec.size:
                check()
                try:
                    data = response.read(min(CHUNK, spec.size - offset))
                except (HTTPException, OSError):
                    data = b""
                if not data:
                    raise ValueError("下载中断，已保留断点，可手动重试")
                fp.write(data)
                offset += len(data)
                progress(offset)
