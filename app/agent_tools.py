"""The bounded, portable tool surface for stdio and Streamable HTTP."""

from .voice_modes import PROTECTION


def string(size, description=""):
    return dict(type="string", maxLength=size, **({"description": description} if description else {}))


def integer(lo, hi):
    return dict(type="integer", minimum=lo, maximum=hi)


def number(lo, hi):
    return dict(type="number", minimum=lo, maximum=hi)


def options(*values):
    return dict(type="string", enum=list(values))


def obj(properties, *required):
    return dict(
        type="object", properties=properties, required=list(required), additionalProperties=False
    )


def array(element, limit):
    return dict(type="array", items=element, minItems=1, maxItems=limit)


ID = dict(type="string", pattern="^[a-f0-9]{20}$")
PROJECT = string(80, "Exact project name returned by soundbench_list_projects")
REQUEST = dict(
    type="string",
    pattern="^[A-Za-z0-9][A-Za-z0-9._:-]{0,79}$",
    description="Stable client request ID. Reuse for the identical operation after a timeout.",
)
COMMON = dict(
    prompt=string(1200),
    title=string(70),
    seed=integer(0, 4294967295),
    count=integer(1, 4),
    collection=string(80),
)
AUDIO = dict(
    COMMON,
    prompt=string(1024),
    model=string(160, "Installed slug or model ID"),
    steps=integer(1, 32),
    caption=string(1600, "Optional English model prompt"),
)
STYLE = dict(performance=ID, protection=options(*PROTECTION), contrast=options(*PROTECTION))
BEAT = obj(dict(STYLE, text=string(90), pause_ms=integer(0, 3000), stress=string(40)), "text")
GENERATION = {
    "sfx": (dict(AUDIO, duration=number(0.3, 120)), ["prompt"]),
    "music": (
        dict(
            AUDIO,
            duration=number(4, 600),
            structure=options("loop", "theme", "ambient"),
            meter=options("2/4", "3/4", "4/4", "6/8", "free"),
            bpm=number(30, 240),
        ),
        ["prompt"],
    ),
    "voice": (
        dict(
            COMMON,
            **STYLE,
            profile=ID,
            task=options("voice", "narration"),
            scene=string(
                32, "For voice, use a scene from list_voices. For narration omit scene or use 旁白."
            ),
            emotion=string(24),
            pace=string(12),
            direction=string(200),
            pronunciation=string(800),
            pause_ms=integer(0, 3000),
            beats=array(BEAT, 8),
            audition=dict(type="boolean"),
        ),
        ["prompt", "profile"],
    ),
    "retake": (
        dict(
            STYLE,
            id=ID,
            part=integer(1, 8),
            stress=string(40),
            title=string(70),
            seed=COMMON["seed"],
            collection=COMMON["collection"],
            count=COMMON["count"],
        ),
        ["id", "part"],
    ),
}
LAYER = obj(
    dict(
        id=ID,
        role=options("music", "effect"),
        gain_db=number(-48, 12),
        at_ms=integer(0, 29999),
        start_ms=integer(0, 86400000),
    ),
    "id",
    "role",
)
TOOLS = {}
WRITES = set()
LIBRARY_TOOLS = {"soundbench_search_library", "soundbench_download_library"}


def define(name, description, fields=None, required=(), *, write=False, project=True):
    props = {"project": PROJECT} if project else {}
    props.update(fields or {})
    if write and name not in ("cancel_job", "create_project", "create_voice"):
        props["request_id"] = REQUEST
        required = (*required, "request_id")
    if project:
        props["workspace"] = string(
            24,
            "Omit for the default workspace. Use the workspace ID from list_projects for another studio.",
        )
        required = ("project", *required)
    full = "soundbench_" + name
    TOOLS[full] = dict(
        name=full,
        description=description,
        inputSchema=obj(props, *required),
        annotations=dict(
            readOnlyHint=not write,
            destructiveHint=name == "cancel_job",
            idempotentHint=True,
            openWorldHint=False,
        ),
    )
    if write:
        WRITES.add(full)


define("list_projects", "List projects and capabilities granted to this client.", project=False)
define(
    "create_project",
    "Create or find an audio project by its exact name. Studio clients only.",
    write=True,
)
define(
    "create_voice",
    "Create a new project voice from a built-in speaker in list_voices. Reuse by exact name and speaker. Never modifies or clones a voice.",
    dict(name=string(32), speaker=string(32)),
    ["name", "speaker"],
    write=True,
)
define(
    "search_library",
    "Search across all authorized libraries, including unassigned assets. Use distinct for one entry per SHA-256, details for prompts. Each result has a library ID.",
    dict(
        library=string(24),
        project=PROJECT,
        q=string(1024),
        details=dict(type="boolean"),
        distinct=dict(type="boolean"),
        limit=integer(1, 30),
        offset=integer(0, 2147483647),
    ),
    project=False,
)
define(
    "download_library",
    "Download IDs from one authorized library. Returns a WAV for one, ZIP for multiple. Fetch the path using the same key or use read_chunk.",
    dict(library=string(24), ids=array(ID, 24)),
    ["library", "ids"],
    project=False,
)
define("list_models", "List installed generation models, limits and defaults. No downloads.")
define(
    "list_voices",
    "List voice profiles and performance IDs for this project. Does not return reference audio.",
)
define(
    "search_assets",
    "Search authorized assets by literal query, ID, character, prompt or seed.",
    dict(
        q=string(1024),
        field=options("all", "prompt", "seed", "id", "sha256", "tags"),
        collection=string(80),
        character=string(32),
        usage=string(32),
        limit=integer(1, 30),
        offset=integer(0, 2147483647),
    ),
)
define("get_asset", "Get portable metadata for one project asset.", dict(id=ID), ["id"])
define("list_jobs", "List this client's recent jobs in this project.", dict(limit=integer(1, 30)))
define(
    "get_job",
    "Poll a job. Use ids for completed assets. A voice audition can add more takes.",
    dict(id=ID),
    ["id"],
)
define(
    "download_asset",
    "Prepare a WAV download. Fetch the returned path with this key or use read_chunk. Verify sha256.",
    dict(id=ID),
    ["id"],
)
define(
    "download_bundle",
    "Prepare a ZIP of up to 24 WAVs, available speech subtitles and a checksum manifest.",
    dict(ids=array(ID, 24)),
    ["ids"],
)
define(
    "read_chunk",
    "Read a bounded base64 chunk of a prepared download, e.g. over stdio. Prefer HTTP for large files.",
    dict(download_id=ID, project=PROJECT, offset=integer(0, 256 * 1024**2), length=integer(1, 32768)),
    ["download_id", "offset"],
    project=False,
)
define(
    "mix_preview",
    "Prepare an aligned voice mix as a WAV download. Layers must belong to the same project.",
    dict(
        id=ID,
        layers=array(LAYER, 6),
        mode=options("mix", "direct", "mono", "dry", "bed"),
        voice_at_ms=integer(0, 10000),
        tail_ms=integer(0, 10000),
        voice_db=number(-24, 12),
        duck_db=number(0, 24),
    ),
    ["id", "layers"],
)
for kind, action in (
    ("sfx", "Queue a sound effect. Duration in seconds."),
    ("music", "Queue instrumental music. Duration in seconds."),
    ("voice", "Queue dialogue or narration with an existing profile. Use scene 技能 for battle lines."),
    ("retake", "Re-record one 1-based phrase of directed speech, preserving the other phrases."),
):
    props, required = GENERATION[kind]
    define(
        "retake_voice" if kind == "retake" else "generate_" + kind,
        action + " Poll with soundbench_get_job.",
        props,
        required,
        write=True,
    )
define(
    "batch_generate",
    "Queue jobs in one project after validating every row. Kinds: sfx, music, voice, retake.",
    dict(
        rows=array(
            dict(
                oneOf=[
                    obj(dict(props, kind=options(kind)), "kind", *req)
                    for kind, (props, req) in GENERATION.items()
                ]
            ),
            8,
        )
    ),
    ["rows"],
    write=True,
)
define(
    "cancel_job",
    "Cancel one of your own queued or running jobs. Completed assets remain.",
    dict(id=ID),
    ["id"],
    write=True,
)
define(
    "retry_job",
    "Retry an interrupted or cancelled job for missing takes only.",
    dict(id=ID),
    ["id"],
    write=True,
)
