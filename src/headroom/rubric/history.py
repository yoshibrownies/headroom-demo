"""Score the stored history: every typed prompt gets the verdict the mod would have given it.

Runs at the end of `headroom ingest` (Sam, 3 Dec: score automatically). Only prompts without a
score are scored, so a normal run is quick. When the rules change (`version` in rules.json goes
up), every old score is dropped and all prompts are scored again with the new rules.

What the mod sees at Enter, and how the history stands in for it:
- the prompt: `prompts.text`, what was sent (a trailing "!!" is already gone: the mod strips it
  before sending, so a skipped hold shows here as a hold);
- Claude's last message: of the replies after the previous prompt, the latest with text. Only
  whether it ended with a question is stored (`turns.ends_question`), which is all the rules use;
- Where's file check: the chat's folder (`sessions.cwd`), if it is still on this computer.
"""

from __future__ import annotations

import json
import sqlite3
from pathlib import Path

from headroom.rubric.engine import decide, is_complex
from headroom.rubric.rules import RULES, Rules

# Only prompts the user typed reach the mod: not /commands, shell commands or suggestions.
SCORED_KINDS = ("typed",)


def score_history(conn: sqlite3.Connection, rules: Rules = RULES) -> int:
    """Score every typed prompt that has no score from these rules. Returns how many."""
    conn.execute("DELETE FROM prompt_scores WHERE rules_version != ?", (rules.version,))
    todo = conn.execute(
        f"""SELECT DISTINCT p.session_id FROM prompts p
            LEFT JOIN prompt_scores s ON s.uuid = p.uuid
            WHERE s.uuid IS NULL AND p.kind IN ({",".join("?" * len(SCORED_KINDS))})""",
        SCORED_KINDS,
    ).fetchall()
    scored = 0
    for (session_id,) in todo:
        scored += _score_chat(conn, session_id, rules)
    return scored


def _score_chat(conn: sqlite3.Connection, session_id: str, rules: Rules) -> int:
    row = conn.execute("SELECT cwd FROM sessions WHERE session_id = ?", (session_id,)).fetchone()
    project = _project(row[0] if row else None)
    have = {u for (u,) in conn.execute("SELECT uuid FROM prompt_scores WHERE session_id = ?", (session_id,))}

    # The chat in order: prompts (any kind) and replies that had text.
    timeline = [
        (ts or "", 1, uuid, kind, text)
        for uuid, ts, kind, text in conn.execute(
            "SELECT uuid, ts, kind, text FROM prompts WHERE session_id = ? ORDER BY id", (session_id,)
        )
    ] + [
        (ts or "", 0, None, "reply", asked)
        for ts, asked in conn.execute(
            "SELECT ts, ends_question FROM turns WHERE session_id = ? AND ends_question IS NOT NULL",
            (session_id,),
        )
    ]
    timeline.sort(key=lambda x: (x[0], x[1]))  # a reply logged at the same moment came first

    claude_last: str | None = None
    scored = 0
    for _, _, uuid, kind, value in timeline:
        if kind == "reply":
            claude_last = _stand_in(bool(value))
            continue
        if kind in SCORED_KINDS and uuid not in have:
            _save(conn, uuid, session_id, value, claude_last, project, rules)
            scored += 1
        claude_last = None  # a new prompt: Claude has not answered it yet
    return scored


def _stand_in(asked: bool) -> str:
    """A stand-in for Claude's last message. The rules only ask whether there was one and whether
    it ended with a question, so '?' and '.' give exactly the verdict the full text would."""
    return "?" if asked else "."


def _project(cwd: str | None) -> Path | None:
    """The chat's folder, when it is still on this computer (for Where's file check)."""
    if not cwd:
        return None
    try:
        path = Path(cwd)
        return path if path.is_dir() else None
    except (OSError, ValueError):
        return None


def _save(conn, uuid, session_id, text, claude_last, project, rules) -> None:
    d = decide(text, claude_last, project, rules)
    s = d.score
    points = s.points if s else {}
    conn.execute(
        """INSERT OR REPLACE INTO prompt_scores (uuid, session_id, rules_version, verdict, role,
               is_complex, met, score10, goal, "where", context, done, example, constraints,
               plan, where_found, evidence)
           VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
        (
            uuid,
            session_id,
            rules.version,
            d.verdict,
            d.role,
            int(is_complex(text.strip(), rules)),
            s.met if s else None,
            s.score10 if s else None,
            *[int(points[p].met) if s else None for p in rules.points],
            None if not s or points["where"].found is None else int(points["where"].found),
            json.dumps({p: list(r.matches) for p, r in points.items() if r.met}) if s else None,
        ),
    )
