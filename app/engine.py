"""One isolated Metal process per batch. Exit releases model memory."""

import json
import sys
from time import perf_counter

import mlx.core as mx

from . import audition, models, voice_edit
from .config import HOME


def run():
    task = json.load(sys.stdin)
    try:
        info = models.pin(task, task.pop("checked_files", None))
    except ValueError as exc:
        print("JOB_ERROR " + json.dumps(str(exc)), flush=True)
        return
    model = models.resolve(info["id"]).load(info["slot"])
    screen = None
    index = 0
    while index < task["count"]:
        path = (HOME / "runtime") / (task["id"] + "-" + str(index) + ".wav")
        started = perf_counter()
        seed = audition.take_seed(task, index)
        details = {}
        if task["task"] in (*models.SPEECH.tasks, "design"):
            from .speech_engine import render
            from .voice_refs import render_sources

            try:
                recipe = audition.recipe(task, index)
                actor = recipe["profile"]
                ref, sources = render_sources(HOME, recipe) if "reference" in actor else (None, None)
                if ref and task["model"] != models.VOICE_CLONE.id:
                    raise ValueError("样声模型不匹配")
                probe = task.get("base_probe") is True
                if task["model"] == models.VOICE_CLONE.id and not (ref or probe):
                    raise ValueError("缺少已核验的角色样声")
                details["speech"] = render(
                    model,
                    recipe,
                    seed,
                    path,
                    mx.random.seed,
                    lambda index: print(f"CUE {index}", flush=True),
                    reference=ref,
                    sources=sources,
                    array=mx.array,
                    design=task["task"] == "design",
                    base_probe=probe,
                    pickup=voice_edit.locked(HOME, task, recipe) if "retake" in task else None,
                )
                if "audition" in task:
                    if screen is None:
                        screen = audition.screener(model, task, HOME, mx.array)
                    verdict = screen(path, details["speech"], index)
                    details["speech"]["screening"] = verdict
                    audition.expand(task, verdict)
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
        index += 1


if __name__ == "__main__":
    run()
