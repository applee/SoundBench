"""Small deterministic browser fixture. Refuse any non-empty location."""

import struct
import sys
import wave
from pathlib import Path

from app.store import Studio

if __name__ == "__main__":
    scratch = Path(sys.argv[1])
    if scratch.exists():
        raise SystemExit("expected a new scratch directory")
    scratch.mkdir()
    root = scratch / "workspace"
    root.mkdir()
    studio = Studio(root)
    tone = scratch / "tone.wav"
    with wave.open(str(tone), "wb") as f:
        f.setparams((1, 2, 44100, 0, "NONE", "not compressed"))
        f.writeframes(struct.pack("<hhhh", 0, 2400, 0, -2400) * 11025)
    for n in range(50):
        studio.add(tone, dict(title=f"候选 {n + 1:02}", project="舞台"))
    a = studio.add(
        tone,
        dict(
            title="落石 · 单层",
            project="舞台",
            projects=["巡演"],
            seed=512,
            prompt="雨夜的碎石",
            caption="A dry isolated stone",
            kind="generated",
        ),
    )
    b = studio.add(
        tone,
        dict(
            title="落石 · 成品", project="舞台", parents=[a["id"]], type="game", refs=["mix/stone.json"]
        ),
    )
    studio.annotate(a["id"], "巡演", {"notes": "不同场次", "edit": {"gain_db": -6}})
    studio.annotate(
        b["id"],
        "舞台",
        {
            "collection": "环境",
            "target": "game/stone.wav",
            "events": [{"clip": "s09", "time": 1.95, "frame": 117, "cue": "rock_01"}],
        },
    )
