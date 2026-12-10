"""Model usage and Session length: two Analytics cards over what the store already keeps.

- Model usage: which models did the work, and their share of the tokens (`turns.model` and
  `agent_turns.model`), so you can see when a big model did small work.
- Session length: how long chats run, counting only active time (a gap of more than `IDLE` between
  replies is a break, not work), and how many of the tokens went to long chats, so you can start
  fresh earlier.

Counts and times only, never prompt text.
"""

from __future__ import annotations

import re
import sqlite3
from collections import defaultdict
from datetime import datetime, timedelta
from statistics import median

from headroom.analytics import period
from headroom.analytics.logs import Reply

IDLE = timedelta(minutes=30)  # a longer gap between replies is a break (placeholder)
LONG = timedelta(hours=3)  # a chat active this long is "long" (placeholder)
BUCKETS = (
    ("Under 15 min", timedelta(minutes=15)),
    ("15 to 60 min", timedelta(hours=1)),
    ("1 to 3 hours", LONG),
    ("Over 3 hours", None),
)
_MODEL = re.compile(r"^claude-([a-z]+)-(\d+)(?:-(\d{1,2}))?(?:-\d{8})?$")


def model_name(model: str) -> str:
    """'claude-opus-5-5' -> 'Opus 5.5'; anything else as it is."""
    m = _MODEL.match(model)
    if not m:
        return model
    family, major, minor = m.groups()
    return f"{family.title()} {major}{'.' + minor if minor else ''}"


def model_usage(conn: sqlite3.Connection, days: period.Days = 7, now: datetime | None = None) -> dict:
    """Tokens per model (cached and new together), biggest first, with the helpers' part."""
    since = period.since(days, now)
    tokens: dict[str, int] = defaultdict(int)
    helper: dict[str, int] = defaultdict(int)
    replies: dict[str, int] = defaultdict(int)
    for table, is_helper in (("turns", False), ("agent_turns", True)):
        sql = (f"SELECT model, COALESCE(input_tokens,0) + COALESCE(output_tokens,0) + COALESCE(cache_read_tokens,0)"
               f" + COALESCE(cache_creation_tokens,0) FROM {table} WHERE model IS NOT NULL AND model NOT LIKE '<%'")
        rows = conn.execute(sql + (" AND ts >= ?" if since else ""), (since,) if since else ())
        for model, n in rows:
            name = model_name(model)
            tokens[name] += n
            replies[name] += 1
            if is_helper:
                helper[name] += n
    total = sum(tokens.values())
    models = [
        {
            "model": name,
            "tokens": n,
            "share": round(100 * n / total) if total else 0,
            "replies": replies[name],
            "helper_share": round(100 * helper[name] / n) if n else 0,
        }
        for name, n in sorted(tokens.items(), key=lambda kv: (-kv[1], kv[0]))
    ]
    return {"days": days, "empty": not models, "total": total, "models": models}


def _active(times: list[datetime]) -> timedelta:
    """Time spent working in a chat: the gaps between replies, breaks left out."""
    return sum((b - a for a, b in zip(times, times[1:], strict=False) if b - a <= IDLE), timedelta())


def session_length(replies: list[Reply], days: period.Days = 7, now: datetime | None = None) -> dict:
    """How long chats ran (active time) and where their tokens went, for the timeframe."""
    now = now or period.now()
    if days is not None:
        start = period.start(days, now)
        replies = [r for r in replies if start < r.ts <= now]
    times: dict[str, list[datetime]] = defaultdict(list)
    tokens: dict[str, int] = defaultdict(int)
    for r in replies:
        times[r.chat_id].append(r.ts)
        tokens[r.chat_id] += r.cached + r.new
    if not times:
        return {"days": days, "empty": True, "chats": 0, "buckets": [], "median_minutes": None,
                "long_chats": 0, "long_share": None, "long_hours": LONG.total_seconds() / 3600}
    active = {chat: _active(sorted(t)) for chat, t in times.items()}
    total = sum(tokens.values())
    buckets = []
    lower = timedelta()
    for label, upper in BUCKETS:
        chats = [c for c, a in active.items() if a >= lower and (upper is None or a < upper)]
        n = sum(tokens[c] for c in chats)
        buckets.append({"label": label, "chats": len(chats), "tokens": n, "share": round(100 * n / total) if total else 0})
        lower = upper or lower
    long_chats = [c for c, a in active.items() if a >= LONG]
    long_tokens = sum(tokens[c] for c in long_chats)
    return {
        "days": days,
        "empty": False,
        "chats": len(active),
        "median_minutes": round(median(a.total_seconds() for a in active.values()) / 60),
        "buckets": buckets,
        "long_chats": len(long_chats),
        "long_share": round(100 * long_tokens / total) if total else 0,
        "long_hours": LONG.total_seconds() / 3600,
    }
