"""The Token roadmap: where this week's tokens went, cached and new kept apart.

Only what can change what the user does (Sam, 3 Dec: less is more): the week's total and its
cached/new split against last week, tokens day by day, the projects that used the most, and one
thing to change. Pure function: replies in, a JSON-ready dict out.

Cached = `cache_read_input_tokens` (Claude re-reading the chat it already saw).
New = `cache_creation_input_tokens` + `input_tokens` + `output_tokens` (read for the first time,
or written by Claude). Plain token counts, no weighting (Sam, 2 Dec).
"""

from __future__ import annotations

from collections import defaultdict
from datetime import datetime, timedelta

from headroom.analytics import period
from headroom.analytics.logs import Reply

# Rules for the "one thing to change" card. Placeholders until tuned on real history.
LONG_CHAT_PROMPTS = 15  # replies after this prompt count as a long chat
HANDOFF_TOKENS = 3_000  # a handoff note pasted into a fresh chat
COLD_GAP_5M = timedelta(minutes=5)  # cache lifetime when the chat cached for 5 minutes
COLD_GAP_1H = timedelta(hours=1)  # and when it cached for an hour (seen in real logs)
COLD_MIN_TOKENS = 5_000  # a smaller re-send is not worth a tip
STARTUP_TYPICAL = 20_000  # new tokens a lean chat starts with
STARTUP_MIN_CHATS = 3
SHOW_AT = 0.10  # a tip shows only if it touches at least 10% of the tokens it is about
TOP_PROJECTS = 4


def build(replies: list[Reply], now: datetime | None = None, days: int | str = 7) -> dict:
    """The roadmap for the period up to `now` (the computer's local time by default): the last
    `days` x 24 hours, or since local midnight for `period.TODAY`. It is compared with the same
    stretch one period earlier."""
    now = now or period.now().astimezone()
    start = period.start(days, now).astimezone(now.tzinfo)
    back = period.length(days)
    week = [r for r in replies if start < r.ts <= now]
    before = [r for r in replies if start - back < r.ts <= now - back]
    shown = _day_count(days)
    span = {"start": (now - timedelta(days=shown - 1)).date().isoformat(), "end": now.date().isoformat()}
    if not week:
        return {"empty": True, "period": span}

    total = _counts(week)
    previous = sum(r.cached + r.new for r in before)
    return {
        "empty": False,
        "period": span,
        "total": total,
        "previous_total": previous or None,
        "change_pct": round(100 * (total["total"] - previous) / previous, 1) if previous else None,
        "days": _days(week, now, shown),
        "projects": _projects(week),
        "helpers": _counts([r for r in week if r.helper]),
        "lever": _lever(replies, week, total),
    }


def _counts(rows: list[Reply]) -> dict:
    cached = sum(r.cached for r in rows)
    new = sum(r.new for r in rows)
    return {
        "cached": cached,
        "new": new,
        "new_context": sum(r.cache_write for r in rows),
        "new_input": sum(r.input for r in rows),
        "output": sum(r.output for r in rows),
        "total": cached + new,
    }


def _day_count(days: int | str) -> int:
    """Bars on the day-by-day chart: one for today, else one a day."""
    return 1 if days == period.TODAY else days


def _days(week: list[Reply], now: datetime, days: int) -> list[dict]:
    by_day: dict = defaultdict(list)
    for r in week:
        by_day[r.ts.astimezone(now.tzinfo).date()].append(r)
    out = []
    for back in range(days - 1, -1, -1):
        day = (now - timedelta(days=back)).date()
        c = _counts(by_day.get(day, []))
        out.append({"date": day.isoformat(), "label": day.strftime("%a"), "cached": c["cached"], "new": c["new"]})
    return out


def _projects(week: list[Reply]) -> list[dict]:
    by_project: dict = defaultdict(list)
    for r in week:
        by_project[r.project].append(r)
    ranked = sorted(by_project.items(), key=lambda kv: -sum(r.cached + r.new for r in kv[1]))
    if len(ranked) > TOP_PROJECTS + 1:
        rest = [r for _, rows in ranked[TOP_PROJECTS:] for r in rows]
        ranked = ranked[:TOP_PROJECTS] + [(f"{len(ranked) - TOP_PROJECTS} other projects", rest)]
    out = []
    for name, rows in ranked:
        c = _counts(rows)
        helped = sum(r.cached + r.new for r in rows if r.helper)
        out.append({"name": name, "cached": c["cached"], "new": c["new"], "total": c["total"],
                    "helper_share": round(helped / c["total"], 3) if c["total"] else 0})
    return out


def _lever(replies: list[Reply], week: list[Reply], total: dict) -> dict | None:
    """The one change with the largest share of the tokens it is about, or None."""
    in_week = {id(r) for r in week}
    contexts: dict = defaultdict(list)
    for r in replies:
        contexts[r.context_id].append(r)

    long_saving = long_reread = cold_tokens = cold_times = 0
    starts = []
    for rows in contexts.values():
        rows.sort(key=lambda r: r.ts)
        first = rows[0]
        base = first.cache_read + first.cache_write
        if id(first) in in_week and not first.helper:
            starts.append(first.cache_write)
        long_cache = False
        for prev, r in zip(rows, rows[1:]):
            long_cache = long_cache or prev.cache_write_1h > 0
            if id(r) not in in_week:
                continue
            if not r.helper and r.prompt_no > LONG_CHAT_PROMPTS:
                long_reread += r.cache_read
                long_saving += max(0, r.cache_read - base - HANDOFF_TOKENS)
            gap = r.ts - prev.ts
            if (gap > (COLD_GAP_1H if long_cache else COLD_GAP_5M)
                    and r.cache_write >= COLD_MIN_TOKENS and r.cache_write >= r.cache_read):
                cold_tokens += r.cache_write
                cold_times += 1

    options = []
    if long_saving:
        options.append((long_saving / total["total"], {
            "id": "long_chats",
            "title": f"Start a fresh chat after about {LONG_CHAT_PROMPTS} prompts",
            "why": f"{_pct(long_reread, total['cached'])} of what Claude re-read this week came after "
                   f"prompt {LONG_CHAT_PROMPTS} of a chat. Every new prompt re-reads the whole chat.",
            "action": "Ask Claude for a short handoff note, type /clear, then paste the note.",
            "saving": long_saving, "saving_of": "tokens"}))
    if cold_times:
        options.append((cold_tokens / total["new"], {
            "id": "cold_restarts",
            "title": "Come back within the hour, or start fresh",
            "why": f"{cold_times} time{'s' if cold_times != 1 else ''} this week a chat sat idle until "
                   f"its cache expired, so Claude read the old chat again as new tokens.",
            "action": "Before a long break, ask for a handoff note; after it, /clear and paste the note.",
            "saving": cold_tokens, "saving_of": "new tokens"}))
    if len(starts) >= STARTUP_MIN_CHATS:
        average = sum(starts) // len(starts)
        saving = (average - STARTUP_TYPICAL) * len(starts)
        if saving > 0:
            options.append((saving / total["new"], {
                "id": "startup",
                "title": "Trim what loads at the start of every chat",
                "why": f"Each chat starts by reading about {average:,} new tokens of setup: "
                       "CLAUDE.md files, skills and tool lists.",
                "action": "Shorten CLAUDE.md and turn off skills and MCP tools you don't use.",
                "saving": saving, "saving_of": "new tokens"}))
    options = [o for o in options if o[0] >= SHOW_AT]
    if not options:
        return None
    score, best = max(options, key=lambda o: o[0])
    return best | {"estimate": True}


def _pct(part: int, whole: int) -> str:
    return f"{round(100 * part / whole)}%" if whole else "0%"
