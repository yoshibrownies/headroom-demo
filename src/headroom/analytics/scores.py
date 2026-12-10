"""The prompt-score summary behind `headroom scores`: counts and averages only, never prompt text.

Reads the `prompt_scores` table that `headroom ingest` fills (rubric step 4):
- how many typed prompts were scored, and what they were (tasks, answers to Claude, questions);
- the average score out of 10 of tasks, and of complex tasks (the ones the coach acts on);
- what the coach did with complex tasks: held (under 3 points), tip (3-4), quiet (5+);
- the points missed most often, across all tasks (the "points usually missed" of PLAN.md).
"""

from __future__ import annotations

import sqlite3
from datetime import datetime
from pathlib import Path

from headroom.analytics import period
from headroom.rubric.rules import RULES, Rules


def summarize(
    conn: sqlite3.Connection, days: int | None = None, now: datetime | None = None, rules: Rules = RULES
) -> dict:
    """The summary as plain numbers. `days`: only prompts sent in the last N days."""
    where, args = "", ()
    if days is not None:
        where, args = "WHERE p.ts >= ?", (period.since(days, now),)
    rows = conn.execute(
        f"""SELECT s.*, p.ts FROM prompt_scores s JOIN prompts p ON p.uuid = s.uuid {where}""", args
    ).fetchall()
    rows = [dict(r) for r in rows]

    tasks = [r for r in rows if r["role"] == "task"]
    complex_ = [r for r in tasks if r["verdict"] in ("hold", "nudge", "silent")]

    def count(items, key, value):
        return sum(1 for r in items if r[key] == value)

    def average(items):
        return round(sum(r["score10"] for r in items) / len(items), 1) if items else None

    missed = [
        {"point": p, "label": rules.labels[p], "missed": sum(1 for r in tasks if not r[p])}
        for p in rules.points
    ]
    missed.sort(key=lambda m: (-m["missed"], rules.points.index(m["point"])))
    dates = sorted(r["ts"] for r in rows if r["ts"])
    return {
        "rules_version": rules.version,
        "days": days,
        "first": dates[0][:10] if dates else None,
        "last": dates[-1][:10] if dates else None,
        "typed": len(rows),
        "tasks": len(tasks),
        "replies": count(rows, "role", "reply"),
        "questions": count(rows, "role", "quick_ask"),
        "vague_rejections": count(rows, "role", "vague_rejection"),
        "average": average(tasks),
        "complex": len(complex_),
        "complex_average": average(complex_),
        "small": count(tasks, "verdict", "pass"),
        "held": count(complex_, "verdict", "hold"),
        "tip": count(complex_, "verdict", "nudge"),
        "quiet": count(complex_, "verdict", "silent"),
        "most_missed": missed,
    }


def window_average(conn: sqlite3.Connection, start: datetime, end: datetime) -> tuple[float | None, int]:
    """The average score out of 10 of the tasks sent from `start` up to (not including) `end`, and
    how many there were. None when there were none."""
    fmt = "%Y-%m-%dT%H:%M:%S"
    rows = conn.execute(
        """SELECT s.score10 FROM prompt_scores s JOIN prompts p ON p.uuid = s.uuid
           WHERE s.role = 'task' AND p.ts >= ? AND p.ts < ?""",
        (start.strftime(fmt), end.strftime(fmt)),
    ).fetchall()
    scores = [r[0] for r in rows]
    return (round(sum(scores) / len(scores), 1) if scores else None), len(scores)


def load(days: int | None = None, source: Path | None = None, data: Path | None = None) -> dict:
    """Bring the store (and its scores) up to date with Claude Code's logs, then summarise."""
    from headroom import ingest, store

    data = data or ingest.data_dir()
    ingest.ingest(source, data)
    conn = store.connect(data / store.DB_NAME)
    try:
        return summarize(conn, days)
    finally:
        conn.close()


def _pct(n: int, total: int) -> str:
    return f"{round(100 * n / total)}%" if total else "0%"


def report(s: dict) -> str:
    """The summary as the lines `headroom scores` prints."""
    n = s["days"]
    span = "all history" if n is None else "today" if n == period.TODAY else f"last {n} day" + ("" if n == 1 else "s")
    if not s["typed"]:
        return f"Prompt scores ({span}): no typed prompts scored yet.\n"
    out = [
        f"Prompt scores ({span}: {s['first']} to {s['last']}, rules version {s['rules_version']})",
        "",
        f"Typed prompts scored: {s['typed']}",
        (
            f"  tasks {s['tasks']}, answers to Claude {s['replies']}, questions {s['questions']}, "
            f"vague 'no's held {s['vague_rejections']}"
        ),
    ]
    if s["tasks"]:
        out += [
            "",
            f"Average score of tasks: {s['average']}/10",
            f"Small tasks (let through): {s['small']}",
        ]
    if s["complex"]:
        c = s["complex"]
        out += [
            f"Complex tasks: {c}, average {s['complex_average']}/10",
            (
                f"  held {s['held']} ({_pct(s['held'], c)}), tip {s['tip']} ({_pct(s['tip'], c)}), "
                f"quiet {s['quiet']} ({_pct(s['quiet'], c)})"
            ),
        ]
    if s["tasks"]:
        width = max(len(m["label"]) for m in s["most_missed"])
        out += ["", f"Points missed most (of {s['tasks']} tasks):"]
        out += [
            f"  {m['label']:<{width}}  {m['missed']:>4}  {_pct(m['missed'], s['tasks']):>4}"
            for m in s["most_missed"]
        ]
    return "\n".join(out) + "\n"
