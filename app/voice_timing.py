"""Sample-accurate dialogue splices. Only detected quiet intervals may be shortened."""

import wave
from io import BytesIO

import numpy as np

from .dsp import MAX_SECONDS
from .records import numeric
from .speech import RATE

TICK = RATE // 1000
BLOCK = 10 * TICK
GUARD = 50 * TICK


def pauses(x):
    """10 ms windows and conservative absolute AND relative thresholds. Keep both edges."""
    if len(x) < 2 * GUARD + BLOCK:
        return []
    frames = x[: len(x) // BLOCK * BLOCK].astype(np.float64).reshape(-1, BLOCK)
    peak = np.abs(frames).max(axis=1)
    if peak.max() < 100:
        return []
    rms = np.sqrt(np.mean(frames**2, axis=1))
    quiet = (peak <= min(80, peak.max() * 0.01)) & (rms <= min(30, rms.max() * 0.01))
    bounds = np.flatnonzero(np.diff(np.r_[False, quiet, False])).reshape(-1, 2)
    options = []
    for a, b in bounds:
        start, end = int(a) * BLOCK, int(b) * BLOCK
        if end - start < 2 * GUARD + 2 * BLOCK:
            continue
        options.append(
            dict(
                index=len(options),
                start_frame=start,
                end_frame=end,
                duration_ms=(end - start) // TICK,
                max_ms=(end - start - 2 * GUARD) // TICK,
            )
        )
    return options


def inspect(x):
    indices = np.arange(min(256, len(x))) * len(x) // min(256, len(x))
    peaks = np.maximum.reduceat(np.abs(x.astype(float)), indices) / 32768
    return dict(frames=len(x), peaks=np.round(peaks, 5).tolist(), pauses=pauses(x))


def shorten(x, edits):
    if not isinstance(edits, list) or len(edits) > 32:
        raise ValueError("每段最多调整 32 处停顿")
    if not edits:
        return x, []
    options = pauses(x)
    patches = {}
    for part in edits:
        if not isinstance(part, dict) or set(part) != {"index", "remove_ms"}:
            raise ValueError("请按检测到的停顿编号和缩短毫秒数编辑")
        i = numeric(part["index"], 0, len(options) - 1, "停顿编号", True)
        if i in patches:
            raise ValueError("同一停顿不能重复编辑")
        opt = options[i]
        ms = numeric(part["remove_ms"], 1, opt["max_ms"], "缩短停顿", True)
        n = ms * TICK
        # Look near the middle for a low-energy join. Never cross the protected edges.
        lo = opt["start_frame"] + GUARD
        hi = opt["end_frame"] - GUARD - n
        mid = (lo + hi) // 2
        window = np.arange(max(lo, mid - BLOCK), min(hi, mid + BLOCK) + 1)
        left = x[window - 1].astype(int)
        right = x[window + n].astype(int)
        cost = 4 * np.abs(left - right) + np.abs(left) + np.abs(right)
        start = int(window[cost.argmin()])
        patches[i] = dict(index=i, remove_ms=ms, start_frame=start, frames=n)
    cursor = 0
    output = []
    cuts = [patches[i] for i in sorted(patches)]
    for c in cuts:
        output.append(x[cursor : c["start_frame"]])
        cursor = c["start_frame"] + c["frames"]
    return np.concatenate([*output, x[cursor:]]), cuts


def clip(pcm, cue):
    return pcm[cue["start_frame"] : cue["end_frame"]]


def encode(pcm):
    raw = BytesIO()
    with wave.open(raw, "wb") as f:
        f.setparams((1, 2, RATE, 0, "NONE", "not compressed"))
        f.writeframes(pcm.astype("<i2", copy=False).tobytes())
    return raw.getvalue()


def join(lines, beats):
    frames = 0
    chunks = []
    cues = []
    for (source, x), b in zip(lines, beats, strict=True):
        end = frames + len(x)
        if end > RATE * MAX_SECONDS:
            raise ValueError("重组后的台词过长")
        cues.append(dict(source, start_frame=frames, end_frame=end))
        chunks.append(x)
        gap = b["pause_ms"] * TICK
        if gap:
            chunks.append(np.zeros(gap, dtype="<i2"))
        frames = end + gap
    return np.concatenate(chunks), cues
