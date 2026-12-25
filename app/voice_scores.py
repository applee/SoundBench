"""Local, relative cast comparison. Speaker vectors exist only in the scoring process."""

import hashlib
import io
import json
import sys
import wave
from pathlib import Path

import numpy as np

from .speech import RATE

METHOD = "qwen3-base-relative-v1"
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


def measure(source, checksum, embed):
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


def score(plan, files, embed):
    refs = plan["references"]
    vectors = {}
    for uid, ref in refs.items():
        vector, _, _ = measure(files["refs"][uid], ref["sha256"], embed)
        if vector is None:
            raise ValueError("基准样声无有效语音 · " + ref["name"])
        vectors[uid] = vector
    rows = []
    for item in plan["items"]:
        uid = item["id"]
        own = item["profile"]
        row = dict(id=uid, profile=own)
        if own not in refs:
            rows.append(dict(row, status="preset"))
            continue
        target, seconds, burst = measure(files["items"][uid], item["sha256"], embed)
        if target is None:
            rows.append(dict(row, status="quiet"))
            continue
        # The actor's other versions are never competitors.
        peers = {
            k: vectors[k]
            for k in plan["cast"]
            if refs[k]["name"].casefold() != refs[own]["name"].casefold()
        }
        rows.append(
            dict(row, early_burst=burst, **compare(target, {own: vectors[own], **peers}, own, seconds))
        )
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
