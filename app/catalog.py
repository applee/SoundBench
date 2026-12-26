"""Disposable SQLite index over portable records. Queries are literal, never FTS syntax."""

from __future__ import annotations

import json
import re
import sqlite3
import unicodedata
from contextlib import closing, contextmanager
from hashlib import sha256
from itertools import pairwise

from .records import directory, key, numeric, safe_path, text
from .speech import search_terms

VERSION = 11
HAN = re.compile(r"[\u3400-\u9fff\uf900-\ufaff]")
DDL = """
CREATE TABLE assets (
    id TEXT PRIMARY KEY, created TEXT NOT NULL, kind TEXT NOT NULL, type TEXT NOT NULL,
    favorite INTEGER NOT NULL, seed INTEGER, batch TEXT, sha256 TEXT, signature TEXT NOT NULL,
    prompt_id TEXT, model TEXT, revision TEXT, weights_sha256 TEXT,
    actor TEXT, scene TEXT, profile TEXT
);
CREATE INDEX by_actor ON assets(actor,scene);
CREATE INDEX by_profile ON assets(profile);
CREATE INDEX by_model ON assets(model);
CREATE INDEX by_revision ON assets(revision);
CREATE INDEX by_weights ON assets(weights_sha256);
CREATE INDEX chronology ON assets(created DESC,id);
CREATE INDEX by_pair ON assets(prompt_id);
CREATE INDEX by_seed ON assets(seed);
CREATE INDEX by_batch ON assets(batch);
CREATE INDEX by_sha ON assets(sha256);
CREATE INDEX by_type ON assets(type);
CREATE TABLE docs (
    rowid INTEGER PRIMARY KEY, asset TEXT NOT NULL, project TEXT NOT NULL, priority INTEGER NOT NULL,
    collection TEXT NOT NULL, body TEXT NOT NULL, prompts TEXT, tags TEXT, paths TEXT, events TEXT,
    UNIQUE(asset,project)
);
CREATE INDEX by_scope ON docs(project,collection);
CREATE INDEX by_collection ON docs(collection);
CREATE INDEX by_target ON docs(paths);
CREATE TABLE links (source TEXT, output TEXT, PRIMARY KEY(source,output));
CREATE INDEX by_output ON links(output);
CREATE TABLE cues (doc INTEGER, clip TEXT, moment REAL);
CREATE INDEX by_clip ON cues(clip,moment);
CREATE INDEX by_doc ON cues(doc);
"""
FIELDS = {
    "all": "body",
    "prompt": "prompts",
    "tags": "tags",
    "path": "paths",
    "event": "events",
    "seed": "seed",
    "id": "id",
    "batch": "batch",
    "sha256": "sha256",
    "revision": "revision",
    "weights_sha256": "weights_sha256",
    "prompt_id": "prompt_id",
}


def norm(*parts):
    return unicodedata.normalize("NFC", "\n".join(str(x) for x in parts if x is not None)).casefold()


def pairs(body):
    # One token per adjacent Han pair. Trigram alone misses two-character names.
    return " ".join(dict.fromkeys(a + b for a, b in pairwise(body) if HAN.match(a) and HAN.match(b)))


def prompt_id(item):
    if not (item.get("prompt") or item.get("caption")):
        return None
    data = item["prompt"] + "\x00" + item["caption"]
    return sha256(data.encode()).hexdigest()[:24]


def signature(item, views):
    data = {k: v for k, v in item.items() if k != "peaks"}
    raw = json.dumps([data, views], sort_keys=True, ensure_ascii=False, allow_nan=False)
    return sha256(raw.encode()).hexdigest()


class Catalog:
    def __init__(self, root):
        self.path = safe_path(directory(root, "index"), "catalog.sqlite3")
        self.fts = False

    @contextmanager
    def connect(self, path=None):
        with closing(sqlite3.connect(path or self.path, timeout=15)) as db:
            db.execute("PRAGMA temp_store=MEMORY")
            with db:
                yield db

    @staticmethod
    def _remove(db, asset, fts):
        for (rowid,) in db.execute("SELECT rowid FROM docs WHERE asset=?", (asset,)).fetchall():
            if fts:
                db.execute("DELETE FROM words WHERE rowid=?", (rowid,))
                db.execute("DELETE FROM han WHERE rowid=?", (rowid,))
            db.execute("DELETE FROM cues WHERE doc=?", (rowid,))
        db.execute("DELETE FROM docs WHERE asset=?", (asset,))
        db.execute("DELETE FROM assets WHERE id=?", (asset,))
        db.execute("DELETE FROM links WHERE output=?", (asset,))

    @staticmethod
    def _insert(db, item, views, fingerprint, fts):
        asset = item["id"]
        speech = item.get("speech", {})
        profile = speech.get("profile", {})
        db.execute(
            "INSERT INTO assets VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (
                asset,
                item["created"],
                item["kind"],
                item["type"],
                item["favorite"],
                item.get("seed"),
                item.get("batch"),
                item["sha256"],
                fingerprint,
                prompt_id(item),
                item.get("model"),
                item.get("revision"),
                item.get("weights_sha256"),
                norm(profile.get("name")) or None,
                speech.get("scene"),
                profile.get("id"),
            ),
        )
        db.executemany("INSERT INTO links VALUES(?,?)", ((p, asset) for p in item["parents"]))
        prompts = norm(item["prompt"], item["caption"])
        for priority, (project, info) in enumerate(views):
            tags = norm(
                *info.get("tags", []), info.get("role"), info.get("action"), info.get("collection")
            )
            paths = norm(info.get("target"), *item["refs"])
            cues = info.get("events", [])
            beds = info.get("beds", [])
            events = norm(*(e["clip"] + "\n" + e["cue"] for e in cues), *beds)
            body = norm(
                item["title"],
                project,
                item.get("model"),
                item.get("task"),
                search_terms(item),
                *(str(v) for v in item.get("music", {}).values()),
                prompts,
                tags,
                paths,
                events,
                info.get("notes"),
                info.get("rights"),
            )
            row = db.execute(
                "INSERT INTO docs VALUES(NULL,?,?,?,?,?,?,?,?,?)",
                (
                    asset,
                    project,
                    priority,
                    info.get("collection", ""),
                    body,
                    prompts,
                    tags,
                    paths,
                    events,
                ),
            ).lastrowid
            if fts:
                db.execute("INSERT INTO words(rowid,body) VALUES(?,?)", (row, body))
                db.execute("INSERT INTO han(rowid,pairs) VALUES(?,?)", (row, pairs(body)))
            db.executemany(
                "INSERT INTO cues VALUES(?,?,?)", ((row, norm(e["clip"]), e["time"]) for e in cues)
            )
            db.executemany("INSERT INTO cues VALUES(?,?,NULL)", ((row, norm(clip)) for clip in beds))

    def rebuild(self, records):
        """Only publish a replacement after the new database has committed and closed."""
        tmp = self.path.with_suffix(f".{key()}.part")
        try:
            with self.connect(tmp) as db:
                db.executescript(DDL)
                try:
                    db.execute("CREATE VIRTUAL TABLE words USING fts5(body,tokenize='trigram')")
                    db.execute("CREATE VIRTUAL TABLE han USING fts5(pairs,tokenize='ascii')")
                    fts = True
                except sqlite3.OperationalError:
                    db.execute("DROP TABLE IF EXISTS words")
                    fts = False
                db.execute(f"PRAGMA user_version={VERSION}")
                for item, views in records:
                    self._insert(db, item, views, signature(item, views), fts)
            tmp.replace(self.path)
            self.fts = fts
        finally:
            tmp.unlink(missing_ok=True)

    def sync(self, records):
        if self.path.exists():
            try:
                with self.connect() as db:
                    if db.execute("PRAGMA user_version").fetchone()[0] == VERSION:
                        self.fts = bool(
                            db.execute("SELECT 1 FROM sqlite_master WHERE name='han'").fetchone()
                        )
                        present = dict(db.execute("SELECT id,signature FROM assets"))
                        for item, views in records:
                            fingerprint = signature(item, views)
                            if present.pop(item["id"], None) != fingerprint:
                                self._remove(db, item["id"], self.fts)
                                self._insert(db, item, views, fingerprint, self.fts)
                        for asset in present:
                            self._remove(db, asset, self.fts)
                        db.execute("SELECT body FROM docs LIMIT 1")
                        return
            except sqlite3.DatabaseError:
                pass  # Only a derived index. Recreate it from the same validated records.
        self.rebuild(records)

    def update(self, item, views):
        with self.connect() as db:
            self._remove(db, item["id"], self.fts)
            self._insert(db, item, views, signature(item, views), self.fts)

    def references(self, asset):
        with self.connect() as db:
            return [
                r[0]
                for r in db.execute(
                    "SELECT output FROM links JOIN assets ON output=id WHERE source=? ORDER BY created DESC,id",
                    (asset,),
                )
            ]

    def pair_count(self, pair):
        if not pair:
            return 0
        with self.connect() as db:
            return db.execute("SELECT count(*) FROM assets WHERE prompt_id=?", (pair,)).fetchone()[0]

    def facets(self):
        with self.connect() as db:
            return dict(
                prompts=db.execute("SELECT count(DISTINCT prompt_id) FROM assets").fetchone()[0],
                total=db.execute("SELECT count(*) FROM assets").fetchone()[0],
                favorites=db.execute("SELECT count(*) FROM assets WHERE favorite").fetchone()[0],
                counts=dict(db.execute("SELECT project,count(*) FROM docs GROUP BY project")),
                types=dict(db.execute("SELECT type,count(*) FROM assets GROUP BY type")),
                collections=[
                    dict(project=p, name=name, count=n)
                    for p, name, n in db.execute(
                        "SELECT project,collection,count(*) FROM docs WHERE collection!='' "
                        "GROUP BY project,collection ORDER BY project,collection"
                    )
                ],
                models=[
                    r[0]
                    for r in db.execute(
                        "SELECT DISTINCT model FROM assets WHERE model!='' ORDER BY model"
                    )
                ],
                clips=[r[0] for r in db.execute("SELECT DISTINCT clip FROM cues ORDER BY clip")],
            )

    def find(
        self,
        *,
        q="",
        field="all",
        project=None,
        collection="",
        kind="",
        usage="",
        character="",
        scene="",
        profile="",
        model="",
        favorite=False,
        limit=50,
        offset=0,
        clip="",
        at=None,
        tolerance=0.1,
        order="new",
        owner_only=False,
    ):
        numeric(limit, 1, 100, "分页大小", True)
        numeric(offset, 0, 2**31 - 1, "分页起点", True)
        if field not in FIELDS or order not in ("new", "old", "title"):
            raise ValueError("未知的搜索字段或排序方式")
        term = norm(text(q, 1024, False))
        conditions, params = [], []
        if owner_only:
            conditions.append("d.priority=0")
        if usage == "background":
            conditions.append("a.type NOT IN ('voice','narration')")
            usage = ""
        for column, value in (
            ("d.project", project),
            ("d.collection", collection or None),
            ("a.kind", kind or None),
            ("a.type", usage or None),
            ("a.actor", norm(text(character, 32)) if character else None),
            ("a.scene", scene or None),
            ("a.profile", profile or None),
            ("a.model", model or None),
        ):
            if value is not None:
                conditions.append(column + "=?")
                params.append(text(value, 512 if column == "a.model" else 80, False))
        if favorite:
            conditions.append("a.favorite=1")
        terms = term.split() if field == "all" else ([term] if term else [])
        if len(terms) > 30:
            raise ValueError("请减少关键词数量，或按提示词原文检索")
        for term in dict.fromkeys(terms):
            if field in ("seed", "id", "batch", "sha256", "prompt_id", "revision", "weights_sha256"):
                conditions.append(f"a.{FIELDS[field]}=?")
                params.append(term)
            elif field == "all" and re.fullmatch(r"[a-f0-9]{20}|[a-f0-9]{40}|[a-f0-9]{64}", term):
                conditions.append(
                    "(a.id=? OR a.batch=? OR a.sha256=? OR a.revision=? OR a.weights_sha256=? OR instr(d.body,?)>0)"
                )
                params.extend([term] * 6)
            elif field == "all" and re.fullmatch(r"0|[1-9][0-9]{0,9}", term):
                conditions.append("(a.seed=? OR instr(d.body,?)>0)")
                params.extend([term, term])
            else:
                if self.fts and len(term) >= 3:
                    conditions.append("d.rowid IN (SELECT rowid FROM words WHERE words MATCH ?)")
                    params.append('"' + term.replace('"', '""') + '"')
                elif self.fts and len(term) == 2 and all(HAN.match(c) for c in term):
                    conditions.append("d.rowid IN (SELECT rowid FROM han WHERE han MATCH ?)")
                    params.append('"' + term + '"')
                conditions.append(f"instr(d.{FIELDS[field]},?)>0")
                params.append(term)
        if clip or at is not None:
            part = "d.rowid IN (SELECT doc FROM cues WHERE clip=?"
            params.append(norm(text(clip, 120)))
            if at is not None:
                numeric(at, 0, 1e8, "事件时间")
                numeric(tolerance, 0, 120, "允许误差")
                part += " AND (moment IS NULL OR moment BETWEEN ? AND ?)"
                params.extend([at - tolerance, at + tolerance])
            conditions.append(part + ")")
        where = " AND ".join(conditions) if conditions else "1"
        # A matching secondary project can win, but an asset only appears once.
        filtered = " FROM docs d JOIN assets a ON a.id=d.asset WHERE " + where + " GROUP BY a.id"
        sort = {"new": "a.created DESC", "old": "a.created ASC", "title": "d.body"}[order]
        with self.connect() as db:
            total = db.execute("SELECT count(*) FROM (SELECT a.id" + filtered + ")", params).fetchone()[
                0
            ]
            rows = db.execute(
                "SELECT a.id,min(d.priority),"
                "(SELECT count(*) FROM links WHERE source=a.id)"
                + filtered
                + " ORDER BY "
                + sort
                + ",a.id LIMIT ? OFFSET ?",
                [*params, limit, offset],
            ).fetchall()
        return total, rows
