"""Stereo motion layers, short submixes and periodic textures for game sound design."""

from __future__ import annotations

from fractions import Fraction

import numpy as np
from scipy import signal

from . import dsp
from .records import numeric

RATE = 48000


def groups(raw):
    if not isinstance(raw, list) or len(raw) > 8:
        raise ValueError("最多八个子混音")
    result = []
    for g in raw:
        if not isinstance(g, dict) or set(g) - set(
            "duration at drive room level trim envelope split".split()
        ):
            raise ValueError("子混音参数未知")
        row = dict(
            duration=numeric(g.get("duration"), 0.016, 15, "子混音长度"),
            at=numeric(g.get("at", 0), 0, 120, "位置"),
            drive=numeric(g.get("drive", 0.3), 0.001, 10, "饱和度"),
            room=numeric(g.get("room", 0), 0, 3, "反射"),
            level=numeric(g.get("level", -12), -96, 24, "电平"),
            trim=numeric(g.get("trim", 0), -96, 24, "微调"),
        )
        if "split" in g:
            window = g["split"]
            if (
                not isinstance(window, list)
                or len(window) != 2
                or g.get("envelope") not in ("attack", "tail")
            ):
                raise ValueError("分离包络无效")
            row.update(
                envelope=g["envelope"], split=[numeric(t, 0.0001, 15, "分离时间") for t in window]
            )
        result.append(row)
    return result


def _rms(x):
    width = min(576, len(x))
    prefix = np.cumsum(np.r_[0.0, np.mean(x * x, axis=1)])
    peak = np.sqrt((prefix[width:] - prefix[:-width]).max() / width)
    if peak < 1.0e-10:
        raise ValueError("图层或总线为空，请检查原料位置与包络")
    return peak


def _band(x, low, high):
    for freq, mode in ((low, "highpass"), (high, "lowpass")):
        if freq:
            coeff = signal.butter(2, freq, mode, fs=RATE, output="sos")
            x = signal.sosfilt(coeff, x, axis=0)
    return x


def _move(x, position):
    bass = _band(x.mean(axis=1, keepdims=True), 0, 130)
    balance = np.broadcast_to(np.asarray(position), (len(x),))[:, None] * np.array([[-1.0, 1.0]])
    return x + (x - bass) * (np.sqrt(1 + balance) - 1)


def _part(path, layer):
    sr, a = dsp._read(path)
    # Preserve ties at half a frame in imported millisecond edit sheets.
    start = round(sr * round(layer["start"] * 1000, 9) / 1000)
    n = round(RATE * layer["length"])
    speed = sr * layer["speed"]
    ratio = Fraction(RATE / speed).limit_denominator(1600)
    tail = start + round((n + 4) * speed / RATE) + 60
    if start >= len(a):
        raise ValueError("原料起点无效")
    y = signal.resample_poly(a[start:tail].astype(float), ratio.numerator, ratio.denominator, axis=0)[
        :n
    ]
    y = _band(y, layer["low"], layer["high"])
    mid = y.mean(axis=1, keepdims=True)
    y = _move(mid + (y - mid) * layer["width"], np.linspace(layer["pan"], layer["pan_end"], len(y)))
    ms = np.arange(len(y)) / 48.0
    up = ms / layer["fade_in"] if layer["fade_in"] else np.ones(len(y))
    down = (ms[-1] - ms) / layer["fade_out"] if layer["fade_out"] else np.ones(len(y))
    y *= np.sin(np.clip(np.minimum(up, down), 0, 1) * np.pi / 2)[:, None] ** 2
    return y * (10 ** (layer["gain_db"] / 20) / _rms(y))


def group_mix(out, active, paths, meta, index):
    layers = [layer for layer in active if layer.get("group") == index]
    if not layers:
        return
    n = round(RATE * meta["duration"])
    offset = round(meta["at"] * RATE)
    dry = np.zeros((n, 2))
    for layer in layers:
        at = round(layer["at"] * RATE) - offset
        if at < 0 or at >= n:
            raise ValueError("图层起点不在子混音区间内")
        samples = _part(paths[layer["id"]], layer)
        dry[at : at + len(samples)] += samples[: n - at]
    dry = _band(dry, 39, 17700)
    drive = meta["drive"] / _rms(dry)
    wet = np.tanh(dry * drive) / drive
    reflections = _band(wet, 310, 6300)
    for ms, level, pan in (
        (18, 0.50, 0.71),
        (26, 0.39, -0.72),
        (36, 0.30, 0),
        (51, 0.2, 0.59),
        (69, 0.13, -0.6),
    ):
        delay = round(48 * ms)
        wet[delay:] += _move(reflections, pan)[:-delay] * (meta["room"] * level)
    t = np.arange(n) / 48.0
    wet *= np.interp(t, [0, 0.30, n / 48 - 14, n / 48 - 0.03], [0, 1, 1, 0])[:, None]
    wet *= 10 ** (meta["level"] / 20) / _rms(wet)
    wet *= 10 ** (meta["trim"] / 20)
    pcm = np.rint(wet * 32767.0)
    if "split" in meta:
        begin, length = meta["split"]
        fade = 0.5 - 0.5 * np.cos(np.pi * np.clip((np.arange(n) / RATE - begin) / length, 0, 1))
        tail = np.rint(pcm * fade[:, None])
        pcm = tail if meta["envelope"] == "tail" else pcm - tail
    count = min(len(out) - offset, n)
    if count > 0:
        out[offset : offset + count] += pcm[:count] / 32768


def periodic(out, rate, layer, path):
    sr, raw = dsp._read(path)
    coeff = signal.butter(3, [layer["low"], layer["high"]], btype="bandpass", fs=sr, output="sos")
    if len(raw) < 24:
        raise ValueError("原料太短，无法创建循环层")
    mono = signal.sosfiltfilt(coeff, raw.astype(float).mean(axis=1))
    n = round(rate * layer["length"])
    margin = round(rate * layer["wrap"])
    pos = (np.arange(n + margin) / rate * layer["speed"] + layer["start"]) * sr
    if pos[-1] >= len(mono):
        raise ValueError("原料不足以覆盖循环和交叉淡化，请缩短时长")
    x = np.interp(pos, np.arange(len(mono)), mono)
    t = np.arange(margin) / (margin - 1)
    phase = 0.5 * np.pi * (0.5 - 0.5 * np.cos(np.pi * t))
    x[:margin] = x[n:] * np.cos(phase) + x[:margin] * np.sin(phase)
    x = np.roll(x[:n], round(n * layer["phase"]))
    if x.std() < 1e-12:
        raise ValueError("此循环层没有有效声音")
    x = 5 * np.tanh((x - x.mean()) / (5 * x.std()))
    for field, view in (("fade_in", x), ("fade_out", x[::-1])):
        m = min(len(x), round(layer[field] * rate / 1000))
        if m:
            view[:m] *= np.linspace(0.0, 1.0, m)
    at = round(rate * layer["at"])
    pan = layer["pan"]
    out[at : at + n] += 10 ** (layer["gain_db"] / 20) * np.outer(
        x[: len(out) - at], [np.sqrt(1 - pan), np.sqrt(1 + pan)]
    )
