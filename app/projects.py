"""A project is a stable identity plus its own portable, sparse per-sound records."""

from __future__ import annotations

from collections import defaultdict
from copy import deepcopy

from .records import (
    SCHEMA,
    annotation,
    category,
    directory,
    ident,
    key,
    now,
    read_json,
    safe_path,
    write_json,
)


class Projects:
    def __init__(self, root, warnings, readonly=False):
        self.path = safe_path(root, "projects") if readonly else directory(root, "projects")
        self.records = {}
        self.by_id = {"": ""}
        self.data = defaultdict(dict)
        self.warnings = warnings
        self.errors = set()
        records = []
        for folder in self.path.iterdir():
            if folder.name == "common" or folder.name.startswith("."):
                continue
            try:
                if folder.is_symlink() or not folder.is_dir():
                    raise ValueError("不是项目目录")
                rec = read_json(folder / "project.json")
                if (
                    ident(rec["id"]) != folder.name
                    or rec["schema"] != SCHEMA
                    or not category(rec["name"])
                ):
                    raise ValueError("项目清单无效")
                records.append(rec)
            except (OSError, ValueError, KeyError, TypeError) as exc:
                warnings.append(f"项目 {folder.name} 无法读取 · {exc}")
                self.errors.add(folder.name)
        for rec in sorted(records, key=lambda row: (row.get("order", 0), row["name"])):
            if self._exists(rec["name"]):
                warnings.append(f"项目重名 {rec['name']}")
                self.errors.add(rec["id"])
                continue
            self.records[rec["name"]] = rec
            self.by_id[rec["id"]] = rec["name"]

    def load_annotations(self, items):
        for pid, name in self.by_id.items():
            folder = safe_path(self.path, pid or "common")
            info = safe_path(folder, "items")
            for path in info.glob("*.json"):
                try:
                    asset = ident(path.stem)
                    if asset not in items:
                        raise ValueError("找不到原声")
                    record = read_json(path)
                    if (
                        record["schema"] != SCHEMA
                        or record["project_id"] != pid
                        or record["item_id"] != asset
                    ):
                        raise ValueError("标注与目录不一致")
                    self.data[name][asset] = annotation(record["data"], items[asset]["duration"])
                except (OSError, ValueError, TypeError, KeyError) as exc:
                    self.errors.add((name, path.stem))
                    self.warnings.append(f"标注 {name}/{path.name} 无法读取 · {exc}")

    def _exists(self, name):
        return any(existing.casefold() == name.casefold() for existing in self.records)

    def pid(self, name):
        return self.records[name]["id"] if name else ""

    def ensure(self, names):
        pending = []
        for name in names:
            if not name or name in self.records or name in pending:
                continue
            if self.errors:
                raise ValueError("请先修复项目清单和标注")
            if self._exists(name) or any(n.casefold() == name.casefold() for n in pending):
                raise ValueError("存在同名项目，请核对英文大小写")
            pending.append(name)
        for name in pending:
            pid = key()
            rec = dict(schema=SCHEMA, id=pid, name=name, created=now(), order=len(self.records))
            write_json(directory(self.path, pid) / "project.json", rec)
            self.records[name] = rec
            self.by_id[pid] = name
        return bool(pending)

    def views(self, item):
        names = [item["project"], *item["projects"]]
        return [(name, self.data[name].get(item["id"], {})) for name in names]

    def put(self, asset, project, data):
        if (project, asset) in self.errors:
            raise ValueError("请先修复损坏的项目标注")
        pid = self.pid(project)
        folder = directory(directory(self.path, pid or "common"), "items")
        merged = {**self.data[project].get(asset, {}), **data}
        record = dict(schema=SCHEMA, project_id=pid, item_id=asset, data=merged)
        write_json(safe_path(folder, asset + ".json"), record)
        self.data[project][asset] = merged
        return deepcopy(merged)

    def bind(self, item):
        name = category(item.get("project", ""))
        raw = item.get("projects", [])
        if not isinstance(raw, list) or len(raw) > 200:
            raise ValueError("关联项目无效")
        others = list(dict.fromkeys(category(p) for p in raw))
        others = [p for p in others if p and p != name]
        self.ensure([name, *others])
        item.update(
            project=name,
            projects=others,
            project_id=self.pid(name),
            project_ids=[self.pid(p) for p in others],
        )

    def resolve(self, item):
        item["project"] = self.by_id[item["project_id"]]
        item["projects"] = [self.by_id[p] for p in item["project_ids"]]
        if (
            not all(item["projects"])
            or item["project"] in item["projects"]
            or len(set(item["projects"])) != len(item["projects"])
        ):
            raise ValueError("项目关联无效")
