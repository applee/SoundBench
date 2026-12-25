"""One isolated Metal process per batch. Exit releases model memory."""

import json
import sys
from time import perf_counter

import mlx.core as mx

from . import models
from .config import HOME


def run():
    task = json.load(sys.stdin)
    try:
        info = models.pin(task, task.pop("checked_files", None))
    except ValueError as exc:
        print("JOB_ERROR " + json.dumps(str(exc)), flush=True)
        return
    model = models.resolve(info["id"]).load(info["slot"])
    for index in range(task["count"]):
        path = (HOME / "runtime") / (task["id"] + "-" + str(index) + ".wav")
        started = perf_counter()
        seed = (task["seed"] + index) % (2**32)
        details = {}
        if task["task"] in models.SPEECH.tasks:
            from .speech_engine import render

            try:
                details["speech"] = render(
                    model,
                    task["speech"],
                    seed,
                    path,
                    mx.random.seed,
                    lambda index: print(f"CUE {index}", flush=True),
                )
            except ValueError as exc:
                print("JOB_ERROR " + json.dumps(str(exc)), flush=True)
                return
        else:
            from mlx_audio.music.generate import generate_music

            generate_music(
                task["caption"],
                None,
                model,
                duration=task["duration"],
                steps=task["steps"],
                seed=seed,
                output_path=path,
                verbose=False,
            )
        print(
            "RESULT "
            + json.dumps(
                {
                    **details,
                    "index": index,
                    "seconds": round(perf_counter() - started, 3),
                    "device": str(mx.default_device()),
                    "model": info["id"],
                    "revision": info["revision"],
                    "weights_sha256": info["weights_sha256"],
                    "model_files": info["hashes"],
                }
            ),
            flush=True,
        )
        mx.clear_cache()


if __name__ == "__main__":
    run()
