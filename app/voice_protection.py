"""Request-local Qwen3-TTS Base conditioning for mlx-audio 0.6.13.

Rebind just the three calls on the ICL path to a view of the loaded model.
The codec and transcript still see the full acting guide. No monkey-patching,
second model, shared speaker state or saved embeddings.
"""

import wave

import numpy as np

from .voice_modes import WEIGHTS


class SpeakerView:
    def __init__(self, model, original, mode):
        self.model = model
        self.original = original
        self.mode = mode
        self.used = False

    def __getattr__(self, key):
        attr = getattr(self.model, key)
        if key in ("_generate_icl", "_prepare_icl_generation_inputs"):
            return attr.__func__.__get__(self)
        return attr

    def extract_speaker_embedding(self, audio):
        self.used = True
        if self.mode == "identity":
            return self.original
        guide = self.model.extract_speaker_embedding(audio)

        # Keep the blended vector at the interpolated norm. The speaker encoder
        # also carries prosody, so a stronger anchor may soften the performance.
        def norm(x):
            return ((x * x).sum()) ** 0.5

        w = WEIGHTS[self.mode]
        mixed = (1 - w) * self.original + w * guide
        return mixed * (((1 - w) * norm(self.original) + w * norm(guide)) / (norm(mixed) + 1e-12))

    def generate(self, **options):
        yield from self.model.generate.__func__(self, **options)
        if not self.used:
            raise ValueError("当前模型没有使用声线保护，请检查 Base 推理版本")


def original_embedding(model, source, array):
    if not callable(getattr(model, "extract_speaker_embedding", None)):
        raise ValueError("此版本暂不支持声线保护")
    with wave.open(str(source), "rb") as stream:
        samples = np.frombuffer(stream.readframes(stream.getnframes()), "<i2")
    return model.extract_speaker_embedding(array(samples.astype(np.float32) / 32768))
