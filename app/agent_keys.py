"""Local administration only. Bearer credentials stay outside portable project history."""

import hashlib
import hmac
import json
import os
import re
import secrets
import tempfile
import time
from dataclasses import dataclass
from pathlib import Path

from .records import directory, ident, key, now, numeric, read_json, safe_path, text


class AccessDenied(ValueError):
    def __init__(self):
        super().__init__("访问凭据无效、已过期或权限不足")


def fingerprint(token):
    return hashlib.sha256(token.encode("ascii")).hexdigest()


@dataclass(frozen=True)
class PeerGrant:
    """Only the internal local-workstation dispatcher can construct a delegated grant."""

    client: str
    expires: int
    max_pending: int


class Keyring:
    def __init__(self, db):
        self.db = db
        self.file = safe_path(directory(db.runtime, "agents"), "keys.json")
        self.records = read_json(self.file) if self.file.exists() else {}
        if not isinstance(self.records, dict):
            raise ValueError("智能体密钥配置无效")

    def _replace(self, records):
        with tempfile.NamedTemporaryFile(
            mode="w", encoding="utf8", delete=False, dir=self.file.parent
        ) as fp:
            tmp = Path(fp.name)
            try:
                json.dump(records, fp, ensure_ascii=False, allow_nan=False)
                fp.flush()
                os.fsync(fp.fileno())
                os.replace(tmp, self.file)
            finally:
                tmp.unlink(missing_ok=True)
        self.records = records

    def _describe(self, row):
        return dict(
            id=row["id"],
            label=row["label"],
            scope=row["scope"],
            created=row["created"],
            expires=row["expires"],
            max_pending=row["max_pending"],
            libraries=row.get("libraries", []),
            projects=list(self.db.projects)
            if row["scope"] == "studio"
            else [
                self.db.registry.by_id[p]
                for p in row["project_ids"]
                if p and p in self.db.registry.by_id
            ],
        )

    def listing(self):
        with self.db.lock:
            return [self._describe(row) for row in self.records.values()]

    def issue(self, label, projects, *, scope="read", hours=24, max_pending=4, libraries=()):
        if scope not in ("read", "generate", "studio"):
            raise ValueError("未知权限")
        numeric(hours, 1, 24 * 365, "有效小时", True)
        numeric(max_pending, 1, 8, "并发排队上限", True)
        label = text(label, 48)
        with self.db.lock:
            if (
                not isinstance(projects, list)
                or (not projects and not (scope == "studio" or (libraries and scope == "read")))
                or len(projects) > 32
                or (scope == "studio" and projects)
                or not all(isinstance(p, str) and p in self.db.registry.records for p in projects)
            ):
                raise ValueError("请指定已存在的具名项目")
            if len(self.records) >= 128:
                raise ValueError("请先撤销不再使用的密钥")
            uid = key()
            token = f"sb_{uid}_{secrets.token_urlsafe(32)}"
            row = dict(
                id=uid,
                label=label,
                scope=scope,
                created=now(),
                max_pending=max_pending,
                expires=int(time.time()) + hours * 3600,
                digest=fingerprint(token),
                libraries=list(libraries),
                project_ids=[self.db.registry.pid(p) for p in dict.fromkeys(projects)],
            )
            self._replace({**self.records, uid: row})
            return dict(self._describe(row), token=token)

    def revoke(self, uid):
        with self.db.lock:
            if ident(uid) not in self.records:
                raise ValueError("找不到该密钥")
            self._replace({k: v for k, v in self.records.items() if k != uid})
            return dict(revoked=uid)

    def authenticate(self, token):
        if isinstance(token, PeerGrant):
            if token.expires <= time.time():
                raise AccessDenied()
            with self.db.lock:
                return dict(
                    id=ident(token.client),
                    scope="studio",
                    projects=self.db.projects,
                    libraries=[],
                    expires=token.expires,
                    max_pending=numeric(token.max_pending, 1, 8, "配额", True),
                )
        if not isinstance(token, str) or not re.fullmatch(r"sb_[a-f0-9]{20}_[A-Za-z0-9_-]{43}", token):
            raise AccessDenied()
        with self.db.lock:
            row = self.records.get(token[3:23])
            if (
                not row
                or not hmac.compare_digest(row["digest"], fingerprint(token))
                or row["expires"] <= time.time()
                or row["scope"] not in ("read", "generate", "studio")
            ):
                raise AccessDenied()
            return self._describe(row)
