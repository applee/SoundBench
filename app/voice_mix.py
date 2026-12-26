"""Short, aligned in-context auditions. The library dry take is always immutable."""

import math
import wave
from fractions import Fraction
from io import BytesIO

import numpy as np
from scipy.signal import resample_poly

from . import dsp, speech_output
from .production import as_record, folder, publish, seal, subdirs, unseal
from .records import SCHEMA, category, digest, ident, key, numeric, safe_path, text

RATE = 48000
MS = RATE // 1000
BLOCK = 20 * MS
MODES = ("mix", "direct", "dry", "bed", "mono")
DIR = "voice-mixes"


def _mode(name):
    if name not in MODES:
        raise ValueError("试听模式无效")
    return name


def _voice(db, project, uid):
    item = db.get(ident(uid))
    if item["project"] != project or item["type"] not in ("voice", "narration"):
        raise ValueError("请选择原项目中的配音")
    speech_output.validate(item)
    return item


def _plan(db, data):
    if set(data) - {"id", "project", "name", "voice_at_ms", "tail_ms", "voice_db", "duck_db", "layers"}:
        raise ValueError("配音混音字段无效")
    project = category(data.get("project", ""))
    item = _voice(db, project, data.get("id"))
    offset = numeric(data.get("voice_at_ms", 300), 0, 10000, "人声起点", True)
    tail = numeric(data.get("tail_ms", 700), 0, 10000, "尾声长度", True)
    total = (offset + tail) * MS + round(item["duration"] * RATE)
    if total > 30 * RATE:
        raise ValueError("战场试听含前后留白最长 30 秒，请使用较短的台词")
    layers = data.get("layers")
    if not isinstance(layers, list) or not 1 <= len(layers) <= 6:
        raise ValueError("请添加 1 至 6 条配乐或音效")
    rows = []
    sources = {item["id"]: item}
    for layer in layers:
        if not isinstance(layer, dict) or set(layer) - {"id", "role", "gain_db", "at_ms", "start_ms"}:
            raise ValueError("背景轨道字段无效")
        sound = db.get(ident(layer.get("id")))
        if "speech" in sound or (
            sound["project"] and project not in (sound["project"], *sound["projects"])
        ):
            raise ValueError("请选择本项目或公共库的配乐、音效")
        role = layer.get("role")
        if role not in ("effect", "music"):
            raise ValueError("背景类型应为配乐或音效")
        at = numeric(layer.get("at_ms", 0), 0, (total - 1) // MS, "轨道起点", True)
        start = numeric(
            layer.get("start_ms", 0), 0, math.ceil(sound["duration"] * 1000) - 1, "素材入点", True
        )
        gain = numeric(layer.get("gain_db", -12 if role == "music" else -3), -48, 12, "轨道增益")
        sources[sound["id"]] = sound
        rows.append(dict(id=sound["id"], role=role, gain_db=gain, at_ms=at, start_ms=start))
    recipe = dict(
        id=item["id"],
        project=project,
        name=text(data.get("name", "战场试听"), 80),
        voice_at_ms=offset,
        tail_ms=tail,
        voice_db=numeric(data.get("voice_db", 0), -24, 12, "人声增益"),
        duck_db=numeric(data.get("duck_db", 6), 0, 24, "人声期间压低背景"),
        layers=rows,
    )
    return recipe, sources, total


def _stereo(path, item, start, frames):
    start /= 1000
    end = min(item["duration"], start + frames / RATE)
    rate, x = dsp._read(path, start, end)
    if rate != RATE:
        ratio = Fraction(RATE, rate).limit_denominator(4096)
        x = resample_poly(x, ratio.numerator, ratio.denominator, axis=0)
    # Mono broadcasts equally to both sides on the stereo timeline.
    return x[:frames]


def _amp(db):
    return 10 ** (db / 20)


def _blocks(x):
    # Mean square in each window. Do not cancel out-of-phase channels.
    frames = len(x)
    starts = np.arange(0, frames, BLOCK)
    return np.add.reduceat((x * x).mean(axis=1), starts) / np.minimum(BLOCK, frames - starts)


def _envelope(voice, power, amount):
    active = power >= max(1e-8, power.max() * 0.001)
    if not active.any():
        raise ValueError("未检测到足够响亮的人声，请检查配音和增益")
    # A short look-ahead and a longer release keep attacks clear and avoid pumping.
    intensity = active.astype(float)
    for k in range(1, min(len(active), 9)):
        if k < 3:
            intensity[:-k] = np.maximum(intensity[:-k], active[k:] * (1 - k / 3))
        intensity[k:] = np.maximum(intensity[k:], active[:-k] * (1 - k / 9))
    starts = np.arange(len(intensity)) * BLOCK
    gain = np.interp(np.arange(len(voice)), starts, _amp(-amount * intensity)).astype(np.float32)
    return active, gain[:, None]


def _stats(voice, back, active):
    energy = _blocks(back)[active]
    signal = voice[active]
    if energy.mean() < 1e-10:
        return None, 0.0
    return (
        round(10 * math.log10(signal.mean() / energy.mean()), 2),
        round(100 * float((energy > signal).mean()), 1),
    )


def _render(db, data):
    recipe, inputs, total = _plan(db, data)
    paths = {}
    for uid, item in inputs.items():
        path = db.source(uid)
        if digest(path) != item["sha256"]:
            raise ValueError("试听来源音频已改变")
        paths[uid] = path
    voice = np.zeros((total, 2), np.float32)
    back = np.zeros_like(voice)
    uid = recipe["id"]
    start = recipe["voice_at_ms"] * MS
    x = _stereo(paths[uid], inputs[uid], 0, total - start)
    voice[start : start + len(x)] = x * _amp(recipe["voice_db"])
    for row in recipe["layers"]:
        uid = row["id"]
        at = row["at_ms"] * MS
        x = _stereo(paths[uid], inputs[uid], row["start_ms"], total - at)
        # Only fade cut boundaries. Preserve weapon transients at original starts.
        n = min(5 * MS, len(x) // 2)
        if n:
            if row["start_ms"]:
                x[:n] *= np.linspace(0, 1, n)[:, None]
            x[-n:] *= np.linspace(1, 0, n)[:, None]
        back[at : at + len(x)] += x * _amp(row["gain_db"])
    if np.abs(back).max() < 1e-6:
        raise ValueError("所选时间段没有可听背景，请调整轨道入点")
    power = _blocks(voice)
    active, gain = _envelope(voice, power, recipe["duck_db"])
    ducked = back * gain
    direct = voice + back
    mix = voice + ducked
    tracks = dict(dry=voice, bed=back, direct=direct, mix=mix, mono=mix.mean(axis=1, keepdims=True))
    peak = max(float(np.abs(a).max()) for a in tracks.values())
    scale = min(1.0, _amp(-1) / peak)
    before, above = _stats(power, back, active)
    after, remaining = _stats(power, ducked, active)
    stats = dict(
        duration_ms=round(total / MS),
        frames=total,
        rate=RATE,
        active_windows=int(active.sum()),
        attenuation_db=abs(round(-20 * math.log10(scale), 3)),
        direct_margin_db=before,
        mix_margin_db=after,
        direct_louder_pct=above,
        mix_louder_pct=remaining,
        peaks_db={
            k: round(20 * math.log10(max(1e-8, float(np.abs(a).max()) * scale)), 3)
            for k, a in tracks.items()
        },
    )
    return recipe, {k: v["sha256"] for k, v in inputs.items()}, stats, tracks, scale


def _encode(track, scale):
    buf = BytesIO()
    with wave.open(buf, "wb") as f:
        f.setparams((track.shape[1], 2, RATE, 0, "NONE", "not compressed"))
        f.writeframes(np.rint(track * (32768 * scale)).astype("<i2").tobytes())
    return buf.getvalue()


def preview(db, data, mode="mix"):
    _mode(mode)
    with db.render_lock:
        _, _, _, tracks, scale = _render(db, data)
        return _encode(tracks[mode], scale)


def save(db, data):
    with db.render_lock:
        recipe, inputs, stats, tracks, scale = _render(db, data)
        project = recipe["project"]
        root = folder(db, project, DIR, write=True)
        version = key()
        files = {}
        with publish(root, version) as dest:
            for mode in MODES:
                path = dest / (mode + ".wav")
                path.write_bytes(_encode(tracks[mode], scale))
                files[mode] = digest(path)
            rec = as_record(
                dict(
                    version=version,
                    project_id=db.registry.pid(project),
                    recipe=recipe,
                    inputs=inputs,
                    stats=stats,
                    files=files,
                )
            )
            seal(dest / "mix.json", rec)
        return rec


def _record(db, project, path):
    rec = unseal(safe_path(path, "mix.json"))
    if (
        rec["version"] != ident(path.name)
        or rec["schema"] != SCHEMA
        or rec["project_id"] != db.registry.pid(project)
        or rec["recipe"]["project"] != project
        or set(rec["files"]) != set(MODES)
    ):
        raise ValueError("配音混音清单与项目不符")
    return rec


def history(db, project, uid=None):
    project = category(project)
    if uid is not None:
        _voice(db, project, uid)
    records = (_record(db, project, p) for p in subdirs(folder(db, project, DIR)))
    return sorted(
        (v for v in records if uid is None or v["recipe"]["id"] == uid),
        key=lambda v: v["created"],
        reverse=True,
    )


def _audio(path, rec, mode):
    audio = safe_path(path, _mode(mode) + ".wav")
    if not audio.is_file() or digest(audio) != rec["files"][mode]:
        raise ValueError("试听音频有缺失或已损坏")
    return audio


def media(db, project, version, mode="mix"):
    project = category(project)
    path = safe_path(folder(db, project, DIR), ident(version))
    if not path.is_dir():
        raise ValueError("当前项目没有此混音")
    return _audio(path, _record(db, project, path), mode)


def verify(db):
    errors = []
    count = 0
    for project in db.registry.by_id.values():
        try:
            for path in subdirs(folder(db, project, DIR)):
                rec = _record(db, project, path)
                recipe = rec["recipe"]
                _voice(db, project, recipe["id"])
                ids = {recipe["id"], *(row["id"] for row in recipe["layers"])}
                if rec["inputs"] != {uid: db.get(ident(uid))["sha256"] for uid in ids} or any(
                    digest(db.source(uid)) != checksum for uid, checksum in rec["inputs"].items()
                ):
                    raise ValueError("混音源文件与记录不符")
                for mode in MODES:
                    _audio(path, rec, mode)
                count += 1
        except (KeyError, ValueError, TypeError, AttributeError, OSError) as exc:
            errors.append(f"{project} 配音混音异常 · {exc}")
    return errors, count
