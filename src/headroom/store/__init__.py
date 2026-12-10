"""Headroom's store: one SQLite file, `~/.headroom/headroom.db`, on the user's computer only.

Ported from Pompy's `store.py` (3 Dec), trimmed to what Headroom uses now (Sam, 3 Dec):
chats, prompts, token counts of each reply (the user's chat and its sub-agents), events, and the
reader's bookkeeping, and each typed prompt's rubric score. Claude's reply text, tool-call lists
and search indexes are not stored: of a reply's text, only whether it ended with a question. Anything left out can be added later: bump `SCHEMA_VERSION` and the store is rebuilt from
the raw log copies in `~/.headroom/raw`.

Every write can be repeated safely: reading the same record twice never counts it twice.
"""

from __future__ import annotations

import hashlib
import re
import sqlite3
from pathlib import Path, PurePosixPath, PureWindowsPath

from headroom.ingest.parse import Event, Item, LimitHit, Prompt, SessionInfo, Turn

DB_NAME = "headroom.db"

# Bump when the tables OR the parsing rules change: older stores are rebuilt from the raw copies.
SCHEMA_VERSION = 5  # 1: first Headroom store (port of Pompy's, 3 Dec)
# 2: turns.ends_question and the prompt_scores table (rubric engine, 4 Dec)
# 3: a Claude Code worktree's chats count toward its repository's project (5 Dec)
# 4: chats run by mod/sandbox-test.sh are left out (5 Dec): see `is_sandbox_cwd`
# 5: usage-limit hits are kept, in their own `limit_hits` table (6 Dec). A new table, not new
#    columns, so the tables a Headroom one version older writes to keep their shape. (Such a
#    Headroom still skips limit records in the lines it reads.)

SCHEMA = """
CREATE TABLE IF NOT EXISTS sessions (  -- one row per chat
    session_id     TEXT PRIMARY KEY,
    project_key    TEXT,              -- short hash of the folder path (safe to share)
    project_name   TEXT,              -- folder name (stays on this computer)
    cwd            TEXT,              -- full folder path
    entrypoint     TEXT,              -- cli | claude-desktop | claude-vscode | ...
    version        TEXT,
    title          TEXT,
    first_ts       TEXT,
    last_ts        TEXT,
    subagent_files INTEGER DEFAULT 0
);
CREATE TABLE IF NOT EXISTS prompts (  -- what the user sent (the rubric scores these)
    id          INTEGER PRIMARY KEY,
    uuid        TEXT NOT NULL UNIQUE,
    session_id  TEXT NOT NULL,
    ts          TEXT,                 -- UTC ISO-8601, as Claude Code wrote it
    kind        TEXT NOT NULL,        -- typed | command | bash | suggestion
    source      TEXT,
    text        TEXT NOT NULL,        -- everything sent, pasted text included
    own_text    TEXT NOT NULL,        -- only the user's own words (pasted blocks removed)
    char_len    INTEGER,
    word_len    INTEGER,
    has_paste   INTEGER,
    has_image   INTEGER,
    parent_uuid TEXT
);
CREATE TABLE IF NOT EXISTS turns (  -- each reply in the user's chat: token counts only
    message_id            TEXT PRIMARY KEY,
    session_id            TEXT NOT NULL,
    ts                    TEXT,
    model                 TEXT,
    effort                TEXT,
    input_tokens          INTEGER,
    output_tokens         INTEGER,
    cache_read_tokens     INTEGER,
    cache_creation_tokens INTEGER,
    cache_write_1h_tokens INTEGER,
    ends_question         INTEGER  -- NULL: no text; 1: its text ended with a question; 0: not
);
CREATE TABLE IF NOT EXISTS agent_turns (  -- each reply by a sub-agent: token counts only
    message_id            TEXT PRIMARY KEY,
    session_id            TEXT NOT NULL,  -- the chat that started the sub-agent
    agent_id              TEXT,           -- which sub-agent run (its log file's name)
    ts                    TEXT,
    model                 TEXT,
    input_tokens          INTEGER,
    output_tokens         INTEGER,
    cache_read_tokens     INTEGER,
    cache_creation_tokens INTEGER,
    cache_write_1h_tokens INTEGER
);
CREATE TABLE IF NOT EXISTS agent_files (path TEXT PRIMARY KEY, size INTEGER);
CREATE TABLE IF NOT EXISTS events (  -- interrupt | tool_rejected | compaction
    uuid       TEXT NOT NULL,
    session_id TEXT NOT NULL,
    ts         TEXT,
    kind       TEXT NOT NULL,
    PRIMARY KEY (uuid, kind)
);
CREATE TABLE IF NOT EXISTS limit_hits (  -- Claude Code said a usage limit was reached
    uuid       TEXT PRIMARY KEY,
    session_id TEXT NOT NULL,
    ts         TEXT,
    limit_name TEXT NOT NULL,     -- Claude Code's rateLimitType (five_hour, seven_day, ...) or unknown
    resets_at  INTEGER            -- when the limit resets: seconds since 1970 (UTC); NULL if not given
);
CREATE TABLE IF NOT EXISTS files (  -- the reader's bookkeeping: how far each log was read
    source_path TEXT PRIMARY KEY,
    raw_path    TEXT,
    session_id  TEXT,
    offset      INTEGER NOT NULL,
    size        INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS prompt_scores (  -- the rubric's verdict on each typed prompt
    uuid          TEXT PRIMARY KEY,   -- prompts.uuid
    session_id    TEXT NOT NULL,
    rules_version INTEGER NOT NULL,   -- rules.json version used; re-scored when it changes
    verdict       TEXT NOT NULL,      -- bypass | pass | hold | nudge | silent
    role          TEXT NOT NULL,      -- reply | vague_rejection | quick_ask | task
    is_complex    INTEGER,
    met           INTEGER,            -- points met (NULL when not scored)
    score10       REAL,
    goal INTEGER, "where" INTEGER, context INTEGER, done INTEGER,
    example INTEGER, constraints INTEGER, plan INTEGER,
    where_found   INTEGER,            -- named file exists in the chat's folder (NULL: not checked)
    evidence      TEXT                -- JSON: the words that met each point
);
CREATE INDEX IF NOT EXISTS idx_prompts_session ON prompts(session_id);
CREATE INDEX IF NOT EXISTS idx_prompts_ts ON prompts(ts);
CREATE INDEX IF NOT EXISTS idx_turns_session ON turns(session_id);
CREATE INDEX IF NOT EXISTS idx_agent_turns_session ON agent_turns(session_id);
"""

_PER_CHAT_TABLES = ("prompts", "turns", "events", "limit_hits", "prompt_scores")  # rebuilt when a chat's log is re-read


def connect(db_path: Path) -> sqlite3.Connection:
    """Open (or create) the store. An older store is left alone until it is rebuilt."""
    db_path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(db_path)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")
    is_new = not conn.execute("SELECT 1 FROM sqlite_master WHERE name = 'prompts'").fetchone()
    if is_new:
        conn.executescript(SCHEMA)
        conn.execute(f"PRAGMA user_version = {SCHEMA_VERSION}")
    elif not needs_rebuild(conn):
        conn.executescript(SCHEMA)
    return conn


def needs_rebuild(conn: sqlite3.Connection) -> bool:
    """True when the store was made by an older Headroom and must be rebuilt from raw copies."""
    return conn.execute("PRAGMA user_version").fetchone()[0] < SCHEMA_VERSION


def project_key(cwd: str) -> str:
    return _digest(str(project_path(cwd)))


def project_name(cwd: str) -> str:
    """The folder's name, for a macOS/Linux path or a Windows one (`C:\\Users\\dev\\shop`).
    A Claude Code worktree counts as its repository: see `project_path`."""
    return project_path(cwd).name or cwd


def project_path(cwd: str) -> PurePosixPath | PureWindowsPath:
    """The chat's folder, with a Claude Code worktree folded into its repository.

    Claude Code puts each worktree at `<repo>/.claude/worktrees/<name>`, and every chat there
    is work on `<repo>`. So that part of the path is dropped: `<repo>/.claude/worktrees/x`
    becomes `<repo>`, and `<repo>/.claude/worktrees/x/web` becomes `<repo>/web`, the same as
    a chat started in `<repo>/web`. Other folders are left as they are.
    """
    is_windows = "\\" in cwd or (len(cwd) > 1 and cwd[1] == ":")
    path = PureWindowsPath(cwd) if is_windows else PurePosixPath(cwd)
    parts = path.parts
    for i in range(len(parts) - 2, 0, -1):
        if parts[i] == ".claude" and parts[i + 1] == "worktrees" and i + 2 < len(parts):
            return type(path)(*parts[:i], *parts[i + 3:])
    return path


# mod/sandbox-test.sh runs its scripted chats in `mktemp -d .../headroom-sandbox-XXXXXX`
# (6 letters or digits). Those chats are tests, never the user's own work.
_SANDBOX_FOLDER = re.compile(r"headroom-sandbox-[A-Za-z0-9]{6}")
# Claude Code names a chat's log folder after its path with every other character turned
# into "-", so the sandbox's log folder ends in "-headroom-sandbox-XXXXXX".
_SANDBOX_LOG_FOLDER = re.compile(r"(?:.*-)?headroom-sandbox-[A-Za-z0-9]{6}")


def is_sandbox_cwd(cwd: str) -> bool:
    """True for a chat folder inside mod/sandbox-test.sh's temp folder (any folder on the path
    named `headroom-sandbox-XXXXXX`), on macOS/Linux or Windows."""
    is_windows = "\\" in cwd or (len(cwd) > 1 and cwd[1] == ":")
    path = PureWindowsPath(cwd) if is_windows else PurePosixPath(cwd)
    return any(_SANDBOX_FOLDER.fullmatch(part) for part in path.parts)


def is_sandbox_chat(cwds, log_folder: str) -> bool:
    """Whether a chat log is a sandbox test, from the folders its records name (`cwds`) or,
    when none is named, from its log folder's name. The ingest and `analytics/logs.py` both
    use this one rule, so sandbox chats are never stored, scored or shown."""
    cwds = [c for c in cwds if isinstance(c, str) and c]
    if cwds:
        return any(is_sandbox_cwd(c) for c in cwds)
    return bool(_SANDBOX_LOG_FOLDER.fullmatch(log_folder))


def _digest(s: str) -> str:
    return hashlib.sha1(s.encode("utf-8")).hexdigest()[:12]


def save(conn: sqlite3.Connection, item: Item) -> str:
    """Write one parsed item from the user's chat. Returns its kind, for counting."""
    if isinstance(item, Prompt):
        cur = conn.execute(
            """INSERT OR IGNORE INTO prompts (uuid, session_id, ts, kind, source, text, own_text,
                   char_len, word_len, has_paste, has_image, parent_uuid)
               VALUES (?,?,?,?,?,?,?,?,?,?,?,?)""",
            (
                item.uuid,
                item.session_id,
                item.ts,
                item.kind,
                item.source,
                item.text,
                item.own_text,
                item.char_len,
                item.word_len,
                int(item.has_paste),
                int(item.has_image),
                item.parent_uuid,
            ),
        )
        return "prompt" if cur.rowcount else "duplicate"
    if isinstance(item, Turn):
        # One reply can arrive as several records with the same counts: keep the largest.
        conn.execute(
            """INSERT INTO turns VALUES (?,?,?,?,?,?,?,?,?,?,?)
               ON CONFLICT(message_id) DO UPDATE SET
                 ends_question = COALESCE(excluded.ends_question, turns.ends_question),
                 model = COALESCE(turns.model, excluded.model),
                 effort = COALESCE(turns.effort, excluded.effort),
                 input_tokens = MAX(turns.input_tokens, excluded.input_tokens),
                 output_tokens = MAX(turns.output_tokens, excluded.output_tokens),
                 cache_read_tokens = MAX(turns.cache_read_tokens, excluded.cache_read_tokens),
                 cache_creation_tokens =
                     MAX(turns.cache_creation_tokens, excluded.cache_creation_tokens),
                 cache_write_1h_tokens =
                     MAX(turns.cache_write_1h_tokens, excluded.cache_write_1h_tokens)""",
            (
                item.message_id,
                item.session_id,
                item.ts,
                item.model,
                item.effort,
                item.input_tokens,
                item.output_tokens,
                item.cache_read_tokens,
                item.cache_creation_tokens,
                item.cache_write_1h_tokens,
                item.ends_question,
            ),
        )
        return "turn"
    if isinstance(item, Event):
        cur = conn.execute(
            "INSERT OR IGNORE INTO events VALUES (?,?,?,?)",
            (item.uuid, item.session_id, item.ts, item.kind),
        )
        return "event" if cur.rowcount else "duplicate"
    if isinstance(item, LimitHit):
        cur = conn.execute(
            "INSERT OR IGNORE INTO limit_hits VALUES (?,?,?,?,?)",
            (item.uuid, item.session_id, item.ts, item.limit, item.resets_at),
        )
        return "limit_hit" if cur.rowcount else "duplicate"
    if isinstance(item, SessionInfo):
        cwd = item.cwd
        conn.execute(
            """INSERT INTO sessions (session_id, project_key, project_name, cwd, entrypoint,
                                     version, title, first_ts, last_ts)
               VALUES (?,?,?,?,?,?,?,?,?)
               ON CONFLICT(session_id) DO UPDATE SET
                 project_key = COALESCE(sessions.project_key, excluded.project_key),
                 project_name = COALESCE(sessions.project_name, excluded.project_name),
                 cwd = COALESCE(sessions.cwd, excluded.cwd),
                 entrypoint = COALESCE(sessions.entrypoint, excluded.entrypoint),
                 version = COALESCE(excluded.version, sessions.version),
                 title = COALESCE(excluded.title, sessions.title),
                 first_ts = MIN(COALESCE(sessions.first_ts, excluded.first_ts),
                                COALESCE(excluded.first_ts, sessions.first_ts)),
                 last_ts = MAX(COALESCE(sessions.last_ts, excluded.last_ts),
                               COALESCE(excluded.last_ts, sessions.last_ts))""",
            (
                item.session_id,
                project_key(cwd) if cwd else None,
                project_name(cwd) if cwd else None,
                cwd,
                item.entrypoint,
                item.version,
                item.title,
                item.ts,
                item.ts,
            ),
        )
        return "session"
    raise TypeError(f"unknown item {item!r}")


def save_agent_turn(conn: sqlite3.Connection, turn: Turn, agent_id: str) -> None:
    """Write one sub-agent reply's token counts, filed under the chat that started it."""
    conn.execute(
        """INSERT INTO agent_turns VALUES (?,?,?,?,?,?,?,?,?,?)
           ON CONFLICT(message_id) DO UPDATE SET
             model = COALESCE(agent_turns.model, excluded.model),
             input_tokens = MAX(agent_turns.input_tokens, excluded.input_tokens),
             output_tokens = MAX(agent_turns.output_tokens, excluded.output_tokens),
             cache_read_tokens = MAX(agent_turns.cache_read_tokens, excluded.cache_read_tokens),
             cache_creation_tokens =
                 MAX(agent_turns.cache_creation_tokens, excluded.cache_creation_tokens),
             cache_write_1h_tokens =
                 MAX(agent_turns.cache_write_1h_tokens, excluded.cache_write_1h_tokens)""",
        (
            turn.message_id,
            turn.session_id,
            agent_id,
            turn.ts,
            turn.model,
            turn.input_tokens,
            turn.output_tokens,
            turn.cache_read_tokens,
            turn.cache_creation_tokens,
            turn.cache_write_1h_tokens,
        ),
    )


def forget_session(conn: sqlite3.Connection, session_id: str) -> None:
    """Drop what came from one chat's log, so it can be re-read from the start."""
    for table in _PER_CHAT_TABLES:
        conn.execute(f"DELETE FROM {table} WHERE session_id = ?", (session_id,))


def forget_chat(conn: sqlite3.Connection, session_id: str) -> None:
    """Drop everything stored for one chat: its log's rows, its sub-agents' replies and the chat
    itself (a sandbox test chat found after part of it was read)."""
    forget_session(conn, session_id)
    conn.execute("DELETE FROM agent_turns WHERE session_id = ?", (session_id,))
    conn.execute("DELETE FROM sessions WHERE session_id = ?", (session_id,))
