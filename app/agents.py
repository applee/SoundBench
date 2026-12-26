"""Project capabilities shared by both MCP transports. Never proxy arbitrary local API paths."""

from . import models, speech
from .agent_files import Downloads
from .agent_jobs import AgentJobs
from .agent_keys import AccessDenied, Keyring, PeerGrant
from .agent_libraries import CURRENT, Libraries
from .agent_tools import LIBRARY_TOOLS, TOOLS, WRITES
from .records import category, ident, numeric, text


def select(item, fields):
    return {k: item[k] for k in fields.split() if k in item}


def metadata(item, *, detail=False):
    data = select(item, "id title task type duration sample_rate channels sha256 model seed created")
    if detail:
        data.update(select(item, "prompt caption revision steps"))
    if "speech" in item:
        data["voice"] = select(item["speech"]["profile"], "name id version")
        data["segments"] = [
            select(c, "line text start_frame end_frame") for c in item["speech"]["segments"]
        ]
    return data


def model_list(db, project):
    inventory = models.inventory(db, project)
    return dict(
        defaults=inventory["defaults"],
        models=[
            select(m, "id slug name tasks available limits revision")
            for m in [*inventory["models"], inventory["speech"], inventory["clone"]]
        ],
    )


def voice_list(db, project):
    data = speech.bank(db, project)
    return dict(
        profiles=[select(p, "id name version speaker pace emotion") for p in data["profiles"]],
        performances=[select(p, "id profile emotion") for p in data["performances"]],
        speakers=data["speakers"],
        paces=data["paces"],
        limits=data["limits"],
        scenes=data["scenes"],
        narration_scene="旁白",
        weights=data["weights"],
    )


class Agents:
    def __init__(self, runner):
        self.runner = runner
        self.db = runner.db
        self.keys = Keyring(self.db)
        self.libraries = Libraries(self.db)
        self.jobs = AgentJobs(runner, self.keys)
        self.files = Downloads(self)

    def tools(self, token):
        access = self.keys.authenticate(token)
        return [tool for name, tool in TOOLS.items() if self.permitted(access, name)]

    @staticmethod
    def permitted(grant, name):
        if name in LIBRARY_TOOLS:
            return bool(grant["libraries"])
        if name in ("soundbench_create_project", "soundbench_create_voice"):
            return grant["scope"] == "studio"
        return name not in WRITES or grant["scope"] in ("generate", "studio")

    def create_project(self, value):
        project = category(value)
        if not project or project != value:
            raise ValueError("请提供有效的项目名称")
        with self.db.lock:
            created = project not in self.db.registry.records
            self.db.enroll(project)
            return dict(created=created, project=project, id=self.db.registry.pid(project))

    def create_voice(self, project, args):
        name = text(args["name"], 32)
        speaker = args["speaker"]
        if not isinstance(speaker, str) or speaker not in speech.SPEAKERS:
            raise ValueError("请选择已有的预设音色")
        with self.db.lock:
            for voice in speech.profiles(self.db, project):
                if voice["name"].casefold() == name.casefold():
                    if voice["speaker"] != speaker:
                        raise ValueError("项目中已有同名角色，请换一个名称")
                    return dict(select(voice, "id name speaker version"), created=False)
            voice = speech.save(self.db, dict(project=project, name=name, speaker=speaker))
            return dict(select(voice, "id name speaker version"), created=True)

    def asset(self, project, uid):
        # Project links and the common pool are not an implicit permission grant.
        with self.db.lock:
            item = self.db.items.get(ident(uid))
            if (
                not item
                or item["project"] != project
                or item["project_id"] != self.db.registry.pid(project)
            ):
                raise ValueError("找不到本项目的素材")
            return item

    def call(self, token, name, args):
        grant = self.keys.authenticate(token)
        if not isinstance(name, str) or name not in TOOLS:
            raise ValueError("未知工具")
        if not self.permitted(grant, name):
            raise AccessDenied()
        if not isinstance(args, dict):
            raise ValueError("请使用对象参数")
        args = args.copy()
        special = LIBRARY_TOOLS | {
            "soundbench_list_projects",
            "soundbench_create_project",
            "soundbench_read_chunk",
        }
        if (
            grant["scope"] != "studio"
            and name not in special
            and args.get("project") not in grant["projects"]
        ):
            raise AccessDenied()
        spec = TOOLS[name]["inputSchema"]
        if set(args) - spec["properties"].keys() or set(spec["required"]) - args.keys():
            raise ValueError("工具参数缺失或包含未知字段")
        tool = name.removeprefix("soundbench_")
        if tool == "list_projects":
            data = select(grant, "projects scope expires max_pending")
            if grant["libraries"]:
                data["workspaces"] = self.libraries.describe(
                    grant["libraries"], studio=grant["scope"] == "studio"
                )
            return data
        if tool == "search_library":
            return self.libraries.search(grant, args, metadata)
        if tool == "download_library":
            if not isinstance(args["library"], str) or not self.libraries.allowed(
                grant, args["library"]
            ):
                raise AccessDenied()
            return self.files.prepare(token, None, tool, args)
        if tool == "read_chunk":
            return self.files.chunk(token, args.pop("project", None), **args)
        workspace = args.pop("workspace", CURRENT)
        if workspace != CURRENT:
            if isinstance(token, PeerGrant):
                raise AccessDenied()
            return self.libraries.forward(self, token, grant, workspace, name, args)
        project = args.pop("project")
        if tool == "create_project":
            return self.create_project(project)
        if project not in grant["projects"]:
            raise AccessDenied()
        if tool == "create_voice":
            return self.create_voice(project, args)
        if tool in ("get_job", "list_jobs", "cancel_job"):
            return self.jobs.query(grant, project, tool, args)
        if name in WRITES:
            return self.jobs.submit(token, project, tool, args)
        if tool == "list_models":
            return model_list(self.db, project)
        if tool == "list_voices":
            return voice_list(self.db, project)
        if tool == "search_assets":
            args.setdefault("limit", 10)
            numeric(args["limit"], 1, 30, "分页大小", True)
            for field in set(args) - {"limit", "offset"}:
                text(args[field], 1024, False)
            if args.get("field", "all") not in spec["properties"]["field"]["enum"]:
                raise ValueError("未知搜索字段")
            data = self.db.search(project=project, owner_only=True, **args)
            return dict(
                select(data, "limit offset total"),
                items=[metadata(self.asset(project, r["id"])) for r in data["items"]],
            )
        if tool in ("download_asset", "download_bundle", "mix_preview"):
            return self.files.prepare(token, project, tool, args)
        if tool == "get_asset":
            return metadata(self.asset(project, args["id"]), detail=True)
        raise ValueError("未知工具")
