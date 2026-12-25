"""Frame-accurate music cues and repeatable, gapless PCM exports."""

from __future__ import annotations

import math
import tempfile
from pathlib import Path

import numpy as np

from . import dsp
from .production import as_record, folder, publish, resolve, seal, subdirs, unseal
from .records import digest, directory, ident, key, numeric, safe_path, text

PARTS = ("intro", "loop", "outro")
METERS = {"2/4": 2, "3/4": 3, "4/4": 4, "6/8": 3, "free": None}


def layout(item, settings):
    if not isinstance(settings, dict) or set(settings) - {
        "start",
        "end",
        "crossfade_ms",
        "gain_db",
        "bpm",
        "meter",
        "notes",
        "grid",
    }:
        raise ValueError("音乐参数无效")
    rate = item["sample_rate"]
    duration = item["duration"]
    header = item.get("music", {})
    s = round(numeric(settings.get("start", 0), 0, duration, "循环起点") * rate)
    e = round(numeric(settings.get("end", duration), 0, duration, "循环终点") * rate)
    total = round(duration * rate)
    if e - s < rate * 0.05:
        raise ValueError("循环至少需要 50 毫秒")
    ms = numeric(settings.get("crossfade_ms", 0), 0, 5000, "交叉淡化毫秒数")
    n = round(ms * rate / 1000)
    if n == 1 or n * 2 >= e - s:
        raise ValueError("交叉淡化至少两帧，且必须短于循环的一半，或设为 0")
    config = dict(
        start=s / rate,
        end=e / rate,
        crossfade_ms=1000 * n / rate,
        gain_db=numeric(settings.get("gain_db", 0), -48, 12, "增益"),
        meter=settings.get("meter", header.get("meter", "4/4")),
        grid=numeric(settings.get("grid", 0), 0, duration, "第一拍"),
        notes=text(settings.get("notes", ""), 1000, False),
    )
    if not isinstance(config["meter"], str) or config["meter"] not in METERS:
        raise ValueError("拍号无效")
    bpm = settings.get("bpm", header.get("bpm"))
    # Null persists an intentional choice to clear the generated tempo.
    config["bpm"] = None if bpm is None else numeric(bpm, 30, 240, "BPM")
    method = "cut" if not n else "pre" if s >= n else "post" if total - e >= n else "overlap"
    length = e - s - (n if method == "overlap" else 0)
    bar = METERS[config["meter"]]
    bars = round(length * bpm / (rate * 60 * bar), 6) if bpm and bar else None
    return dict(
        settings=config,
        method=method,
        rate=rate,
        channels=item["channels"],
        first=s,
        last=e,
        blend_frames=n,
        loop_frames=length,
        total=total,
        bars=bars,
        lengths=dict(intro=s, loop=length, outro=total - e),
    )


def blend(a, b):
    """Correlated material uses complementary raised-cosine weights."""
    if len(a) < 2:
        return a.copy()
    w = (0.5 - 0.5 * np.cos(np.linspace(0, np.pi, len(a))))[:, None]
    return a * (1 - w) + b * w


def sections(x, plan):
    s, e, n = plan["first"], plan["last"], plan["blend_frames"]
    method = plan["method"]
    head = x[:s]
    body = x[s:e]
    tail = x[e:]
    # Use real handles outside the loop when available. Preserve period and
    # cross the opposite exit (or entrance) back onto the original recording.
    if method == "pre":
        body[-n:] = blend(body[-n:], head[-n:])
        m = min(len(tail), n)
        if m:
            tail[:m] = blend(body[:m], tail[:m])
    elif method == "post":
        body[:n] = blend(tail[:n], body[:n])
        m = min(len(head), n)
        if m:
            head[-m:] = blend(head[-m:], body[-m:]) if m > 1 else body[-1:]
    elif method == "overlap":
        # With no usable handles, make one shared overlap and expose the
        # shortened duration. Do not count the duplicated n frames twice.
        body[-n:] = blend(body[-n:], body[:n])
        body = body[n:]
        if len(head):
            m = len(head)
            head[:] = blend(head, x[s + n - m : s + n]) if m > 1 else x[s + n - 1 : s + n]
        if len(tail):
            tail[:] = blend(body[: len(tail)], tail)
    boost = 10 ** (plan["settings"]["gain_db"] / 20)
    peak = max(float(x.max()), -float(x.min()))
    reduction = max(1.0, peak * boost)
    if boost != reduction:
        x *= boost / reduction
    plan["reduction_db"] = round(20 * math.log10(reduction), 4)
    plan["seam_step"] = round(float(np.max(np.abs(body[0] - body[-1]))), 7)
    return {k: v for k, v in zip(PARTS, (head, body, tail), strict=True) if len(v)}


class Music:
    def __init__(self, db):
        self.db = db

    def root(self, asset, project, write=False):
        fn = directory if write else safe_path
        return fn(folder(self.db, project, "music", write=write), ident(asset))

    def plan(self, data):
        asset, project = resolve(self.db, data)
        item = self.db.get(asset)
        return dict(
            id=asset,
            project=project,
            project_id=self.db.registry.pid(project),
            source={
                "sha256": item["sha256"],
                "title": item["title"],
                **{
                    k: item[k]
                    for k in (
                        "model",
                        "revision",
                        "weights_sha256",
                        "seed",
                        "batch",
                        "prompt",
                        "caption",
                        "music",
                    )
                    if k in item
                },
            },
            **layout(item, data.get("settings", {})),
        )

    def _read(self, p, asset, project):
        rec = unseal(p)
        if (
            rec["id"] != asset
            or rec["project_id"] != self.db.registry.pid(project)
            or rec["project"] != project
            or rec["source"]["sha256"] != self.db.get(asset)["sha256"]
        ):
            raise ValueError("音乐清单与原件不符")
        return rec

    def history(self, asset, project):
        with self.db.lock:
            asset, project = resolve(self.db, dict(id=asset, project=project))
            return self._history(asset, project)

    def _history(self, asset, project):
        # Detached projects retain their history and remain verifiable. Access
        # from the UI still requires a current link checked by history/file.
        base = self.root(asset, project)
        path = safe_path(base, "cue.json")
        cue = self._read(path, asset, project) if path.exists() else {}
        records = []
        for d in subdirs(safe_path(base, "exports")):
            rec = self._read(d / "manifest.json", asset, project)
            if (
                rec["version"] != ident(d.name)
                or "loop" not in rec["parts"]
                or set(rec["parts"]) - set(PARTS)
            ):
                raise ValueError("音乐分段目录无效")
            records.append({**rec, "path": str(d)})
        records.sort(key=lambda r: r["created"], reverse=True)
        latest = cue or (records[0] if records else {})
        return dict(
            id=asset,
            project=project,
            settings=latest.get("settings"),
            token=cue.get("token", ""),
            exports=records,
        )

    def save(self, data):
        with self.db.lock:
            plan = self.plan(data)
            base = self.root(plan["id"], plan["project"], True)
            dest = safe_path(base, "cue.json")
            current = self._read(dest, plan["id"], plan["project"]) if dest.exists() else {}
            if "expected" in data and data["expected"] != current.get("token", ""):
                raise ValueError("音乐标记已更新，请刷新后重试")
            rec = as_record(dict(**plan, token=key()))
            seal(dest, rec)
            self.db.touch()
            return rec

    def _render(self, data):
        plan = self.plan(data)
        src = self.db.source(plan["id"])
        if digest(src) != plan["source"]["sha256"]:
            raise ValueError("音乐原声摘要异常")
        rate, x = dsp._read(src)
        if rate != plan["rate"] or len(x) != plan["total"] or x.shape[1] != plan["channels"]:
            raise ValueError("原声格式与记录不符")
        return plan, sections(x, plan)

    def preview(self, data):
        with self.db.render_lock, tempfile.TemporaryDirectory(dir=self.db.runtime) as temp:
            plan, parts = self._render(data)
            part = data.get("part", "loop")
            if part == "seam":
                body = parts["loop"]
                n = min(2 * plan["rate"], len(body) // 2)
                sound = np.concatenate((body[-n:], body[:n]))
            elif part == "full":
                sound = np.concatenate(list(parts.values()))
            elif part in PARTS and part in parts:
                sound = parts[part]
            else:
                raise ValueError("所选分段为空")
            dest = Path(temp) / "preview.wav"
            dsp._save(self.db.root, dest, plan["rate"], sound)
            return dest.read_bytes()

    def export(self, data):
        with self.db.render_lock:
            plan, parts = self._render(data)
            with self.db.lock:
                asset, project = resolve(self.db, data)
                version = key()
                plan["source"]["rights"] = self.db.detail(asset, project).get("rights", "")
                root = directory(self.root(asset, project, True), "exports")
                with publish(root, version) as stage:
                    outputs = {}
                    for part, x in parts.items():
                        p = stage / (part + ".wav")
                        dsp._save(self.db.root, p, plan["rate"], x)
                        outputs[part] = dict(
                            filename=p.name,
                            frames=len(x),
                            sha256=digest(p),
                            **dsp._stats(plan["rate"], x, thumbnail=False),
                        )
                    rec = as_record(dict(**plan, version=version, parts=outputs))
                    seal(stage / "manifest.json", rec)
                self.db.touch()
                return {**rec, "path": str(root / version)}

    def file(self, asset, project, version, part):
        asset, project = resolve(self.db, dict(id=asset, project=project))
        return self._file(asset, project, version, part)

    def _file(self, asset, project, version, part):
        d = safe_path(safe_path(self.root(asset, project), "exports"), ident(version))
        if not d.is_dir() or part not in PARTS:
            raise ValueError("音乐分段不存在")
        r = self._read(d / "manifest.json", asset, project)
        if r["version"] != version or part not in r["parts"]:
            raise ValueError("音乐版本不符")
        p = safe_path(d, part + ".wav")
        if not p.is_file() or digest(p) != r["parts"][part]["sha256"]:
            raise ValueError("音乐分段摘要异常")
        return p

    def verify(self):
        errors = []
        for project in self.db.registry.by_id.values():
            try:
                for d in subdirs(folder(self.db, project, "music")):
                    h = self._history(d.name, project)
                    for rec in h["exports"]:
                        for name in rec["parts"]:
                            self._file(d.name, project, rec["version"], name)
            except (OSError, ValueError, KeyError, TypeError, AttributeError) as exc:
                errors.append(f"音乐记录异常 {project} · {exc}")
        return errors
