"""Startup weight, Context tax and Tokens per task by score: three Analytics cards over what the
store already keeps (plan Task 4; PLAN.md 1.5; the ideas are analytics #2, #1 and #3 in
docs/brainstorm-analytics-nudges-skills.md).

What a reply *reads* is its input side: new input, plus what it read from and wrote to the cache.
Claude re-reads the whole chat for every reply, so whatever sits in a chat is paid again each time.

- **Startup weight:** what each chat's first reply reads. It is mostly what Claude Code loads
  before you type: CLAUDE.md, the tools, the skills, the MCP servers. Every later reply in the chat
  re-reads it, so `carried` is the startup times the chat's replies. Trim CLAUDE.md and unused
  skills or servers to lower it.
- **Context tax:** when a chat goes on to a new task, its first reply for that task reads the
  startup plus everything earlier in the chat. The part beyond the startup is carried over, and
  every reply of the new task re-reads it. `/clear`, or a handoff then `/clear`, starts the new
  task without it. A task is a prompt the rubric scored as a task, the same as an episode
  (memory/episodes.py). A compaction can leave less than the startup: that task carries nothing.
- **Tokens per task by score:** the median tokens of complex tasks (episodes), grouped by the
  coach's own bands: 0-2 points met (held), 3-4 (sent with a tip), 5-7 (sent silently). A band
  needs `MIN_TASKS` tasks before its median is shown. It is not a controlled test: a big task may
  get a careful prompt and still cost more.

Counts only, never prompt text.
"""

from __future__ import annotations

import sqlite3
from bisect import bisect_left
from collections import defaultdict
from datetime import datetime
from statistics import median

from headroom.analytics import period
from headroom.memory import episodes as episodes_mod

MIN_TASKS = 3  # a band's median is shown from this many tasks (placeholder)
BIG_CARRY = 100_000  # a new task that carries this much earlier work is counted as "big" (placeholder)
# A chat whose first reply reads more than this continued another (a fork or a resume carries the
# old history in). The store doesn't record that; a fresh start fits well inside the usual 200k window.
STARTUP_CEILING = 200_000
BANDS = (("0-2 points", 0, 2, "held"), ("3-4 points", 3, 4, "tip"), ("5-7 points", 5, 7, "silent"))
_READ = "COALESCE(input_tokens,0) + COALESCE(cache_read_tokens,0) + COALESCE(cache_creation_tokens,0)"
_ALL = f"{_READ} + COALESCE(output_tokens,0)"


def _in(ts: str | None, since: str | None) -> bool:
    return since is None or (ts is not None and ts >= since)


def _turns(conn: sqlite3.Connection) -> dict[str, list[tuple[str, int, int]]]:
    """Each chat's replies, oldest first: (time, read, all tokens)."""
    chats: dict[str, list[tuple[str, int, int]]] = defaultdict(list)
    for chat, ts, read, total in conn.execute(
        f"SELECT session_id, ts, {_READ}, {_ALL} FROM turns WHERE ts IS NOT NULL ORDER BY ts, message_id"
    ):
        chats[chat].append((ts, read, total))
    return chats


def _projects(conn: sqlite3.Connection) -> dict[str, str]:
    return dict(conn.execute("SELECT session_id, COALESCE(project_name, '') FROM sessions").fetchall())


def startup_weight(conn: sqlite3.Connection, days: period.Days = 7, now: datetime | None = None) -> dict:
    """What each chat started in the timeframe read before any work, and what re-reading it cost."""
    since = period.since(days, now)
    projects = _projects(conn)
    starts: dict[str, int] = {}
    carried = total = continued = 0
    for chat, turns in _turns(conn).items():
        if not _in(turns[0][0], since) or turns[0][1] <= 0:
            continue
        if turns[0][1] > STARTUP_CEILING:
            continued += 1
            continue
        starts[chat] = turns[0][1]
        # Each reply re-reads the start, but never more than it read (a compaction can shrink it).
        carried += sum(min(turns[0][1], t[1]) for t in turns)
        total += sum(t[2] for t in turns)
    if not starts:
        return {"days": days, "empty": True, "chats": 0, "continued": continued, "median": None,
                "largest": None, "carried": 0, "total": 0, "share": None, "projects": []}
    by_project: dict[str, list[int]] = defaultdict(list)
    for chat, n in starts.items():
        by_project[projects.get(chat) or "Other"].append(n)
    rows = [{"project": p, "chats": len(ns), "median": round(median(ns))} for p, ns in by_project.items()]
    rows.sort(key=lambda r: (-r["median"], r["project"]))
    return {
        "days": days,
        "empty": False,
        "chats": len(starts),
        "continued": continued,
        "median": round(median(starts.values())),
        "largest": max(starts.values()),
        "carried": carried,
        "total": total,
        "share": round(100 * carried / total) if total else 0,
        "projects": rows[:5],
    }


def _tasks(conn: sqlite3.Connection) -> dict[str, list[str]]:
    """Each chat's task prompts (the rubric's tasks), oldest first: their times."""
    chats: dict[str, list[str]] = defaultdict(list)
    for chat, ts in conn.execute(
        """SELECT p.session_id, p.ts FROM prompts p JOIN prompt_scores s ON s.uuid = p.uuid
           WHERE s.role = 'task' AND p.ts IS NOT NULL ORDER BY p.ts, p.id"""
    ):
        chats[chat].append(ts)
    return chats


def later_tasks(conn: sqlite3.Connection, days: period.Days = 7, now: datetime | None = None,
                turns: dict | None = None) -> list[dict]:
    """Each task after a chat's first with replies in the timeframe: when it began, what it carried of
    the earlier work, how many of its replies fell in the timeframe, and what they re-read of it.

    A chat that continued another (forked or resumed) counts its first read as the startup, so the
    history it inherited is not counted; on real data that moved the share by under one point.
    """
    since = period.since(days, now)
    turns = _turns(conn) if turns is None else turns
    found: list[dict] = []
    for chat, starts in _tasks(conn).items():
        replies = turns.get(chat)
        if not replies or replies[0][1] <= 0:  # as in Startup weight: no start to measure from
            continue
        startup = replies[0][1]
        times = [t[0] for t in replies]
        for i in range(1, len(starts)):
            end = starts[i + 1] if i + 1 < len(starts) else None
            lo = bisect_left(times, starts[i])
            hi = bisect_left(times, end) if end is not None else len(times)
            if lo == 0:
                continue  # no reply before this task: nothing to carry
            # What the chat held when the task began: the last reply's read plus what it wrote. The
            # task's own prompt (a paste, a file) is not carried; /clear would not have saved it.
            carried = max(replies[lo - 1][2] - startup, 0)
            # Replies in the timeframe re-read the carry, but never more than they read past the
            # startup: after a compaction inside the task, the earlier work is mostly gone. A task
            # begun before the timeframe still pays for its replies inside it.
            mine = [read for ts, read, _ in replies[lo:hi] if _in(ts, since)]
            if not mine:
                continue
            paid = sum(min(carried, max(read - startup, 0)) for read in mine)
            found.append({"chat": chat, "ts": starts[i], "carried": carried, "replies": len(mine), "paid": paid})
    return found


def context_tax(conn: sqlite3.Connection, days: period.Days = 7, now: datetime | None = None) -> dict:
    """What later tasks in a chat re-read of the tasks before them, in the timeframe (see
    `later_tasks`), as a share of every token in it."""
    since = period.since(days, now)
    projects = _projects(conn)
    turns = _turns(conn)
    found = later_tasks(conn, days, now, turns)
    tasks = len(found)
    tax = sum(t["paid"] for t in found)
    carried_each = [t["carried"] for t in found]
    by_project: dict[str, int] = defaultdict(int)
    for t in found:
        by_project[projects.get(t["chat"]) or "Other"] += t["paid"]
    total = sum(t[2] for chat_turns in turns.values() for t in chat_turns if _in(t[0], since))
    if not tasks:
        return {"days": days, "empty": True, "tasks": 0, "tax": 0, "total": total, "share": None,
                "median_carried": None, "big": 0, "big_at": BIG_CARRY, "projects": []}
    rows = [{"project": p, "tax": n} for p, n in by_project.items() if n > 0]
    rows.sort(key=lambda r: (-r["tax"], r["project"]))
    return {
        "days": days,
        "empty": False,
        "tasks": tasks,
        "tax": tax,
        "total": total,
        "share": round(100 * tax / total) if total else 0,
        "median_carried": round(median(carried_each)),
        "big": sum(1 for n in carried_each if n >= BIG_CARRY),
        "big_at": BIG_CARRY,
        "projects": rows[:5],
    }


def tokens_by_score(conn: sqlite3.Connection, days: period.Days = 7, now: datetime | None = None) -> dict:
    """Median tokens per complex task in each of the coach's bands, in the timeframe."""
    since = period.since(days, now)
    found = [
        e for e in episodes_mod.build(conn)
        if e.is_complex and e.met is not None and _in(e.ts, since)
        and e.tokens.get("total", 0) + e.tokens.get("helpers", 0) > 0
    ]
    bands = []
    for label, lo, hi, coach in BANDS:
        mine = [e for e in found if lo <= e.met <= hi]
        tokens = [e.tokens.get("total", 0) + e.tokens.get("helpers", 0) for e in mine]
        enough = len(mine) >= MIN_TASKS
        bands.append({
            "label": label,
            "coach": coach,
            "tasks": len(mine),
            "median": round(median(tokens)) if enough else None,
            "redo_share": round(100 * sum(1 for e in mine if e.redos) / len(mine)) if enough else None,
            "follow_ups": round(median(e.follow_ups for e in mine), 1) if enough else None,
        })
    return {
        "days": days,
        "empty": not found,
        "tasks": len(found),
        "bands": bands,
        "weak": bands[0]["median"],
        "strong": bands[-1]["median"],
        "min_tasks": MIN_TASKS,
    }
