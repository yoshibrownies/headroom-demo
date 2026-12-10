"""What Headroom keeps on this computer, for the Profile page: what you tell Headroom (the details
file), and each kind of thing kept, to view, export or delete (docs/specs/2026-12-06-platform-framework.md
section 5.3). The memory facade only reads; the files the app writes go through here.

Everything stays in the data folder (`~/.headroom`) and is never sent anywhere. Only the kinds
named in `KINDS` can be viewed, exported or deleted, by their id: never a path from the address,
and nothing outside the data folder (a link is removed, never followed).

The store and Headroom's copies of Claude Code's logs are one kind ("history"): the reader writes
new log lines into its copies at the place it had reached, so deleting the copies alone would
leave them broken. Deleting the history means the next ingest (`headroom ingest`, or any page
that reads the logs, such as Analytics) reads back whatever Claude Code itself still keeps (an
open question: whether delete should also stop ingest).
"""

from __future__ import annotations

import json
import os
import shutil
import sqlite3
import tempfile
import zipfile
from contextlib import closing
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import IO

from headroom.web import saved

DETAILS_FILE = "profile-details.json"
MAX_DETAIL_CHARS = 200

# What you tell Headroom: placeholders until the founders choose the fields (spec section 7).
# (key, label, hint)
DETAILS = (
    ("experience", "Experience level", "For example: new to coding, a few years, professional"),
    ("languages", "Main languages", "For example: Python, TypeScript"),
    ("projects", "Kind of projects", "For example: web apps, data analysis, a course project"),
)
DETAIL_KEYS = tuple(k for k, _, _ in DETAILS)


@dataclass(frozen=True)
class Kind:
    id: str
    title: str
    about: str
    paths: tuple[str, ...]  # names inside the data folder

    @property
    def single_json(self) -> bool:
        return len(self.paths) == 1 and self.paths[0].endswith(".json")


KINDS = (
    Kind(
        "history",
        "Your history",
        "Your prompts and their scores, and Headroom's copies of Claude Code's full logs: Claude's "
        "replies and everything its tools read and ran, which can include secrets. "
        "After a delete, the next ingest (headroom ingest, or opening Home or Analytics) reads back "
        "whatever Claude Code still keeps, unless collecting is paused (above).",
        ("headroom.db", "headroom.db-wal", "headroom.db-shm", "raw", "vectors.db", "vectors.db.damaged"),
    ),
    Kind(
        "snapshot",
        "What the mod reads at Enter",
        "The points you usually miss, overall and per project. Counts and point names only. "
        "The next ingest writes it again.",
        ("snapshot.json",),
    ),
    Kind(
        "mod-log",
        "What the mod did",
        "Its holds, tips and nudges, and what you did next. Scores and point names, no prompt text.",
        ("mod-log",),
    ),
    Kind(
        "nudge-catalog",
        "The nudge catalog",
        "The nudges the mod can show. Every ingest copies it again from Headroom.",
        ("nudges.json",),
    ),
    Kind(
        "search-model",
        "Search's meaning model",
        "Only there if you downloaded it (headroom search --get-model).",
        ("models",),
    ),
    Kind(
        "plan-prompts",
        "Prompts built on Plan and build",
        f"The last {saved.MAX_PROMPTS} prompts you built, with their scores. Your own words.",
        (saved.PROMPTS_FILE,),
    ),
    Kind(
        "advice",
        "The advisor's advice",
        "The habits the Advisor found and the next step for each, worked out from your own numbers "
        "with fixed wording (no AI, nothing sent). Counts, point names and project names only. Written again each "
        "time the Advisor runs.",
        ("advice.json",),
    ),
    Kind("profile-details", "What you tell Headroom", "The details in the form above.", (DETAILS_FILE,)),
    Kind(
        "tour-level",
        "Your answer to the mod's tour",
        "The level you picked in the tour (how long you have used AI, and how well), which weights "
        "the mod's score, and a note that the tour was shown. After a delete the tour shows again.",
        ("profile.json", "tour-seen"),
    ),
    Kind(
        "app-log",
        "The app's log",
        "When this app started and stopped, and any errors. No prompt text. While the app runs, "
        "a delete empties it.",
        ("app.log",),
    ),
)
# "Delete everything" is confirmed by typing these words on Profile (privacy checklist, gap 3).
# It deletes every kind above, never the installed mod (claude-mod) or the app's address (app.json).
DELETE_ALL_WORDS = "delete everything"
BY_ID = {k.id: k for k in KINDS}

# Written into an export zip when the store could not be copied, so a zip without it never looks whole.
STORE_MISSING = (
    "Headroom could not copy its store ({names}) into this export: the file is damaged or could "
    "not be read. Everything else Headroom keeps is here.\n"
)
STORE_TABLES = ("sessions", "prompts", "prompt_scores", "turns", "events", "limit_hits")


# ---------- what you tell Headroom ----------


def load_details(data: Path) -> dict[str, str]:
    """The details, every field present ("" when not given)."""
    try:
        body = json.loads((data / DETAILS_FILE).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        body = {}
    if not isinstance(body, dict):
        body = {}
    return {k: v if isinstance(v := body.get(k), str) else "" for k in DETAIL_KEYS}


def clean_details(body: object) -> dict[str, str] | None:
    """The posted details, or None if they are not the known fields as short text."""
    if not isinstance(body, dict) or not set(body) <= set(DETAIL_KEYS):
        return None
    out = {}
    for k in DETAIL_KEYS:
        v = body.get(k, "")
        if not isinstance(v, str) or len(v) > MAX_DETAIL_CHARS:
            return None
        out[k] = " ".join(v.split())  # one line each
    return out


def save_details(data: Path, details: dict[str, str]) -> dict[str, str]:
    """Keeps the details (readable by this user only); all fields empty removes the file."""
    if not any(details.values()):
        (data / DETAILS_FILE).unlink(missing_ok=True)
        return load_details(data)
    _write_json(data, DETAILS_FILE, {**details, "saved_at": datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")})
    return load_details(data)


def _write_json(data: Path, name: str, body: object) -> None:
    data.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=data, prefix=f".{name}-", suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(body, f, indent=1)
        os.chmod(tmp, 0o600)
        os.replace(tmp, data / name)
    except BaseException:
        Path(tmp).unlink(missing_ok=True)
        raise


# ---------- the kinds kept ----------


def _inside(data: Path, name: str) -> Path | None:
    """`data/name` if it is there and inside the data folder (links count as there, not followed)."""
    path = data / name
    if not (path.is_symlink() or path.exists()):
        return None
    if path.parent.resolve() != data.resolve():
        return None
    return path


def _files(path: Path) -> list[Path]:
    if path.is_symlink() or path.is_file():
        return [path] if path.is_file() and not path.is_symlink() else []
    return sorted(p for p in path.rglob("*") if p.is_file() and not p.is_symlink())


def _size(paths: list[Path]) -> int:
    return sum(p.stat().st_size for p in paths)


def listing(data: Path) -> list[dict]:
    """Every kind, numbered, with whether it is there, how many files and how big."""
    rows = []
    for n, kind in enumerate(KINDS, start=1):
        files = [f for name in kind.paths if (p := _inside(data, name)) for f in _files(p)]
        rows.append(
            {
                "id": kind.id,
                "number": f"{n:02d}",
                "title": kind.title,
                "about": kind.about,
                "present": bool(files),
                "files": len(files),
                "bytes": _size(files),
            }
        )
    return rows


def view(data: Path, kind_id: str) -> dict | None:
    """What one kind holds, to read on the page: a JSON file's content, the store's row counts,
    a folder's files. None if there is no such kind."""
    kind = BY_ID.get(kind_id)
    if kind is None:
        return None
    if kind.single_json:
        path = _inside(data, kind.paths[0])
        if path is None or path.is_symlink() or not path.is_file():
            return {"id": kind.id, "present": False}
        try:
            content = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            content = None
        return {"id": kind.id, "present": True, "content": content}
    out: dict = {"id": kind.id, "present": False, "parts": []}
    for name in kind.paths:
        path = _inside(data, name)
        if path is None:
            continue
        files = _files(path)
        part = {"name": name, "files": len(files), "bytes": _size(files)}
        if name == "headroom.db":
            part["rows"] = _row_counts(path)
        out["parts"].append(part)
        out["present"] = out["present"] or bool(files)
    return out


def _row_counts(db: Path) -> dict[str, int | None]:
    try:
        conn = sqlite3.connect(f"{db.resolve().as_uri()}?mode=ro", uri=True)
    except sqlite3.Error:
        return {}
    counts: dict[str, int | None] = {}
    with closing(conn):
        for table in STORE_TABLES:
            try:
                counts[table] = conn.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0]  # noqa: S608 (fixed names)
            except sqlite3.Error:
                counts[table] = None
    return counts


def export(data: Path, kind_id: str | None = None) -> tuple[IO[bytes], str, str] | None:
    """One kind (or everything, with None) as a download: (file, name, type). A single JSON file
    as it is; anything else as a zip. None if there is no such kind or nothing to export."""
    kinds = KINDS if kind_id is None else (BY_ID[kind_id],) if kind_id in BY_ID else None
    if kinds is None:
        return None
    if len(kinds) == 1 and kinds[0].single_json:
        path = _inside(data, kinds[0].paths[0])
        if path is None or path.is_symlink() or not path.is_file():
            return None
        return open(path, "rb"), kinds[0].paths[0], "application/json"  # noqa: SIM115 (send_file closes it)
    out = tempfile.TemporaryFile()  # noqa: SIM115 (send_file closes it)
    wrote = False
    missing: list[str] = []
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED, compresslevel=1) as z:
        for kind in kinds:
            for name in kind.paths:
                if name in ("headroom.db-wal", "headroom.db-shm"):
                    continue  # the store goes in as one consistent copy
                path = _inside(data, name)
                if path is None:
                    continue
                if name == "headroom.db":
                    if path.is_symlink() or not _add_store(z, data, path, f"{kind.id}/{name}"):
                        missing.append(f"{kind.id}/{name}")
                    else:
                        wrote = True
                    continue
                for f in _files(path):
                    z.write(f, f"{kind.id}/{f.relative_to(data).as_posix()}")
                    wrote = True
        if missing:
            z.writestr("README.txt", STORE_MISSING.format(names=", ".join(missing)))
            wrote = True
    if not wrote:
        out.close()
        return None
    out.seek(0)
    return out, f"headroom-{kind_id or 'everything'}.zip", "application/zip"


def _add_store(z: zipfile.ZipFile, data: Path, db: Path, arcname: str) -> bool:
    """The store as one consistent file (SQLite's backup), even while an ingest writes it. The copy
    is made inside the data folder, so a copy left by a crash is never anywhere else."""
    with tempfile.TemporaryDirectory(dir=data, prefix=".export-") as tmp:
        copy = Path(tmp) / "headroom.db"
        try:
            with closing(sqlite3.connect(f"{db.resolve().as_uri()}?mode=ro", uri=True)) as src, closing(
                sqlite3.connect(copy)
            ) as dst:
                src.backup(dst)
        except sqlite3.Error:
            return False
        z.write(copy, arcname)
    return True


def delete(data: Path, kind_id: str) -> bool | None:
    """Deletes one kind. True if anything was deleted, False if nothing was there, None if there
    is no such kind. Only inside the data folder; a link is removed, never followed."""
    kind = BY_ID.get(kind_id)
    if kind is None:
        return None
    deleted = False
    for name in kind.paths:
        path = _inside(data, name)
        if path is None:
            continue
        if path.is_symlink() or path.is_file():
            try:
                path.unlink()
            except PermissionError:
                # On Windows the running app holds app.log open: empty it instead.
                path.write_bytes(b"")
        else:
            shutil.rmtree(path)
        deleted = True
    return deleted


def delete_all(data: Path) -> bool:
    """Deletes every kind. True if anything was deleted."""
    results = [delete(data, kind.id) for kind in KINDS]
    return any(results)
