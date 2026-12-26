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

from .records import directory, ident, key, now, numeric, read_json, safe_path, text, write_json


class AccessDenied(ValueError):
    def __init__(self):
        super().__init__("访问凭据无效、已过期或权限不足")


def device_label(value):
    name = text(value, 48)
    if not name.isprintable():
        raise ValueError("设备名包含无效字符")
    return name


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
        self.saved_at = 0
        self.activity = {}
        self._load_activity()

    def _load_activity(self):
        # Keep optional, non-authoritative statistics separate from the credential file.
        try:
            path = safe_path(self.file.parent, "activity.json")
            rows = read_json(path) if path.is_file() else {}
        except (OSError, ValueError, RecursionError):
            return
        if not isinstance(rows, dict):
            return
        for uid in self.records:
            row = rows.get(uid)
            if not isinstance(row, dict):
                continue
            count, seen, action = row.get("calls"), row.get("last_seen"), row.get("last_action", "")
            if (
                type(count) is int
                and count >= 0
                and type(seen) is int
                and seen >= 0
                and isinstance(action, str)
                and re.fullmatch(r"(?:soundbench_[a-z_]{1,48})?", action)
            ):
                self.activity[uid] = dict(calls=count, last_seen=seen, last_action=action)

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
            devices = []
            for uid, row in self.records.items():
                history = self.activity.get(uid, {})
                devices.append(
                    dict(
                        self._describe(row),
                        paused=row.get("paused", False),
                        last_seen=history.get("last_seen", 0),
                        last_action=history.get("last_action", ""),
                        calls=history.get("calls", 0),
                    )
                )
            return devices

    def _save_activity(self):
        try:
            write_json(safe_path(self.file.parent, "activity.json"), self.activity)
            self.saved_at = time.monotonic()
        except (OSError, ValueError):
            # Statistics must never turn a successful production request into an error.
            pass

    def observe(self, token, name=None):
        """Only the local dispatcher reports successful, validated tool names."""
        with self.db.lock:
            uid = self.authenticate(token)["id"]
            row = self.activity.setdefault(uid, dict(calls=0))
            row["last_seen"] = int(time.time())
            if name is not None:
                row["last_action"] = name
                row["calls"] += 1
                # A large file may need thousands of chunk reads in quick succession.
                if name != "soundbench_read_chunk" or time.monotonic() - self.saved_at >= 10:
                    self._save_activity()

    def issue(self, label, projects, **options):
        return self.activate(self.prepare(label, projects, **options))

    def prepare(self, label, projects, *, scope="read", hours=24, max_pending=4, libraries=()):
        """Freeze project and workspace IDs at host approval, without issuing a secret yet."""
        if scope not in ("read", "generate", "studio"):
            raise ValueError("未知权限")
        numeric(hours, 1, 24 * 365, "有效小时", True)
        numeric(max_pending, 1, 8, "并发排队上限", True)
        label = device_label(label)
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
            return dict(
                id=key(),
                label=label,
                scope=scope,
                max_pending=max_pending,
                hours=hours,
                libraries=list(libraries),
                project_ids=[self.db.registry.pid(p) for p in dict.fromkeys(projects)],
            )

    def _existing(self, uid):
        row = self.records.get(ident(uid))
        if not row:
            raise ValueError("找不到该设备")
        return row

    def update(self, uid, *, label=None, paused=None):
        with self.db.lock:
            row = self._existing(uid).copy()
            if paused is not None:
                row["paused"] = paused
            else:
                row["label"] = device_label(label)
            self._replace({**self.records, uid: row})
            return dict(id=uid, label=row["label"], paused=row.get("paused", False))

    def renewal(self, uid, hours):
        with self.db.lock:
            row = self._existing(uid)
            if row.get("paused"):
                raise ValueError("请先恢复此设备")
            numeric(hours, 1, 24 * 365, "有效小时", True)
            return dict(id=uid, digest=row["digest"], hours=hours)

    def activate(self, proposal):
        """Only the polling client takes delivery. An abandoned renewal changes nothing."""
        uid = proposal["id"]
        with self.db.lock:
            if "digest" in proposal:
                current = self.records.get(uid)
                if not current or current.get("paused") or current["digest"] != proposal["digest"]:
                    raise AccessDenied()
                # Stable identity keeps owned jobs, retry history, scopes and quotas.
                row = current.copy()
            else:
                if uid in self.records or len(self.records) >= 128:
                    raise ValueError("无法添加设备，请检查已有设备")
                row = dict(proposal, created=now())
                row.pop("hours")
            token = f"sb_{uid}_{secrets.token_urlsafe(32)}"
            row.update(expires=int(time.time()) + proposal["hours"] * 3600, digest=fingerprint(token))
            self._replace({**self.records, uid: row})
            return dict(self._describe(row), token=token)

    def revoke(self, uid):
        with self.db.lock:
            if ident(uid) not in self.records:
                raise ValueError("找不到该密钥")
            self._replace({k: v for k, v in self.records.items() if k != uid})
            if self.activity.pop(uid, None) is not None:
                self._save_activity()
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
        with self.db.lock:
            return self._describe(self._credential(token))

    def prove_renewal(self, token):
        """An expired but unrevoked device can only ask the host to renew itself."""
        row = self._credential(token, renew=True)
        return row["id"], row["digest"]

    def _credential(self, token, *, renew=False):
        if not isinstance(token, str) or not re.fullmatch(r"sb_[a-f0-9]{20}_[A-Za-z0-9_-]{43}", token):
            raise AccessDenied()
        with self.db.lock:
            row = self.records.get(token[3:23])
            if (
                not row
                or row.get("paused")
                or not hmac.compare_digest(row["digest"], fingerprint(token))
                or (not renew and row["expires"] <= time.time())
                or row["scope"] not in ("read", "generate", "studio")
            ):
                raise AccessDenied()
            return row
