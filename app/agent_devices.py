"""A host-opened, memory-only pairing window. The short code is for comparison, never redemption."""

import hmac
import re
import secrets
import threading
import time
from collections import deque

from .agent_keys import AccessDenied, device_label, fingerprint

ALPHABET = "BCDFGHJKLMNPQRSTVWXZ"


class PairBusy(ValueError):
    def __init__(self):
        super().__init__("配对请求过于频繁，请稍后重试")


class PairingWindow:
    def __init__(self):
        self.lock = threading.RLock()
        self.until = 0
        self.deadline = 0
        self.requests = {}
        self.attempts = deque()
        self.starts = []

    def _expire(self):
        if self.until and (self.until <= time.time() or self.deadline <= time.monotonic()):
            self.close()

    def status(self):
        with self.lock:
            self._expire()
            return dict(
                until=self.until,
                requests=[
                    dict(code=code, label=row["label"], expires=self.until, renew_id=row["renew_id"])
                    for code, row in self.requests.items()
                    if row["decision"] is None
                ],
            )

    def open(self):
        with self.lock:
            self._expire()
            if not self.until:
                self.until = int(time.time()) + 300
                self.deadline = time.monotonic() + 300
            return self.status()

    def close(self):
        with self.lock:
            self.until = 0
            self.requests.clear()
            self.attempts.clear()
            self.starts.clear()
            return dict(until=0, requests=[])

    def decide(self, code, proposal):
        with self.lock:
            self._expire()
            row = self.requests.get(code) if isinstance(code, str) else None
            if not row or row["decision"] is not None:
                raise ValueError("配对申请已失效或已处理")
            if proposal and (
                proposal.get("digest") != row["renew_digest"]
                or row["renew_id"] not in (None, proposal["id"])
            ):
                raise ValueError("请核对续期设备及其原有授权")
            if proposal and any(
                r["decision"] and r["decision"]["id"] == proposal["id"] for r in self.requests.values()
            ):
                raise ValueError("该设备尚有未领取的续期授权")
            row["decision"] = proposal
            return dict(code=code, state="approved" if proposal else "denied")

    def invalidate(self, uid):
        with self.lock:
            for row in self.requests.values():
                if row["renew_id"] == uid:
                    row["decision"] = False

    def request(self, data, source, api):
        """Only begin and poll are public. The IP comes from the gateway's TCP peer."""
        with self.lock:
            self._expire()
            if not self.until:
                raise AccessDenied()
            now = time.monotonic()
            while self.attempts and self.attempts[0][0] <= now - 10:
                self.attempts.popleft()
            if len(self.attempts) >= 180 or sum(peer == source for _, peer in self.attempts) >= 60:
                raise PairBusy()
            self.attempts.append((now, source))
            if not isinstance(data, dict):
                raise ValueError("请检查配对请求")
            if data.get("action") == "begin" and set(data) in (
                {"action", "label"},
                {"action", "label", "renew_token"},
            ):
                if "renew_token" in data:
                    target = api.keys.prove_renewal(data["renew_token"])
                else:
                    target = None, None
                return self._begin(device_label(data["label"]), source, *target)
            if data.get("action") == "poll" and set(data) == {"action", "secret"}:
                return self._poll(data["secret"], source, api)
            raise ValueError("未知的配对请求")

    def _begin(self, label, source, renew_id, renew_digest):
        if self.starts.count(source) >= 8 or len(self.starts) >= 24:
            raise PairBusy()
        self.starts.append(source)
        while True:
            symbols = "".join(secrets.choice(ALPHABET) for _ in range(8))
            code = f"{symbols[:4]}-{symbols[4:]}"
            if code not in self.requests:
                break
        secret = secrets.token_urlsafe(32)
        self.requests[code] = dict(
            label=label,
            digest=fingerprint(secret),
            source=source,
            decision=None,
            renew_id=renew_id,
            renew_digest=renew_digest,
        )
        return dict(code=code, secret=secret, expires=self.until)

    def _poll(self, secret, source, api):
        if not isinstance(secret, str) or not re.fullmatch(r"[A-Za-z0-9_-]{43}", secret):
            raise AccessDenied()
        digest = fingerprint(secret)
        for code, row in self.requests.items():
            if source == row["source"] and hmac.compare_digest(row["digest"], digest):
                decision = row["decision"]
                if decision is None:
                    return dict(state="waiting")
                del self.requests[code]
                if not decision:
                    return dict(state="denied")
                # Failure to retire old downloads must not strand a rotated device.
                if "digest" in decision:
                    api.files.purge(decision["id"])
                    self.invalidate(decision["id"])
                grant = api.keys.activate(decision)
                return dict(state="approved", token=grant["token"])
        raise AccessDenied()
