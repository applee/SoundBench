"""Offline recordings, edited versions and a backing track in an isolated workspace."""

import json
import sys
from pathlib import Path

from app import voice_batches, voice_edit
from app.transfer import make_backup, restore
from tests.test_voice_batches import BatchTests
from tests.test_voice_edits import EditFixture


def prepare(dest):
    if dest.exists():
        raise ValueError("expected a new scratch directory")
    f = EditFixture()
    try:
        f.setUp()
        text = f.data["prompt"]
        split = dict(
            line_id="anchor",
            profile=f.first["id"],
            prompt=text,
            seed=123,
            beats=[dict(text=b["text"], pause_ms=b.get("pause_ms", 0)) for b in f.data["beats"]],
        )
        request = dict(project="港口", name="二次录制", script=json.dumps(split))
        staged = voice_batches.start(
            f.runner, dict(request, token=voice_batches.plan(f.db, request)["token"])
        )
        BatchTests.finish(f, staged["rows"][0], 1)
        source = f.db.jobs[staged["rows"][0]["job"]]["ids"][0]
        edit = voice_edit.compose(
            f.db,
            dict(
                id=source, project="港口", parts=[dict(source=source, pause_ms=55), dict(source=source)]
            ),
        )
        row = dict(
            line_id="signal",
            prompt=f.data["prompt"],
            profile=f.first["id"],
            performance=f.guide_id,
            count=2,
            seed=9,
        )
        req = dict(project="港口", script=json.dumps(row))
        plan = voice_batches.plan(f.db, req)
        group = voice_batches.start(f.runner, dict(req, token=plan["token"]))
        line = group["rows"][0]
        BatchTests.finish(f, line, 2)
        alternate = f.make(75, seed=47)
        f.write(6, 44100)
        song = f.db.add(f.tone, dict(title="潮汐伴奏", project="", type="music"))
        snapshot = f.root / "backup"
        make_backup(f.db.root, snapshot)
        restore(snapshot, dest)
        return dict(
            item=f.db.jobs[line["job"]]["ids"][0],
            batch=group["id"],
            guide=f.guide_id,
            base=f.base["id"],
            alternate=alternate["id"],
            song=song["id"],
            staged=staged["id"],
            edited=edit["id"],
        )
    finally:
        f.doCleanups()


if __name__ == "__main__":
    print(json.dumps(prepare(Path(sys.argv[1]))))
