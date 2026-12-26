"""Bounded alternate takes. The original request stays frozen across retries."""

import numpy as np

from . import acting, voice_refs, voice_scores
from .records import digest, numeric


def requested(data, meta):
    enabled = data.get("audition", False)
    if type(enabled) is not bool:
        raise ValueError("请使用开关选择智能候选")
    if enabled and (
        data.get("task") != "voice" or not acting.guides(meta) or data.get("count", 2) != 2
    ):
        raise ValueError("智能候选限有排练样声的固定角色对白，初始候选数为 2")
    if not enabled and acting.paired(meta):
        raise ValueError("同种子对照请开启智能候选")
    return enabled


def anchor(actor):
    return {k: actor[k] for k in ("name", "version", "id", "project_id", "reference")}


def freeze(actors, profile):
    latest = {profile["name"].casefold(): profile}
    for actor in actors:
        latest.setdefault(actor["name"].casefold(), actor)
    return dict(
        offset=0,
        method=voice_scores.SEGMENT_METHOD,
        cast={r["id"]: anchor(r) for r in latest.values() if r.get("reference")},
    )


def validate(job, actors):
    config = job["audition"]
    offset = numeric(config["offset"], 0, 3, "候选偏移", True)
    count = numeric(job["count"], 1, 4, "候选总数", True)
    meta = job["speech"]
    actor = meta["profile"]
    cast = config["cast"]
    if (
        config["method"] != voice_scores.SEGMENT_METHOD
        or offset + count not in (2, 4)
        or not isinstance(cast, dict)
        or actor["id"] not in cast
        or job["task"] != "voice"
        or not acting.guides(meta)
        or not job.get("retry_of")
        and offset
        or "voice_batch" in job
        and job["voice_batch"]["offset"] != offset
        or any(ref != anchor(actors[uid]) for uid, ref in cast.items())
        or len({ref["name"].casefold() for ref in cast.values()}) != len(cast)
    ):
        raise ValueError("智能候选任务与原始音色或位置不符")


def take_seed(job, index):
    """Retries may start in the middle of a pair. Their seed already includes completed pairs."""
    if "audition" in job and acting.paired(job["speech"]):
        index = (job["audition"]["offset"] % 2 + index) // 2
    return (job["seed"] + index) % 2**32


def recipe(job, index):
    """Keep the first choice, contrast it, then try a middle and a strong anchor."""
    meta = job["speech"]
    if "audition" not in job:
        return meta
    n = job["audition"]["offset"] + index
    if not 0 <= n < 4:
        raise ValueError("超出智能候选上限")
    if n == 0:
        return meta

    paired = acting.paired(meta)

    def alternate(part):
        if "performance" not in part:
            return part
        was = part.get("protection", "natural")
        if paired:
            if n % 2 == 0 or "contrast" not in part:
                return part
            mode = part["contrast"]
        else:
            mode = {
                1: "natural" if was == "identity" else "identity",
                2: "natural" if was == "balanced" else "balanced",
                3: "identity",
            }[n]
        result = dict(part, protection=mode)
        if paired:
            result["contrast"] = was
        if "beats" not in meta and mode == "natural":
            result.pop("protection")
        return result

    if "beats" in meta:
        return dict(meta, beats=[alternate(part) for part in meta["beats"]])
    return alternate(meta)


def check_take(job, meta, index):
    """Verify the exact variant before accepting a render, backup or delivery."""
    if "audition" not in job:
        if "screening" in meta:
            raise ValueError("普通候选不应包含智能初筛")
        return
    expected = recipe(job, index)
    config = job["audition"]
    verdict = meta.get("screening")
    if (
        not isinstance(verdict, dict)
        or verdict.get("index") != config["offset"] + index
        or verdict.get("method") != config["method"]
        or not isinstance(verdict.get("cast"), list)
        or sorted(verdict["cast"]) != sorted(config["cast"])
        or any(
            meta.get(k) != expected.get(k)
            for k in ("profile", "performance", "protection", "contrast", "beats")
        )
        or len(expected["segments"]) != len(meta["segments"])
    ):
        raise ValueError("智能候选与原始任务不符")
    voice_scores.validate_result(verdict, voice_scores.spans(meta), config["cast"])
    if verdict["needs_retry"] is not voice_scores.needs_retry(verdict):
        raise ValueError("智能候选复录依据不符")


def take_ids(jobs, job):
    """A single blind comparison includes the completed takes before an interruption."""
    seen = set()
    while job.get("retry_of"):
        if job["id"] in seen or job["retry_of"] not in jobs:
            raise ValueError("无法找到初始候选任务")
        seen.add(job["id"])
        job = jobs[job["retry_of"]]
    retries = {j["retry_of"]: j for j in jobs.values() if "audition" in j and j.get("retry_of")}
    ids = []
    seen.clear()
    config = job["audition"]
    while job:
        if job["id"] in seen or job.get("audition") != dict(config, offset=len(ids)):
            raise ValueError("智能候选补录位置无效")
        seen.add(job["id"])
        ids.extend(job["ids"])
        job = retries.get(job["id"])
    if len(ids) > 4 or len(ids) != len(set(ids)):
        raise ValueError("智能候选数量无效")
    return ids


def expand(job, screening):
    if voice_scores.needs_retry(screening):
        job["count"] = 4 - job["audition"]["offset"]


def screener(model, job, root, array):
    """Called only in the inference child. A job never serializes its embeddings."""
    cast = job["audition"]["cast"]
    paths = {uid: voice_refs.resolve(root, a)[0] for uid, a in cast.items()}
    refs = {uid: dict(name=a["name"], sha256=a["reference"]["sha256"]) for uid, a in cast.items()}

    def embed(x):
        return np.asarray(model.extract_speaker_embedding(array(x)), dtype=np.float32).copy()

    bank = voice_scores.reference_bank(refs, paths, embed)

    def check(path, meta, index):
        item = dict(profile=meta["profile"]["id"], **voice_scores.spans(meta))
        audio = voice_scores.read_audio(path, digest(path))
        result = voice_scores.score_take(audio, item, bank, embed)
        return dict(
            result,
            method=job["audition"]["method"],
            index=job["audition"]["offset"] + index,
            cast=list(cast),
            needs_retry=voice_scores.needs_retry(result),
        )

    return check
