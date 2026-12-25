"""Local, relative cast comparison. Speaker vectors exist only in the scoring process."""

import hashlib
import io
import json
import math
import sys
import wave
from pathlib import Path

import numpy as np

from .speech import RATE

METHOD = "qwen3-base-relative-v1"
SEGMENT_METHOD = "qwen3-base-relative-cues-v2"
CODES = {"closest", "other", "short", "alone", "shared", "close", "drift", "preset", "quiet"}


def unit(vector):
    a = np.asarray(vector, dtype=np.float64).reshape(-1)
    norm = np.linalg.norm(a)
    if not a.size or not np.isfinite(norm) or norm < 1e-10:
        raise ValueError("无法提取有效声线特征")
    return a / norm


def compare(target, refs, own, active):
    """Report the best *other* character, not a probability or a pass/fail."""
    v = unit(target)
    bank = {uid: unit(a) for uid, a in refs.items()}

    def cosine(a, b):
        return float(np.clip(np.dot(a, b), -1, 1))

    scores = {uid: cosine(v, ref) for uid, ref in bank.items()}
    own_score = scores.pop(own)
    nearest = max(scores, key=scores.get, default=None)
    status = "alone"
    rival = gap = spacing = None
    if nearest:
        rival = scores[nearest]
        gap = own_score - rival
        spacing = 1 - cosine(bank[own], bank[nearest])
        # Relative to how far apart those two references are. These are heuristics
        # for listening order; no calibrated decision threshold is available.
        if any(cosine(bank[own], bank[uid]) >= 1 - 1e-8 for uid in scores):
            status = "shared"
        elif gap < 0:
            status = "other"
        elif gap <= spacing * 0.2:
            status = "close"
        elif own_score <= 0 or 1 - own_score > 1.6 * spacing:
            status = "drift"
        else:
            status = "closest"
    if active < 0.8:
        status = "short"
    return dict(
        status=status,
        nearest=nearest,
        score=own_score,
        other_score=rival,
        gap=gap,
        spacing=spacing,
        active_seconds=active,
    )


def windows(samples):
    if len(samples) <= 20 * RATE:
        return [samples]
    span = 6 * RATE
    return [samples[i : i + span] for i in (0, (len(samples) - span) // 2, len(samples) - span)]


def early_burst(x):
    """Flag a brief isolated sound before the phrase. Leave the audio untouched."""
    if len(x) < RATE // 2:
        return False
    frames = x[: min(len(x), RATE) // 240 * 240].reshape(-1, 240)
    rms = np.sqrt(np.mean(frames**2, axis=1))
    return bool(rms[:3].max() > 0.004 and rms[8:16].max() < 0.002 and rms[16:].max() > 0.02)


def read_audio(source, checksum):
    path = Path(source)
    if path.is_symlink():
        raise ValueError("评估不读取符号链接")
    raw = path.read_bytes()
    if hashlib.sha256(raw).hexdigest() != checksum:
        raise ValueError("评估过程中录音发生变化")
    with wave.open(io.BytesIO(raw), "rb") as w:
        if (w.getnchannels(), w.getframerate(), w.getsampwidth()) != (1, RATE, 2):
            raise ValueError("请使用 24 kHz 单声道 PCM16 录音")
        x = np.frombuffer(w.readframes(w.getnframes()), dtype="<i2").astype(np.float32) / 32768
        if x.size != w.getnframes():
            raise ValueError("录音不完整")
    return x


def measure(source, checksum, embed):
    return measure_audio(read_audio(source, checksum), embed)


def measure_audio(x, embed):
    vectors = []
    active = 0
    for part in windows(x):
        # Estimate non-silent duration without giving long pauses any weight.
        frames = part[: len(part) // 480 * 480].reshape(-1, 480)
        rms = np.sqrt(np.mean(frames**2, axis=1))
        count = int((rms > max(0.0001, float(rms.max(initial=0)) * 0.03)).sum())
        if count:
            active += count
            vectors.append(unit(embed(part)))
    return (unit(np.mean(vectors, axis=0)) if vectors else None, active / 50, early_burst(x))


def validate_result(row, item, cast):
    parts = row.get("segments", [])
    for span, part in zip(item.get("segments", []), parts, strict=True):
        if any(part[k] != span[k] for k in ("start_frame", "end_frame")):
            raise ValueError("分段评估不匹配")
    for value in [row, *parts]:
        if value["status"] not in CODES:
            raise ValueError("无效声线状态")
        if value["status"] in ("preset", "quiet"):
            continue
        for k in ("score", "gap", "spacing", "other_score", "active_seconds"):
            if value[k] is not None and not math.isfinite(value[k]):
                raise ValueError("无效声线分数")
        if value["nearest"] is not None and value["nearest"] not in cast:
            raise ValueError("对比角色缺失")


def needs_retry(row):
    """Skip uncertainty that extra seeds cannot resolve, e.g. missing peers."""
    return bool(
        row.get("early_burst")
        or row["status"] in ("other", "close", "drift", "quiet")
        or any(needs_retry(part) for part in row.get("segments", []))
    )


def spans(meta):
    cues = meta["segments"]
    if len(cues) < 2:
        return {}
    return dict(segments=[dict(start_frame=s["start_frame"], end_frame=s["end_frame"]) for s in cues])


def score_take(audio, item, bank, embed):
    own = item["profile"]

    def verdict(samples):
        target, seconds, burst = measure_audio(samples, embed)
        if target is None:
            return dict(status="quiet")
        return dict(early_burst=burst, **compare(target, bank, own, seconds))

    row = verdict(audio)
    if "segments" in item:
        row["segments"] = []
        last = 0
        for span in item["segments"]:
            start, end = span["start_frame"], span["end_frame"]
            if type(start) is not int or type(end) is not int or not last <= start < end <= len(audio):
                raise ValueError("分段评估范围无效")
            row["segments"].append(dict(start_frame=start, end_frame=end, **verdict(audio[start:end])))
            last = end
        if last != len(audio):
            raise ValueError("评估范围未覆盖句尾")
    return row


def reference_bank(refs, paths, embed):
    vectors = {}
    for uid, ref in refs.items():
        vector, _, _ = measure(paths[uid], ref["sha256"], embed)
        if vector is None:
            raise ValueError("基准样声无有效语音 · " + ref["name"])
        vectors[uid] = vector
    return vectors


def score(plan, files, embed):
    refs = plan["references"]
    vectors = reference_bank(refs, files["refs"], embed)
    rows = []
    for item in plan["items"]:
        uid = item["id"]
        own = item["profile"]
        row = dict(id=uid, profile=own)
        if own not in refs:
            rows.append(dict(row, status="preset"))
            continue
        peers = {
            k: vectors[k]
            for k in plan["cast"]
            if refs[k]["name"].casefold() != refs[own]["name"].casefold()
        }
        audio = read_audio(files["items"][uid], item["sha256"])
        rows.append(dict(row, **score_take(audio, item, {own: vectors[own], **peers}, embed)))
    return rows


def main():
    import mlx.core as mx

    from . import models

    data = json.load(sys.stdin)
    info = models.pin(data["model"])
    model = models.VOICE_CLONE.load(info["slot"])

    def embedding(part):
        result = model.extract_speaker_embedding(mx.array(part))
        return np.asarray(result, dtype=np.float32).copy()

    rows = score(data["plan"], data["files"], embedding)
    print(
        "SCORES " + json.dumps(dict(rows=rows, weights_sha256=info["weights_sha256"]), allow_nan=False),
        flush=True,
    )


if __name__ == "__main__":
    try:
        main()
    except (ValueError, RuntimeError, OSError, EOFError, wave.Error, AttributeError) as exc:
        print("SCORE_ERROR " + json.dumps(str(exc)), flush=True)
        sys.exit(1)
