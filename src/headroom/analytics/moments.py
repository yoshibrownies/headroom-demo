"""Moments where you could have done X (plan Task 5): the misses, each with its evidence.

Two kinds, both without prompt text:
- a prompt the mod held that was then sent unchanged. From the mod's log (`mod-log/`, scores and
  point names only); each missing point links to its Plan and build step. The log can't be joined
  to the store's prompts reliably (most sent-unchanged entries have no prompt near them), so what
  happened next isn't shown.
- a new task started in a chat already holding earlier work (`cost.later_tasks`): what it carried,
  how many replies re-read it, and so what /clear could have saved if the task was unrelated. A new
  topic can't be told from a follow-on task without the meaning model, so the card says "if".
"""

from __future__ import annotations

import sqlite3
from datetime import datetime
from pathlib import Path

from headroom.analytics import cost, holds, period
from headroom.rubric import RULES
from headroom.web.steps import BY_POINT

MAX_ROWS = 10  # each list shows this many, then says how many were left off


def read_log(data: Path) -> list[dict]:
    """The mod's log entries in the data folder (see `holds.read`)."""
    return holds.read(data / holds.LOG_DIR)


def _held(entries: list[dict], since: str | None, projects: dict[str, str]) -> list[dict]:
    rows: list[dict] = []
    open_hold: dict[str, dict] = {}  # chat -> its last hold with no answer yet
    for e in sorted(entries, key=lambda e: (e["session"], e["t"])):
        event, chat = e["event"], e["session"]
        if event == "hold":
            open_hold[chat] = e
        elif event in ("sent_edited", "dismiss"):
            open_hold.pop(chat, None)
        elif event == "sent_same":
            hold = open_hold.pop(chat, None)
            if hold is None or (since is not None and e["t"] < since):
                continue
            points = [p for p in hold.get("missing") or [] if isinstance(p, str) and p in BY_POINT]
            score = hold.get("score10")
            # Only a score from today's rules: an older one (no `rules_version` before version 5) is
            # on another scale, so it is left out rather than shown next to new ones.
            is_current = hold.get("rules_version") == RULES.version
            rows.append({
                "t": e["t"],
                "project": projects.get(chat, ""),
                "score10": score if isinstance(score, (int, float)) and is_current else None,
                "missing": [{"point": p, "title": BY_POINT[p].title, "step": f"/plan#step-{p}"} for p in points],
            })
    rows.sort(key=lambda r: r["t"], reverse=True)
    return rows


def find(conn: sqlite3.Connection | None, entries: list[dict], days: int | None = 7,
         now: datetime | None = None) -> dict:
    """Both kinds of moment in the timeframe. `conn` None: no store yet, held moments only."""
    since = period.since(days, now)
    projects = cost._projects(conn) if conn is not None else {}
    held = _held(entries, since, projects)
    full = []
    if conn is not None:
        for t in cost.later_tasks(conn, days, now):
            if t["paid"] > 0:
                full.append({"t": t["ts"], "project": projects.get(t["chat"], ""), "carried": t["carried"],
                             "replies": t["replies"], "saving": t["paid"]})
    full.sort(key=lambda r: (-r["saving"], r["t"]))
    return {
        "days": days,
        "empty": not held and not full,
        "held": {"count": len(held), "rows": held[:MAX_ROWS], "left_off": max(len(held) - MAX_ROWS, 0)},
        "carried": {"count": len(full), "rows": full[:MAX_ROWS], "left_off": max(len(full) - MAX_ROWS, 0),
                    "saving": sum(r["saving"] for r in full)},
    }
