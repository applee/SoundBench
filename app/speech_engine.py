"""Non-streaming CustomVoice adapter. Publish a take only after every cue has decoded."""

import wave

import numpy as np

from .dsp import MAX_SECONDS
from .speech import RATE

SAMPLING = dict(temperature=0.75, top_p=0.92, top_k=50, repetition_penalty=1.05)


def _decode(model, options):
    outputs = iter(model.generate_custom_voice(**options))
    result = next(outputs, None)
    if result is None or next(outputs, None) is not None:
        raise ValueError("没有收到完整的单段语音")
    if result.sample_rate != RATE or result.token_count >= options["max_tokens"]:
        raise ValueError("输出格式异常或触达生成上限，请缩短此段")
    audio = np.asarray(result.audio, dtype=np.float32).squeeze()
    if audio.ndim != 1 or len(audio) < RATE // 10 or not np.isfinite(audio).all():
        raise ValueError("音频为空、过短或包含无效值")
    if np.std(audio) < 0.0001:
        raise ValueError("生成了静音，请更换种子或调整台词")
    return audio, int(result.token_count)


def render(model, recipe, seed, path, set_seed, progress=None):
    narration = recipe["scene"] == "旁白"
    sampling = dict(SAMPLING, temperature=0.58) if narration else SAMPLING
    chunks = []
    cues = []
    frame = 0
    gap = np.zeros(RATE * recipe["pause_ms"] // 1000, dtype=np.float32)
    for index, line in enumerate(recipe["segments"]):
        if progress:
            progress(index + 1)
        if index:
            chunks.append(gap)
            frame += len(gap)
        # Restart the same sampler per narration cue to reduce prosody drift.
        # Dialogue uses independent seeds, kept distinct across adjacent variants.
        line_seed = seed if narration else (seed + index * 0x9E3779B9) % (2**32)
        set_seed(line_seed)
        options = dict(
            sampling,
            speaker=recipe["profile"]["speaker"],
            language=recipe["language"],
            instruct=recipe["instruct"],
            text=line["spoken"],
            max_tokens=min(700, 96 + 8 * len(line["spoken"])),
            stream=False,
        )
        try:
            samples, tokens = _decode(model, options)
        except (RuntimeError, ValueError, TypeError, AttributeError, IndexError) as exc:
            raise ValueError(f"第 {index + 1} 段生成失败 · {exc}") from exc
        if frame + len(samples) > MAX_SECONDS * RATE:
            raise ValueError(f"合成后超过 {MAX_SECONDS} 秒，请缩短旁白或拆分任务")
        cues.append(
            dict(
                line,
                start_frame=frame,
                end_frame=frame + len(samples),
                seed=line_seed,
                tokens=tokens,
                max_tokens=options["max_tokens"],
            )
        )
        chunks.append(samples)
        frame += len(samples)
    audio = np.concatenate(chunks)
    # Suppress clicks only at cut points. Preserve relative levels between lines.
    ramp = np.linspace(0, 1, RATE * 3 // 1000, dtype=np.float32)
    for cue in cues:
        a, b = cue["start_frame"], cue["end_frame"]
        audio[a : a + len(ramp)] *= ramp
        audio[b - len(ramp) : b] *= ramp[::-1]
    gain = min(1.0, 0.98 / float(np.abs(audio).max()))
    pcm = np.rint(audio * (32767 * gain)).astype("<i2")
    with wave.open(str(path), "wb") as out:
        out.setparams((1, 2, RATE, 0, "NONE", "not compressed"))
        out.writeframes(pcm.tobytes())
    return dict(recipe, segments=cues, sampling=sampling, edge_fade_ms=3, gain=gain)
