"""One isolated Metal process per batch. Exit releases model memory."""

import json
import sys
from time import perf_counter

import mlx.core as mx
from mlx_audio.music import load
from mlx_audio.music.generate import generate_music

from .config import HOME, MODELS, model_info


def run():
    task = json.load(sys.stdin)
    info = model_info()
    if not info["available"]:
        raise RuntimeError(info["reason"])
    model = load((MODELS / "stable-audio-3-medium").resolve(), strict=True)
    for index in range(task["count"]):
        path = (HOME / "runtime") / (task["id"] + "-" + str(index) + ".wav")
        started = perf_counter()
        generate_music(
            task["caption"],
            None,
            model,
            duration=task["duration"],
            steps=task["steps"],
            seed=(task["seed"] + index) % (2**32),
            output_path=path,
            verbose=False,
        )
        print(
            "RESULT "
            + json.dumps(
                {
                    "index": index,
                    "seconds": round(perf_counter() - started, 3),
                    "device": str(mx.default_device()),
                    "model": info["id"],
                    "revision": info["revision"],
                }
            ),
            flush=True,
        )
        mx.clear_cache()


if __name__ == "__main__":
    run()
