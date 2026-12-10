"""Read Claude Code's logs into Headroom's store, a little at a time.

Ported from Pompy's `ingest.py` (3 Dec). How it works:

- **Only new lines.** Each log only ever grows, so the reader remembers how many bytes of each
  file it has read and next time reads only the new, complete lines. A half-written last line
  is left for the next run. A file that shrank is re-read from the start.
- **Raw copies (Sam, 3 Dec: keep them).** Claude Code deletes old logs (about 30 days by
  default), so every log is also copied byte for byte into `~/.headroom/raw/`. `rebuild()`
  recreates the whole store from those copies, even after Claude Code has deleted the originals.
- **The mod's snapshot.** Every run ends by writing `snapshot.json` (`memory/snapshot.py`): the
  points this user usually misses, so the mod can name them first. A failed write never fails a run.
- **Sub-agents.** A helper's log (`<chat>/subagents/*.jsonl`) is not the user's prompts, but its
  token counts are spent for the user's chat, so they are saved under that chat.
- **Sandbox tests are left out (5 Dec).** `mod/sandbox-test.sh` runs real, scripted chats in a
  temp folder named `headroom-sandbox-XXXXXX`. They are tests, not the user's work, so they are
  never stored, scored or copied to `raw/` (`store.is_sandbox_chat`), even when an ingest runs
  while a test is going. A sandbox chat found in an older store or in raw copies goes when the
  store is rebuilt.

Changes from Pompy: sub-agent logs get raw copies too (so a rebuild needs nothing from the old
store); files are read as bytes and decoded as UTF-8 on every OS; bookkeeping keys are paths
relative to the logs folder, so the same keys work for the originals and the raw copies; no
excerpts or episode cards are built.
"""

from __future__ import annotations

import json
import os
import sqlite3
import json
import threading
from collections import Counter
from contextlib import contextmanager
from datetime import UTC, datetime
from dataclasses import dataclass, field
from pathlib import Path

from headroom import platform, store
from headroom.ingest.parse import parse_agent_reply, parse_record
from headroom.memory import snapshot
from headroom.rubric.history import score_history

_LOCK = threading.Lock()  # one run at a time inside this app (the page can ask twice at once)
# Pause collecting (Profile; privacy checklist gap 1): while this file is in the data folder,
# ingest reads nothing, so a deleted history does not come back. A setting, not something kept.
PAUSE_FILE = "paused.json"


@dataclass
class Report:
    files_seen: int = 0
    files_read: int = 0
    bytes_read: int = 0
    bad_lines: int = 0
    new: Counter = field(default_factory=Counter)  # prompt, turn, event, session, duplicate
    scored: int = 0  # typed prompts given a rubric score in this run
    sandbox: int = 0  # log files from mod/sandbox-test.sh left out in this run
    paused: bool = False  # collecting is paused: nothing was read


def is_paused(data: Path | None = None) -> bool:
    """True while collecting is paused. Any pause file counts, even one that cannot be read:
    a fault errs towards collecting less."""
    return ((data or data_dir()) / PAUSE_FILE).exists()


def set_paused(data: Path | None, paused: bool) -> None:
    """Turn collecting off (paused) or back on. Lasts until it is turned back on."""
    path = (data or data_dir()) / PAUSE_FILE
    if paused:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps({"paused_since": datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")}) + "\n")
    else:
        path.unlink(missing_ok=True)


@contextmanager
def running():
    """Held while an ingest runs: a delete waits for it, so a run cannot write back what was
    just deleted. One process only (a `headroom ingest` in a terminal is another process)."""
    with _LOCK:
        yield


def source_dir() -> Path:
    """Claude Code's `projects` folder (read-only). `HEADROOM_SOURCE` overrides it (tests);
    otherwise `CLAUDE_CONFIG_DIR` moves it, as it does for Claude Code."""
    if os.environ.get("HEADROOM_SOURCE"):
        return Path(os.environ["HEADROOM_SOURCE"]).expanduser()
    base = os.environ.get("CLAUDE_CONFIG_DIR")
    return (Path(base).expanduser() if base else platform.claude_dir()) / "projects"


def data_dir() -> Path:
    """Headroom's own folder: the store and the raw copies. `HEADROOM_DATA` overrides it."""
    if os.environ.get("HEADROOM_DATA"):
        return Path(os.environ["HEADROOM_DATA"]).expanduser()
    return platform.data_dir()


def ingest(source: Path | None = None, data: Path | None = None, copy_raw: bool = True) -> Report:
    """Read new log lines from `source` into `data/headroom.db` (and copy them to `data/raw/`),
    then write `data/snapshot.json`, the small file the mod reads."""
    data = data or data_dir()
    with _LOCK:
        if is_paused(data):
            return Report(paused=True)
        report = _ingest(source or source_dir(), data, copy_raw)
        _refresh_snapshot(data)
        return report


def _ingest(source: Path, data: Path, copy_raw: bool) -> Report:
    db = data / store.DB_NAME
    conn = store.connect(db)
    if store.needs_rebuild(conn):  # made by an older Headroom
        conn.close()
        if copy_raw and (data / "raw").exists():
            _delete_db(db)  # re-derive everything from the raw copies, then continue below
            _ingest(data / "raw", data, copy_raw=False)
        else:
            _delete_db(db)
        conn = store.connect(db)
    report = Report()
    try:
        if source.is_dir():
            sandbox_chats: set[str] = set()  # chats left out in this run (their helpers go too)
            for path in sorted(source.glob("*/*.jsonl")):
                report.files_seen += 1
                _read_chat_log(conn, source, path, data, copy_raw, report, sandbox_chats)
            for path in sorted(source.glob("*/*/subagents/*.jsonl")):
                _read_agent_log(conn, source, path, data, copy_raw, report, sandbox_chats)
            _count_subagents(conn, source)
        report.scored = score_history(conn)  # the rubric's verdict on each new typed prompt
        conn.commit()
    finally:
        conn.close()
    return report


def rebuild(data: Path | None = None) -> Report:
    """Recreate the store from the raw copies alone (works after Claude Code's clean-up).

    The bookkeeping keys are relative paths, so the next normal run carries on where each raw
    copy ends instead of re-reading everything.
    """
    data = data or data_dir()
    with _LOCK:
        _delete_db(data / store.DB_NAME)
        report = _ingest(data / "raw", data, copy_raw=False)
        _refresh_snapshot(data)
        return report


def _refresh_snapshot(data: Path) -> None:
    """Write the snapshot the mod reads (`memory/snapshot.py`) from the freshly scored store.
    `refresh` never raises: a snapshot that cannot be written never fails the ingest."""
    snapshot.refresh(data)


def _delete_db(db: Path) -> None:
    for suffix in ("", "-wal", "-shm"):
        Path(f"{db}{suffix}").unlink(missing_ok=True)
    # Search's vectors come from the store's prompts: they go with it (memory/search.py).
    (db.parent / "vectors.db").unlink(missing_ok=True)


def _key(source: Path, path: Path) -> str:
    """`<project folder>/<chat>.jsonl`, the same for the original log and its raw copy."""
    return path.relative_to(source).as_posix()


def _read_chat_log(
    conn: sqlite3.Connection,
    source: Path,
    path: Path,
    data: Path,
    copy_raw: bool,
    report: Report,
    sandbox_chats: set[str],
) -> None:
    key = _key(source, path)
    try:
        size = path.stat().st_size
    except OSError:
        return
    row = conn.execute("SELECT offset, size FROM files WHERE source_path = ?", (key,)).fetchone()
    offset = row["offset"] if row else 0
    if row and size == row["size"]:
        return  # unchanged since last run

    session_id = path.stem
    raw_path = data / "raw" / key if copy_raw else path
    if size < offset:
        # The file shrank (rewritten). Forget what it gave and start over.
        store.forget_session(conn, session_id)
        offset = 0

    try:
        with path.open("rb") as f:
            f.seek(offset)
            chunk = f.read(size - offset)
    except OSError:
        return
    end = chunk.rfind(b"\n")
    chunk = chunk[: end + 1] if end >= 0 else b""  # leave a half-written last line for later
    records = list(_records(chunk, report))

    if chunk and _is_sandbox(records, path.parent.name):
        # A sandbox test chat: no raw copy, nothing stored, and anything read before goes.
        store.forget_chat(conn, session_id)
        sandbox_chats.add(session_id)
        report.sandbox += 1
    else:
        if copy_raw and chunk:
            _copy_raw(path, raw_path, offset, chunk)
        for record in records:
            for item in parse_record(record, session_id):
                report.new[store.save(conn, item)] += 1

    new_offset = offset + len(chunk)
    conn.execute(
        """INSERT INTO files VALUES (?,?,?,?,?)
           ON CONFLICT(source_path) DO UPDATE SET offset = excluded.offset, size = excluded.size,
                                                  raw_path = excluded.raw_path""",
        (key, str(raw_path), session_id, new_offset, new_offset),
    )
    report.files_read += 1
    report.bytes_read += len(chunk)


def _copy_raw(path: Path, raw_path: Path, offset: int, chunk: bytes) -> None:
    """Put `chunk` at byte `offset` of the raw copy. Writing at the position (not appending)
    means doing it twice gives the same file, so two runs at once can never double a line."""
    raw_path.parent.mkdir(parents=True, exist_ok=True)
    have = raw_path.stat().st_size if raw_path.exists() else 0
    if offset == 0:
        raw_path.write_bytes(chunk)
    elif have < offset:  # raw copy missing or short: copy everything up to here
        with path.open("rb") as f:
            raw_path.write_bytes(f.read(offset + len(chunk)))
    else:
        with raw_path.open("r+b") as out:
            out.seek(offset)
            out.write(chunk)
            out.truncate()


def _read_agent_log(
    conn: sqlite3.Connection,
    source: Path,
    path: Path,
    data: Path,
    copy_raw: bool,
    report: Report,
    sandbox_chats: set[str],
) -> None:
    """A sub-agent's token counts, filed under its chat. Re-read whole when it changes (every
    write is repeat-safe); unchanged files are skipped."""
    key = _key(source, path)
    try:
        content = path.read_bytes()
    except OSError:
        return
    seen = conn.execute("SELECT size FROM agent_files WHERE path = ?", (key,)).fetchone()
    if seen and seen[0] == len(content):
        return
    end = content.rfind(b"\n")
    content = content[: end + 1] if end >= 0 else b""
    chat_id, agent_id = path.parent.parent.name, path.stem
    records = list(_records(content, report))
    if chat_id in sandbox_chats or (content and _is_sandbox(records, path.parent.parent.parent.name)):
        conn.execute("DELETE FROM agent_turns WHERE session_id = ?", (chat_id,))
        report.sandbox += 1
    else:
        if copy_raw and content:
            raw_path = data / "raw" / key
            raw_path.parent.mkdir(parents=True, exist_ok=True)
            raw_path.write_bytes(content)
        for record in records:
            turn = parse_agent_reply(record, chat_id)
            if turn:
                store.save_agent_turn(conn, turn, agent_id)
    conn.execute("INSERT OR REPLACE INTO agent_files VALUES (?, ?)", (key, len(content)))


def _is_sandbox(records: list, log_folder: str) -> bool:
    """A chat (or helper) log from mod/sandbox-test.sh, by the folders its records name."""
    cwds = [r.get("cwd") for r in records if isinstance(r, dict)]
    return store.is_sandbox_chat(cwds, log_folder)


def _records(chunk: bytes, report: Report):
    """Each complete line as a JSON record; lines that aren't valid JSON are counted and skipped."""
    for line in chunk.splitlines():
        if not line.strip():
            continue
        try:
            yield json.loads(line.decode("utf-8", errors="replace"))
        except ValueError:
            report.bad_lines += 1


def _count_subagents(conn: sqlite3.Connection, source: Path) -> None:
    """How many sub-agent runs each chat started."""
    for session_dir in source.glob("*/*/subagents"):
        n = len(list(session_dir.glob("*.jsonl")))
        conn.execute(
            "UPDATE sessions SET subagent_files = MAX(subagent_files, ?) WHERE session_id = ?",
            (n, session_dir.parent.name),
        )


def summary(data: Path | None = None) -> dict:
    """Totals across the whole store, for `headroom ingest`. Counts only, never prompt text."""
    data = data or data_dir()
    conn = store.connect(data / store.DB_NAME)
    try:

        def one(sql: str):
            return conn.execute(sql).fetchone()[0]

        return {
            "chats": one("SELECT COUNT(*) FROM sessions"),
            "projects": one("SELECT COUNT(DISTINCT project_key) FROM sessions"),
            "prompts": one("SELECT COUNT(*) FROM prompts"),
            "scored": one("SELECT COUNT(*) FROM prompt_scores"),
            "replies": one("SELECT COUNT(*) FROM turns"),
            "sub_agent_replies": one("SELECT COUNT(*) FROM agent_turns"),
            "first": one("SELECT MIN(first_ts) FROM sessions"),
            "last": one("SELECT MAX(last_ts) FROM sessions"),
        }
    finally:
        conn.close()
