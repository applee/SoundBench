"""Two offline tone takes bound to a synthetic actor in an independent test workspace."""

import json
import sys
from pathlib import Path

from app import voice_batches
from app.transfer import make_backup, restore
from tests.test_voice_batches import BatchTests
from tests.test_voice_direction import DirectorFixture


def prepare(dest):
    if dest.exists():
        raise ValueError("expected a new scratch directory")
    f = DirectorFixture()
    try:
        f.setUp()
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
        snapshot = f.root / "backup"
        make_backup(f.db.root, snapshot)
        restore(snapshot, dest)
        return dict(item=f.db.jobs[line["job"]]["ids"][0], batch=group["id"], guide=f.guide_id)
    finally:
        f.doCleanups()


if __name__ == "__main__":
    print(json.dumps(prepare(Path(sys.argv[1]))))
