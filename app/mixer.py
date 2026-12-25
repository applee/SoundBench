"""Render declarative, bounded layer recipes. No scripts or file paths in recipes."""

from __future__ import annotations

import math
from fractions import Fraction

import numpy as np
from scipy import signal

from . import dsp, spatial
from .records import digest, ident, numeric

MAX_LENGTH = 120
RATE = 48000


def only(row, names):
    if not isinstance(row, dict) or set(row) - set(names.split()):
        raise ValueError("合成配方包含未知字段")


def flag(row, field):
    v = row.get(field, False)
    if type(v) is not bool:
        raise ValueError(f"{field} 应为布尔值")
    return v


def value(row, field, low, high, default):
    return numeric(row.get(field, default), low, high, field)


def clean_layer(db, project, row, duration, rate):
    if not isinstance(row, dict):
        raise ValueError("图层需为对象")
    kind = row.get("kind", "sample")
    variants = {
        "sample": "id start speed slope low high match group pan_end width phase wrap window_ms",
        "air": "seed low high tilt",
        "body": "freq drop half edge",
        "line": "freq drop decay damping",
    }
    if not isinstance(kind, str) or kind not in variants:
        raise ValueError("不支持的图层")
    only(row, "kind at length gain_db pan mute solo fade_in fade_out " + variants[kind])
    at = value(row, "at", 0, MAX_LENGTH, 0)
    layer = dict(
        kind=kind,
        at=at,
        pan=value(row, "pan", -1, 1, 0),
        gain_db=value(row, "gain_db", -96, 24, 0),
        mute=flag(row, "mute"),
        solo=flag(row, "solo"),
        fade_in=value(row, "fade_in", 0, 120000, 0),
        fade_out=value(row, "fade_out", 0, 120000, 0),
    )
    length = duration - at if duration else 0.35
    if kind == "sample":
        item = db.get(ident(row.get("id")))
        if project not in (item["project"], *item["projects"]) and item["project"]:
            raise ValueError("请先把原料关联到合成项目")
        start = value(row, "start", 0, item["duration"], 0)
        speed = value(row, "speed", 0.1, 5, 1)
        length = (item["duration"] - start) / speed
        layer.update(
            id=item["id"],
            start=start,
            speed=speed,
            slope=value(row, "slope", -25, 25, 0),
            match=flag(row, "match"),
        )
        if start >= item["duration"]:
            raise ValueError("原声起点已超出范围")
        if layer["match"] and item["duration"] > 30:
            raise ValueError("短窗电平匹配只适用于 30 秒以内的原声")
    if kind in ("sample", "air"):
        low = value(row, "low", 0, 22000, 120 if kind == "air" else 0)
        high = value(row, "high", 0, 96000, 8000 if kind == "air" else 0)
        nyquist = (item["sample_rate"] if kind == "sample" else rate) * 0.47
        if (kind == "air" and not (low and high)) or low >= min(high or nyquist, nyquist):
            raise ValueError("频段上限应高于下限，请检查采样率")
        layer.update(low=low, high=high)
        if kind == "air":
            layer.update(
                seed=numeric(row.get("seed", 0), 0, 2**32 - 1, "种子", True),
                tilt=value(row, "tilt", 0.01, 20, 1),
            )
    if kind in ("body", "line"):
        layer.update(freq=value(row, "freq", 10, 10000, 160), drop=value(row, "drop", -1, 20, 0.2))
        if kind == "body":
            layer.update(
                half=value(row, "half", 0.0001, 15, 0.035), edge=value(row, "edge", 0, 5, 0.25)
            )
        else:
            layer.update(
                decay=value(row, "decay", 0.0001, 20, 0.1), damping=value(row, "damping", 0, 10, 0.1)
            )
    layer["length"] = value(row, "length", 1 / rate, MAX_LENGTH, length)
    if layer.get("match") and not (layer["low"] and layer["high"]):
        raise ValueError("短窗电平匹配需要设置频段")
    if kind == "sample":
        if "group" in row:
            layer.update(
                group=numeric(row["group"], 0, 7, "子混音", True),
                width=value(row, "width", 0, 3, 0.84),
                pan_end=value(row, "pan_end", -1, 1, layer["pan"]),
            )
            if layer["high"] >= 24000 or layer["length"] > 15 or layer["slope"] or layer["match"]:
                raise ValueError("移动声像层参数无效")
        if "window_ms" in row:
            layer["window_ms"] = value(row, "window_ms", 1, 100, 12)
        if "wrap" in row:
            layer.update(
                wrap=value(row, "wrap", 0.002, min(layer["length"], 5), 0.02),
                phase=value(row, "phase", 0, 1, 0),
            )
            if (
                "group" in row
                or layer["high"] >= item["sample_rate"] / 2
                or not (layer["low"] and layer["high"])
                or layer["slope"]
                or layer["match"]
            ):
                raise ValueError("循环纹理层需要正确的频段与固定速度")
    return layer


def _pair(value_, ranges):
    if not isinstance(value_, list) or len(value_) != len(ranges):
        raise ValueError("效果参数无效")
    return [numeric(v, *r, "效果参数") for v, r in zip(value_, ranges, strict=True)]


def clean_bus(raw):
    only(raw, "room drive energy play_db fall rise soften mono")
    room = raw.get("room", [])
    if not isinstance(room, list) or len(room) > 16:
        raise ValueError("反射参数无效")
    out = dict(
        room=[_pair(v, [(0.03, 500), (-100, 6), (-1, 1)]) for v in room],
        drive=value(raw, "drive", 0.001, 20, 1),
        energy=value(raw, "energy", 0.000001, 1e6, 1),
        play_db=value(raw, "play_db", -96, 24, 0),
    )
    for n in ("fall", "soften", "rise"):
        if n in raw:
            out[n] = _pair(
                raw[n],
                [(-10, 10), (-10, 10), (0.0001, 120)]
                if n == "rise"
                else [(0.00001, 120), (0.00001, 120)],
            )
    if flag(raw, "mono"):
        out["mono"] = True
    return out


def prepare(db, project, raw):
    only(raw, "layers duration rate channels normalize gain_db bus groups loop_peak")
    rows = raw.get("layers")
    if not isinstance(rows, list) or not 1 <= len(rows) <= 32:
        raise ValueError("合成需要 1 至 32 个图层")
    rate = numeric(raw.get("rate", RATE), 24000, RATE, "采样率", True)
    if rate not in (24000, 44100, RATE):
        raise ValueError("选择 24、44.1 或 48 kHz")
    duration = value(raw, "duration", 0, MAX_LENGTH, 0)
    layers = [clean_layer(db, project, row, duration, rate) for row in rows]
    groups = spatial.groups(raw.get("groups", []))
    if any(layer.get("group", -1) >= len(groups) for layer in layers):
        raise ValueError("未找到图层所属的子混音")

    def stop(layer):
        n = layer["at"] + layer["length"]
        if "group" in layer:
            group = groups[layer["group"]]
            if group.get("envelope") == "attack":
                return min(n, group["at"] + sum(group["split"]))
        return n

    total = max(stop(layer) for layer in layers)
    if not duration:
        duration = total
    if duration > MAX_LENGTH or round(total * rate) > round(duration * rate):
        raise ValueError("图层超出总时长，请缩短图层或将总时长设为自动")
    out = dict(
        layers=layers,
        duration=duration,
        rate=rate,
        channels=numeric(raw.get("channels", 2), 1, 2, "声道", True),
        normalize=flag(raw, "normalize"),
        gain_db=value(raw, "gain_db", -48, 24, 0),
    )
    if groups:
        if rate != RATE:
            raise ValueError("移动声像子混音需要 48 kHz")
        out["groups"] = groups
    if "loop_peak" in raw:
        out["loop_peak"] = value(raw, "loop_peak", 0.001, 1, 0.83)
    if "bus" in raw:
        if rate != RATE or not 0.012 <= duration <= 15:
            raise ValueError("拟音母线需要 48 kHz、0.012 至 15 秒的音频")
        out["bus"] = clean_bus(raw["bus"])
    if sum(r["length"] for r in layers) > 480:
        raise ValueError("图层累计时长过长")
    if any((r.get("match") or r["kind"] != "sample") and duration > 30 for r in layers):
        raise ValueError("合成音色或短窗匹配限 30 秒内使用")
    return out


def ramp(t):
    return 0.5 - 0.5 * np.cos(np.pi * np.clip(t, 0, 1))


def _band(x, low, high, rate):
    if not (low or high):
        return x
    high = min(high, rate * 0.47)
    if low and high:
        kind, cut = "bandpass", [low, high]
    else:
        kind, cut = ("highpass", low) if low else ("lowpass", high)
    coeff = signal.butter(3, cut, btype=kind, fs=rate, output="sos")
    if x.shape[-1] < 24:
        raise ValueError("滤波需要至少 24 个采样帧")
    return signal.sosfiltfilt(coeff, x)


def _pan(p):
    return [np.sqrt(1 - p), np.sqrt(1 + p)]


def _synth(row, t, rate):
    kind = row["kind"]
    tau = np.maximum(0.0, t - row["at"])
    if kind == "air":
        noise = np.random.default_rng(row["seed"]).standard_normal(len(t))
        edge = np.clip(tau / row["length"], 0, 1) ** row["tilt"]
        return _band(noise, row["low"], row["high"], rate) * (np.sin(np.pi * edge) ** 2)
    tau0 = 0.021 if kind == "body" else 0.027
    phase = 2 * np.pi * row["freq"] * (tau + row["drop"] * tau0 * (1 - np.exp(-tau / tau0)))
    if kind == "body":
        y = np.sin(phase) + row["edge"] * np.sin(phase * 2.07 + 0.11) + 0.12 * np.sin(3.12 * phase)
        return y * np.exp2(-tau / row["half"]) * ramp(tau / 0.0035)
    y = np.zeros_like(t)
    for k in range(1, 17):
        w = np.sin(k * 0.357 * np.pi) * np.sin(k * 0.237 * np.pi) / k**0.75
        angle = k * phase * np.sqrt(1 + k * k * 0.00063)
        y += w * np.cos(angle + 0.22 * k) * np.exp(-tau * (1 + row["damping"] * (k - 1)) / row["decay"])
    return y * ramp(tau / 0.0014)


def _shape(x, row, t):
    elapsed = t - row["at"]
    if row["fade_in"]:
        x *= ramp(elapsed / (row["fade_in"] * 0.001))
    if row["fade_out"]:
        x *= ramp((row["length"] - elapsed) / (row["fade_out"] * 0.001))
    x[(elapsed < 0) | (elapsed > row["length"])] = 0


def _foley(row, t, rate, path):
    if row["kind"] == "sample":
        src, pcm = dsp._read(path)
        raw = _band(pcm.astype(np.float64).mean(axis=1), row["low"], row["high"], src)
        u = np.clip(t - row["at"], 0, row["length"])
        pos = row["start"] + row["speed"] * u + 0.5 * row["slope"] * u * u
        y = np.interp(pos * src, np.arange(len(raw)), raw, left=0.0, right=0.0)
    else:
        y = _synth(row, t, rate)
    _shape(y, row, t)
    # Compare short transients by their strongest 12 ms, independent of silence.
    width = min(len(y), round(row.get("window_ms", 12) * 0.001 * rate))
    blocks = y[: len(y) // width * width].reshape(-1, width)
    peak = np.sqrt(np.max(np.mean(blocks**2, axis=1)))
    if peak <= 1e-12:
        raise ValueError("匹配窗口内没有可用声音")
    return np.outer(y / peak * 10 ** (row["gain_db"] / 20), _pan(row["pan"]))


def _place(out, rate, row, path):
    src, x = dsp._read(path)
    first = round(row["start"] * src)
    at = round(row["at"] * rate)
    length = min(round(row["length"] * rate), len(out) - at)
    if first >= len(x) or length < 1:
        raise ValueError("选区为空")
    # A bounded rational ratio prevents pathological resampler kernels.
    if row["slope"]:
        t = np.arange(length) / rate
        pos = first + (t * row["speed"] + 0.5 * row["slope"] * t * t) * src
        indices = np.arange(len(x))
        x = np.column_stack([np.interp(pos, indices, v, left=0, right=0) for v in x.T])
    else:
        speed = Fraction(rate / (src * row["speed"])).limit_denominator(1000)
        x = x[first : first + math.ceil(length * speed.denominator / speed.numerator)]
        if speed != 1:
            x = signal.resample_poly(x, speed.numerator, speed.denominator, axis=0)
        x = x[:length]
    if row["low"] or row["high"]:
        if row["low"] >= rate * 0.47:
            raise ValueError("音频频段超过输出采样率")
        x = _band(x.T, row["low"], row["high"], rate).T
    for k, v in (("fade_in", x), ("fade_out", x[::-1])):
        n = min(len(v), round(row[k] * rate / 1000))
        if n:
            v[:n] *= np.linspace(0.0, 1.0, n)[:, None]
    out[at : at + len(x)] += x * np.array(_pan(row["pan"])) * 10 ** (row["gain_db"] / 20)


def _master(x, t, bus):
    if "fall" in bus:
        start, span = bus["fall"]
        x *= (1 - ramp((t - start) / span))[:, None]
    if "rise" in bus:
        level, extra, span = bus["rise"]
        x *= (level + extra * ramp(t / span))[:, None]
    if "soften" in bus:
        attack, release = bus["soften"]
        rms = signal.fftconvolve((x**2).mean(axis=1), np.hanning(1321) / 660.0, mode="same")
        env = np.sqrt(np.maximum(1e-10, rms))
        x /= np.maximum(env, env.max() * 0.041)[:, None] ** 0.82
        x *= (ramp(t / attack) * ramp((attack + release - t) / release) ** 1.45)[:, None]
    mono = bus.get("mono")
    dry = _band(
        x.mean(axis=1, keepdims=True).T if mono else x.T,
        72 if mono else 39,
        10400 if mono else 17000,
        RATE,
    ).T
    y = dry.copy()
    for ms, db, pan in [] if mono else bus["room"]:
        n = round(ms * 0.001 * RATE)
        y[n:] += dry[:-n] * 10 ** (db / 20) * np.array(_pan(pan))
    y = np.tanh(y * bus["drive"]) / bus["drive"]
    y *= (
        ramp(t / (0.004 if mono else 0.001))[:, None]
        * ramp((t[-1] - t) / (0.023 if mono else 0.021))[:, None]
    )
    if mono:
        y = np.repeat(y, 2, axis=1) / np.sqrt(2.0)
    weighted = signal.lfilter(
        [1.53512485958697, -2.69169618940638, 1.19839281085285],
        [1.0, -1.69065929318241, 0.73248077421585],
        y,
        axis=0,
    )
    weighted = signal.lfilter(
        [1.0, -2.0, 1.0], [1.0, -1.99004745483398, 0.99007225036621], weighted, axis=0
    )
    measured = np.sum(weighted * weighted)
    if measured <= 1e-14:
        raise ValueError("母线没有有效声音")
    return y * np.sqrt(bus["energy"] / measured) / 10 ** (bus["play_db"] / 20) * (32767.0 / 32768.0)


def render(db, project, recipe, dest):
    clean = prepare(db, project, recipe)
    sr = clean["rate"]
    frames = round(clean["duration"] * sr)
    rows = clean["layers"]
    hashes = {}
    paths = {}
    for row in rows:
        if "id" in row and row["id"] not in paths:
            asset = row["id"]
            paths[asset] = db.source(asset)
            hashes[asset] = digest(paths[asset])
            if hashes[asset] != db.get(asset)["sha256"]:
                raise ValueError("原声摘要不匹配，请检查素材")
    solo = any(r["solo"] and not r["mute"] for r in rows)
    active = [r for r in rows if not r["mute"] and (not solo or r["solo"])]
    if not active:
        raise ValueError("至少启用一个图层")
    t = None
    out = np.zeros((frames, 2), np.float64)
    for i, g in enumerate(clean.get("groups", [])):
        spatial.group_mix(out, active, paths, g, i)
    for row in active:
        if "group" in row:
            continue
        if "wrap" in row:
            spatial.periodic(out, sr, row, paths[row["id"]])
            continue
        if row.get("match") or row["kind"] != "sample":
            if t is None:
                t = np.arange(frames) / sr
            out += _foley(row, t, sr, paths.get(row.get("id")))
        else:
            _place(out, sr, row, paths[row["id"]])
    if "bus" in clean:
        out = _master(out, t if t is not None else np.arange(frames) / sr, clean["bus"])
    if "loop_peak" in clean:
        out -= out.mean(axis=0)
        if np.max(abs(out)):
            out *= clean["loop_peak"] / np.max(abs(out)) * (32767 / 32768)
    if clean["channels"] == 1:
        out = out.mean(axis=1, keepdims=True)
        if clean.get("bus", {}).get("mono"):
            out *= np.sqrt(2.0)
    peak = float(np.max(np.abs(out)))
    if clean["normalize"] and peak:
        out *= 10 ** (-1 / 20) / peak
    out *= 10 ** (clean["gain_db"] / 20)
    reduction = dsp._save(db.root, dest, sr, out)
    stats = dict(reduction_db=reduction, **dsp._stats(sr, out, thumbnail=True))
    return dict(recipe=clean, inputs=hashes, stats=stats, sha256=digest(dest))
