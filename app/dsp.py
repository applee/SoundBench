"""Local WAV editing. Times are seconds except the two fades, in milliseconds."""

from __future__ import annotations

import math
import os
import struct
import tempfile
import wave
from pathlib import Path

import numpy as np

MAX_BYTES = 128 * 1024**2
MAX_SECONDS = 380
MAX_SAMPLES = 38_000_000
BINS = 240


def _header(f):
    """Bound all reads and allocations before decoding untrusted RIFF input."""
    size = os.fstat(f.fileno()).st_size
    if size > MAX_BYTES:
        raise ValueError("WAV 文件不能超过 128 MiB")
    header = f.read(12)
    if header[:4] != b"RIFF" or header[8:] != b"WAVE":
        raise ValueError("请选择未压缩的 WAV 文件")
    end = struct.unpack_from("<I", header, 4)[0] + 8
    if end > size:
        raise ValueError("WAV 文件不完整")
    fmt = None
    for _ in range(4096):
        if f.tell() + 8 > end:
            break
        tag, length = struct.unpack("<4sI", f.read(8))
        offset = f.tell()
        if offset + length > end:
            raise ValueError("WAV 数据块不完整")
        if tag == b"fmt ":
            fmt = f.read(min(40, length))
        elif tag == b"data":
            if not fmt or len(fmt) < 16 or length == 0:
                raise ValueError("缺少 WAV 格式信息或音频数据")
            kind, channels, rate, _, align, bits = struct.unpack_from("<HHIIHH", fmt)
            if kind == 0xFFFE:  # WAVE_FORMAT_EXTENSIBLE, PCM or IEEE float GUID.
                if len(fmt) < 40 or fmt[28:40] != bytes.fromhex("00001000800000aa00389b71"):
                    raise ValueError("不支持此 WAV 扩展格式")
                kind = struct.unpack_from("<I", fmt, 24)[0]
            if bits not in {1: (8, 16, 24, 32), 3: (32, 64)}.get(kind, ()):
                raise ValueError("支持 8/16/24/32 位 PCM 或 32/64 位浮点 WAV")
            if channels not in (1, 2) or not 8000 <= rate <= 192000:
                raise ValueError("请选择 8–192 kHz 的单声道或双声道 WAV")
            if align != channels * (bits // 8) or length % align:
                raise ValueError("WAV 采样帧长度不正确")
            frames = length // align
            if frames > MAX_SECONDS * rate:
                raise ValueError(f"音频不能超过 {MAX_SECONDS} 秒")
            if frames * channels > MAX_SAMPLES:
                raise ValueError("采样点过多，请先降低采样率或缩短音频")
            return kind, bits, rate, channels, frames
        f.seek(offset + length + length % 2)
    raise ValueError("没有找到有效的 WAV 音频数据")


def _read(path: Path, start=0, end=None):
    with Path(path).open("rb") as f:
        kind, bits, rate, channels, frames = _header(f)
        if end is None:
            end = frames / rate
        if not 0 <= start < end <= frames / rate or round(end * rate) <= round(start * rate):
            raise ValueError("波形区间无效")
        first = round(start * rate)
        f.seek(first * channels * (bits // 8), 1)
        frames = round(end * rate) - first
        count = frames * channels
        if bits == 24:
            raw = np.fromfile(f, dtype="u1", count=3 * count)
            if raw.size != 3 * count:
                raise ValueError("WAV 采样数据不完整")
            # Sign-extend by padding the least significant byte, then scale as int32.
            wide = np.zeros((count, 4), np.uint8)
            wide[:, 1:] = raw.reshape(-1, 3)
            values = wide.view("<i4").reshape(-1)
            bits = 32
        else:
            dtype = "u1" if bits == 8 else ("<f" if kind == 3 else "<i") + str(bits // 8)
            values = np.fromfile(f, dtype=dtype, count=count)
        if values.size != count:
            raise ValueError("WAV 采样数据不完整")
        if kind == 3 and (not np.isfinite(values).all() or values.max() > 1e8 or values.min() < -1e8):
            raise ValueError("WAV 中有无效的浮点采样")
        x = values.astype(np.float32).reshape(frames, channels)
        if bits == 8:
            x -= 128
        if kind == 1:
            x /= float(1 << (bits - 1))
        return rate, x


def waveform(path, bins=2048, start=0, end=None):
    """Read only the requested window, keeping the catalogue thumbnail small."""
    if type(bins) is not int or not 16 <= bins <= 16384:
        raise ValueError("波形分辨率无效")
    rate, x = _read(path, start, end)
    amp = np.abs(x).max(axis=1)
    idx = np.arange(bins) * len(x) // bins
    peaks = np.minimum(1, np.maximum.reduceat(amp, idx))
    return dict(rate=rate, first=round(start * rate), frames=len(x), peaks=peaks.round(5).tolist())


def _stats(rate, x, *, thumbnail):
    amp = np.abs(x).max(axis=1)
    peak = float(amp.max())
    stats = dict(
        duration=len(x) / rate,
        sample_rate=rate,
        channels=x.shape[1],
        peak_db=round(20 * math.log10(max(peak, 1e-6)), 3),
    )
    if thumbnail:
        idx = np.arange(BINS) * len(x) // BINS
        # Repeated indices also handle clips shorter than 240 sample frames.
        stats["peaks"] = np.minimum(1, np.maximum.reduceat(amp, idx)).tolist()
    return stats


def analyze(path: Path) -> dict:
    """Return duration, sample_rate, channels, peak_db and 240 absolute peaks."""
    return _stats(*_read(path), thumbnail=True)


def _save(source, dest, rate, x):
    dest = Path(dest)
    if dest.resolve() == Path(source).resolve():
        raise ValueError("请选择与原始音频不同的输出路径")
    if not np.isfinite(x).all():
        raise ValueError("处理后的波形包含无效值")
    peak = float(np.max(np.abs(x)))
    # A single scale factor preserves dynamics. Exact -1.0 can be encoded in signed PCM.
    reduction = max(1.0, peak)
    x *= 32768 / reduction
    np.rint(x, out=x)
    pcm = np.clip(x, -32768, 32767, out=x).astype("<i2", order="C")
    dest.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=dest.parent, suffix=".part", delete=False) as f:
        temp = Path(f.name)
        try:
            with wave.open(f, "wb") as writer:
                writer.setparams((x.shape[1], 2, rate, 0, "NONE", "not compressed"))
                writer.writeframes(memoryview(pcm).cast("B"))
            f.flush()
            temp.replace(dest)
        finally:
            temp.unlink(missing_ok=True)
    x[:] = pcm
    x /= 32768
    return round(20 * math.log10(reduction), 4)


def import_wav(source: Path, dest: Path) -> dict:
    """Convert a supported WAV to local PCM16, preserving sample rate and channels."""
    rate, x = _read(source)
    _save(source, dest, rate, x)
    return _stats(rate, x, thumbnail=True)


def _num(settings, name, default, low, high):
    value = settings.get(name, default)
    if type(value) not in (int, float) or not low <= value <= high:
        raise ValueError(f"{name} 应为 {low:g} 至 {high:g} 之间的数字")
    return float(value)


def _option(settings, name, default, allowed):
    value = settings.get(name)
    if value is None or value == "original" or (type(value) is int and value == 0):
        return default
    if type(value) is not int or value not in allowed:
        raise ValueError(f"无效的 {name} 参数")
    return value


def render(source: Path, dest: Path, settings: dict) -> dict:
    """Render a new copy. Fade times clamp to the selection and may overlap."""
    if not isinstance(settings, dict):
        raise ValueError("请提供有效的剪辑设置")
    rate, x = _read(source)
    duration = len(x) / rate
    start = _num(settings, "start", 0, 0, duration)
    end = _num(settings, "end", duration, 0, duration + 0.0005)
    first, last = round(start * rate), min(len(x), round(end * rate))
    if first >= last:
        raise ValueError("选区为空，请将结束点放在开始点之后")
    channels = _option(settings, "channels", x.shape[1], (1, 2))
    target = _option(settings, "rate", rate, (44100, 48000, rate))
    if math.ceil((last - first) * target / rate) * channels > MAX_SAMPLES:
        raise ValueError("输出采样点过多，请降低采样率或缩短选区")
    gain = _num(settings, "gain_db", 0, -24, 12)
    norm = settings.get("normalize", False)
    if type(norm) is not bool:
        raise ValueError("normalize 应为布尔值")
    fades = [_num(settings, name, 0, 0, MAX_SECONDS * 1000) for name in ("fade_in", "fade_out")]

    x = x[first:last]
    if channels == 1 and x.shape[1] == 2:
        x = x.mean(axis=1, keepdims=True)
    if target != rate:
        from scipy.signal import resample_poly

        divisor = math.gcd(rate, target)
        x = resample_poly(x, target // divisor, rate // divisor, axis=0)
    if channels == 2 and x.shape[1] == 1:
        x = np.repeat(x, 2, axis=1)
    for i, ms in enumerate(fades):
        n = min(len(x), round(ms * target / 1000))
        fades[i] = n * 1000 / target
        if n:
            view = x if i == 0 else x[::-1]
            view[:n] *= np.linspace(0, 1, n, dtype=np.float32)[:, None]
    peak = float(np.abs(x).max())
    if norm and peak:
        x /= peak
        x *= 10 ** (-1 / 20)
    x *= 10 ** (gain / 20)
    reduction = _save(source, dest, target, x)
    return dict(
        start=first / rate,
        end=last / rate,
        fade_in=fades[0],
        fade_out=fades[1],
        normalize=norm,
        gain_db=gain,
        rate=target,
        attenuation_db=reduction,
        **_stats(target, x, thumbnail=False),
    )
