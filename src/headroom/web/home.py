"""The Home page's numbers: the user's prompt score out of 10, how it is moving, the points
missed most (each with the one thing to add), the latest tasks' scores, and this week at a glance
(tokens, holds, nudges). Counts, scores and dates only, never prompt text.

Built on `analytics/scores.py` (the `prompt_scores` table `headroom ingest` fills). With no scored
task yet the answer is the "no data" shape, never an error.
"""

from __future__ import annotations

import sqlite3
from datetime import UTC, datetime, timedelta
from pathlib import Path

from headroom.analytics import components, holds, nudges, roadmap, scores, tokens
from headroom.web.steps import BY_POINT

LATEST = 5  # tasks listed under "Your latest tasks"
WEEK = 7  # days in "This week"

# What the coach did with a task, in the page's words (prompt_scores.verdict).
VERDICTS = {"hold": "Held", "nudge": "Tip", "silent": "Clear", "pass": "Small task"}

NO_DATA = {
    "status": "no data",
    "message": "No data yet. Headroom scores the tasks you type in Claude Code. "
    "Use Claude Code for a while, or run headroom ingest, then open this page again.",
}


def build(conn: sqlite3.Connection, now: datetime | None = None) -> dict:
    summary = scores.summarize(conn)
    if not summary["tasks"]:
        return dict(NO_DATA)
    now = now or datetime.now(UTC)
    week = timedelta(days=7)
    last, last_n = scores.window_average(conn, now - week, now + timedelta(seconds=1))
    before, before_n = scores.window_average(conn, now - 2 * week, now - week)
    missed = [
        {
            "point": m["point"],
            "label": m["label"],
            "missed": m["missed"],
            "share": round(100 * m["missed"] / summary["tasks"]),
            "check": BY_POINT[m["point"]].check if m["point"] in BY_POINT else "",
        }
        for m in summary["most_missed"]
        if m["missed"]
    ][:3]
    return {
        "status": "ok",
        "average": summary["average"],
        "tasks": summary["tasks"],
        "complex": summary["complex"],
        "held": summary["held"],
        "first": summary["first"],
        "last": summary["last"],
        "trend": {
            "last_7_days": last,
            "last_7_days_tasks": last_n,
            "before": before,
            "before_tasks": before_n,
            "change": round(last - before, 1) if last is not None and before is not None else None,
        },
        "most_missed": missed,
        # The one thing to act on: the point missed most.
        "action": missed[0] if missed else None,
        "latest": latest(conn),
    }


def latest(conn: sqlite3.Connection, limit: int = LATEST) -> list[dict]:
    """The newest scored tasks: when, score, what the coach did, and the project. No words."""
    rows = conn.execute(
        """SELECT p.ts, s.score10, s.verdict, se.project_name
           FROM prompt_scores s JOIN prompts p ON p.uuid = s.uuid
           LEFT JOIN sessions se ON se.session_id = s.session_id
           WHERE s.role = 'task' AND s.score10 IS NOT NULL
           ORDER BY p.ts DESC LIMIT ?""",
        (limit,),
    ).fetchall()
    return [
        {
            "when": _when(r[0]),
            "score": r[1],
            "verdict": VERDICTS.get(r[2], r[2]),
            "project": r[3] or "",
        }
        for r in rows
    ]


def _when(ts: str | None) -> str:
    """'Mon 7 Dec, 09:41' in this computer's time, from the UTC time Claude Code wrote."""
    if not ts:
        return ""
    try:
        moment = datetime.fromisoformat(ts.replace("Z", "+00:00")).astimezone()
    except ValueError:
        return ts[:10]
    return f"{moment:%a} {moment.day} {moment:%b}, {moment:%H:%M}"


short = components.short  # a big count at a glance, the same on Home and Analytics


def week(conn: sqlite3.Connection, data: Path, now: datetime) -> dict:
    """This week at a glance. Each part fails alone: a broken part is None, never an error."""

    def guarded(part):
        try:
            return part()
        except Exception:  # noqa: BLE001 (Home must fail soft, PLAN.md 2 Reliability)
            return None

    replies = guarded(lambda: tokens.read_replies(conn)) or []

    def token_part() -> dict | None:
        built = roadmap.build(replies, now=now.astimezone(), days=WEEK)
        if built["empty"]:
            return None
        total = built["total"]
        return {
            "total": total["total"],
            "total_short": short(total["total"]),
            "change_pct": built["change_pct"],
            "cached_share": round(100 * total["cached"] / total["total"]) if total["total"] else None,
        }

    def hold_part() -> dict:
        h = holds.summarize(holds.read(data / holds.LOG_DIR), WEEK, now)
        return {k: h[k] for k in ("holds", "edited", "sent_unchanged", "dismissed")}

    def nudge_part() -> dict:
        n = nudges.build(nudges.read(data / nudges.LOG_DIR), WEEK, now)
        return {
            "shown": sum(x["shown"] for x in n["nudges"]),
            "accepted": sum(x["accepted_shown"] for x in n["nudges"]),
        }

    return {"tokens": guarded(token_part), "holds": guarded(hold_part), "nudges": guarded(nudge_part)}


def load(source: Path | None = None, data: Path | None = None, now: datetime | None = None) -> dict:
    """Bring the store up to date with Claude Code's logs, then build Home's numbers."""
    from headroom import ingest, store

    data = data or ingest.data_dir()
    paused = ingest.ingest(source, data).paused
    conn = store.connect(data / store.DB_NAME)
    try:
        built = build(conn, now)
        if built["status"] == "ok":
            built["week"] = week(conn, data, now or datetime.now(UTC))
        built["paused"] = paused
        return built
    finally:
        conn.close()
