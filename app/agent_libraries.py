"""Explicitly pinned workspaces. File-based browsing never starts or mutates another Studio."""

import http.client
import json
import threading
from pathlib import Path

from .agent_keys import AccessDenied
from .config import PORT, instance_for, require_workspace
from .projects import Projects
from .records import (
    SCHEMA,
    directory,
    ident,
    key,
    numeric,
    read_json,
    safe_path,
    text,
    validate_record,
    write_json,
)

CURRENT = "current"


class Libraries:
    def __init__(self, db):
        self.db = db
        self.lock = threading.RLock()
        self.file = safe_path(directory(db.runtime, "agents"), "libraries.json")
        self.links = read_json(self.file) if self.file.exists() else {}
        self.cache = {}

    def snapshot(self):
        with self.lock:
            return [CURRENT, *self.links]

    def attach(self, label, path, port=None):
        label = text(label, 48)
        if not isinstance(path, str) or not Path(path).is_absolute():
            raise ValueError("请提供已初始化的工作区绝对路径")
        root = require_workspace(path)
        if port is not None:
            numeric(port, 1024, 65535, "本机工作台端口", True)
            if port == PORT:
                raise ValueError("请选择其他工作台")
        with self.lock:
            same = next((r for r in self.links.values() if r["path"] == str(root)), None)
            if same and same["label"] == label and same["port"] == port:
                self._root(same)
                return {k: same[k] for k in ("id", "label", "port")}
            if root == self.db.root or same or any(label == r["label"] for r in self.links.values()):
                raise ValueError("工作区或名称已登记")
            if len(self.links) >= 32:
                raise ValueError("最多登记 32 个其他工作区")
            rec = dict(
                id=key(),
                label=label,
                path=str(root),
                workspace=read_json(root / "workspace.json")["id"],
                port=port,
            )
            self._root(rec)
            if port:
                self._check_peer(rec)
            new = {**self.links, rec["id"]: rec}
            write_json(self.file, new)
            self.links = new
            return {k: rec[k] for k in ("id", "label", "port")}

    def detach(self, uid):
        with self.lock:
            if ident(uid) not in self.links:
                raise ValueError("未登记该工作区")
            new = {k: v for k, v in self.links.items() if k != uid}
            write_json(self.file, new)
            self.links = new
            self.cache.pop(uid, None)
            return dict(detached=uid)

    @staticmethod
    def _root(row):
        root = require_workspace(row["path"])
        if str(root) != row["path"] or read_json(root / "workspace.json")["id"] != row["workspace"]:
            raise ValueError("所登记的工作区已变更，请在本机检查")
        for folder in ("library", "projects"):
            if not safe_path(root, folder).is_dir():
                raise ValueError("工作区缺少素材库或项目")
        return root

    def describe(self, ids, *, local=False, studio=False):
        results = []
        with self.db.lock:
            local_projects = self.db.projects
        for uid in ids:
            if uid == CURRENT:
                results.append(
                    dict(
                        id=CURRENT,
                        label="当前工作区",
                        projects=local_projects,
                        writable=studio,
                        available=True,
                    )
                )
                continue
            link = self.links.get(uid)
            if not link:
                continue
            data = dict(id=uid, label=link["label"], writable=bool(studio and link["port"]))
            try:
                root = self._root(link)
                data.update(available=True, projects=list(Projects(root, [], readonly=True).records))
            except (OSError, ValueError, KeyError):
                data.update(available=False, writable=False, projects=[])
            if data["writable"]:
                try:
                    self._check_peer(link)
                except (OSError, ValueError, KeyError):
                    data["writable"] = False
            if local:
                data["port"] = link["port"]
            results.append(data)
        return results

    def allowed(self, grant, uid):
        return uid in grant["libraries"] and (uid == CURRENT or uid in self.links)

    def _pinned(self, grant, uid):
        if not isinstance(uid, str) or not self.allowed(grant, uid):
            raise AccessDenied()
        return self._root(self.links[uid]) if uid != CURRENT else self.db.root

    def _items(self, grant, uid):
        if uid == CURRENT:
            with self.db.lock:
                return self.db.items.copy()
        with self.lock:
            root = self._pinned(grant, uid)
            folder = safe_path(root, "library")
            version = (folder.stat().st_mtime_ns, (root / "projects").stat().st_mtime_ns)
            if uid not in self.cache or self.cache[uid][0] != version:
                registry = Projects(root, [], readonly=True)
                items = {}
                for file in folder.glob("*.json"):
                    item = read_json(file)
                    validate_record(item, file)
                    if item["schema"] != SCHEMA:
                        raise ValueError("工作区版本不兼容")
                    registry.resolve(item)
                    # Only flat original audio and public metadata. No reference or review files.
                    if not safe_path(folder, item["id"] + ".wav").is_file():
                        raise ValueError("素材原件缺失")
                    item.pop("peaks", None)
                    items[item["id"]] = item
                self.cache[uid] = (version, items)
            return self.cache[uid][1]

    def source(self, grant, uid, asset):
        try:
            root = self._pinned(grant, uid)
            item = self._items(grant, uid).get(ident(asset))
            if not item:
                raise ValueError("素材不存在")
            return item, safe_path(safe_path(root, "library"), asset + ".wav")
        except (OSError, KeyError) as exc:
            raise ValueError("素材库暂时不可用") from exc

    def search(self, grant, args, metadata):
        limit = numeric(args.get("limit", 10), 1, 30, "数量", True)
        offset = numeric(args.get("offset", 0), 0, 2147483647, "偏移", True)
        q = text(args.get("q", ""), 1024, False).casefold()
        selected = args.get("library")
        if selected is not None and (
            not isinstance(selected, str) or not self.allowed(grant, selected)
        ):
            raise AccessDenied()
        rows = []
        unavailable = []
        for uid in [selected] if selected else grant["libraries"]:
            if not self.allowed(grant, uid):
                continue
            try:
                items = self._items(grant, uid)
            except (OSError, KeyError, ValueError, TypeError):
                unavailable.append(uid)
                continue
            for item in items.values():
                if "project" in args and item["project"] != args["project"]:
                    continue
                if q and not any(
                    q in str(item.get(k, "")).casefold()
                    for k in (
                        "id",
                        "title",
                        "prompt",
                        "caption",
                        "project",
                        "sha256",
                        "seed",
                        "model",
                        "type",
                        "tags",
                    )
                ):
                    continue
                rows.append((uid, item))
        rows.sort(key=lambda r: (r[1]["created"], r[0], r[1]["id"]), reverse=True)
        records = len(rows)
        unique = {}
        for uid, item in rows:
            unique.setdefault(item["sha256"], (uid, item))
        if args.get("distinct"):
            rows = list(unique.values())
        return dict(
            total=len(rows),
            records=records,
            unique_audio=len(unique),
            unavailable=unavailable,
            limit=limit,
            offset=offset,
            items=[
                dict(
                    metadata(item, detail=bool(args.get("details"))),
                    library=uid,
                    project=item["project"],
                )
                for uid, item in rows[offset : offset + limit]
            ],
        )

    @staticmethod
    def _request(link, payload=None):
        root = Libraries._root(link)
        signature = instance_for(root)
        conn = http.client.HTTPConnection("127.0.0.1", link["port"], timeout=120 if payload else 4)
        try:
            headers = {
                "X-SoundBench": "1",
                "X-SoundBench-Instance": signature,
                "Content-Type": "application/json",
            }
            if payload:
                conn.request(
                    "POST",
                    "/api/agent-peer",
                    json.dumps(payload, ensure_ascii=False, allow_nan=False).encode(),
                    headers,
                )
            else:
                conn.request("GET", "/api/ping", headers=headers)
            response = conn.getresponse()
            if response.status not in (200, 400):
                raise ValueError("目标工作台或版本不匹配，请检查本机工作台状态")
            data = json.load(response)
            if response.status == 400:
                raise ValueError(data.get("error", "目标工作台请求失败"))
            return data
        except (OSError, http.client.HTTPException) as exc:
            raise ValueError("目标工作台未运行，请先在本机启动") from exc
        finally:
            conn.close()

    def _check_peer(self, link):
        data = self._request(link)
        if (
            data.get("app") != "SoundBench"
            or data.get("instance") != instance_for(Path(link["path"]))
            or not data.get("agent_peer")
        ):
            raise ValueError("请使用同一版本的本机工作台")

    def forward(self, api, token, grant, uid, name, args):
        if grant["scope"] != "studio":
            raise AccessDenied()
        root = self._pinned(grant, uid)
        link = self.links[uid]
        if not link["port"]:
            raise ValueError("此工作区仅接入了只读素材库")
        self._check_peer(link)
        # Never send the user's bearer credential or a client-supplied URL to another process.
        data = self._request(
            link,
            dict(
                name=name,
                arguments=args,
                client=grant["id"],
                expires=grant["expires"],
                max_pending=grant["max_pending"],
            ),
        )
        if "download_id" in data:
            folder = root
            for part in ("runtime", "agents", "downloads"):
                folder = safe_path(folder, part)
            file = safe_path(folder, ident(data["download_id"]) + ".part")
            return api.files.adopt(token, uid, file, data)
        return data
