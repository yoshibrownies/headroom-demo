"""Usage-limit hits: how often Claude Code told the user a usage limit was reached. Counts only.

Reads the `limit_hits` table `headroom ingest` fills (store schema 5). Claude Code can write
several records for one limit: one per retry while the limit lasts, one per open chat, and a note
to Claude when the limit is reached mid-turn. Counting records would overstate it, so records are
grouped into **hits**:

- records naming the same limit and the same reset time (`resets_at`) are one hit;
- a record that names no reset time (an older Claude Code, or a retry without it) joins a hit of
  the same limit that is still in force (its reset time not yet passed), or that began at most
  `SAME_HIT_DEFAULT` (or `SAME_HIT_WEEK`) before it;
- the note to Claude names no limit: it joins a hit of its own chat within `NOTE_JOINS` of that
  hit's records (not one whose reset time has passed), or the previous note's hit in that chat
  within `NOTE_JOINS`, and is a hit of its own otherwise.

PLAN.md asks for "limit hits" (3, UI) and does not say what one hit is, so this grouping and its
numbers are placeholders for Sam and Yoshi to settle. The store keeps every record, so another
rule needs no new ingest. All times are UTC. No page uses this yet: it is for the Flask dashboard
(Sam's since 6 Dec, PR 46).
"""

from __future__ import annotations

import sqlite3
from datetime import UTC, datetime, timedelta

from headroom.analytics import period

# How long after a hit's first record a record with no reset time may still belong to it.
SAME_HIT_DEFAULT = timedelta(hours=5)  # the 5-hour window, and anything shorter
SAME_HIT_WEEK = timedelta(days=7)  # Claude Code's 7-day limits are named seven_day...
NOTE_JOINS = timedelta(minutes=10)
UNKNOWN = "unknown"  # the note to Claude: some limit was reached, it does not say which

RULE = (
    "Records with the same limit and reset time are one hit. A record with no reset time joins a "
    "hit of the same limit that began up to 5 hours before (7 days for 7-day limits). The note "
    "to Claude joins a hit in its own chat within 10 minutes. Placeholder rule."
)


def _when(ts: str | None) -> datetime | None:
    """A stored time as UTC. A time with no zone is taken as UTC, as Claude Code writes them."""
    try:
        when = datetime.fromisoformat(ts or "")
    except ValueError:
        return None
    return when.astimezone(UTC) if when.tzinfo else when.replace(tzinfo=UTC)


def _iso(when: datetime) -> str:
    return when.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def _reset_iso(resets_at: int | None) -> str | None:
    try:
        return _iso(datetime.fromtimestamp(resets_at, UTC)) if resets_at else None
    except (OverflowError, ValueError, OSError):
        return None


def _gap(limit: str) -> timedelta:
    return SAME_HIT_WEEK if limit.startswith("seven_day") else SAME_HIT_DEFAULT


def group(records: list[dict]) -> list[dict]:
    """Group limit records (dicts with uuid, ts, session_id, limit_name, resets_at) into hits,
    oldest first. Records without a readable time are left out."""
    timed = sorted(
        ((when, r) for r in records if (when := _when(r.get("ts"))) is not None),
        key=lambda pair: (pair[0], str(pair[1].get("uuid") or "")),
    )
    hits: list[dict] = []
    for when, r in timed:
        limit = r.get("limit_name") or "other"
        if limit == UNKNOWN:
            continue
        resets_at = r.get("resets_at")
        if resets_at is not None:
            hit = next((h for h in hits if h["limit"] == limit and h["resets_at"] == resets_at), None)
        else:
            hit = next(
                (
                    h
                    for h in reversed(hits)
                    if h["limit"] == limit
                    and (
                        (h["resets_at"] is not None and when.timestamp() < h["resets_at"])
                        or (h["resets_at"] is None and when - h["_first"] <= _gap(limit))
                    )
                ),
                None,
            )
        if hit is None:
            hit = {"limit": limit, "resets_at": resets_at, "_first": when, "_last": when, "_notes": [], "records": 0, "_chats": set()}
            hits.append(hit)
        hit["_last"] = max(hit["_last"], when)
        hit["records"] += 1
        hit["_chats"].add(r.get("session_id"))
    # Notes are matched against the hits' own records, never against other notes joined to them,
    # so the result does not depend on the order notes are looked at. Notes with no record near
    # chain within their chat: Claude Code writes one per turn while the grace allowance lasts.
    named = list(hits)
    alone: dict[object, dict] = {}  # each chat's last note-only hit
    for when, r in timed:
        if (r.get("limit_name") or "other") != UNKNOWN:
            continue
        chat = r.get("session_id")
        near = [
            h
            for h in named
            if chat in h["_chats"]
            and h["_first"] - NOTE_JOINS <= when <= h["_last"] + NOTE_JOINS
            and (h["resets_at"] is None or when.timestamp() < h["resets_at"])
        ]
        if near:
            hit = min(near, key=lambda h: (abs(h["_first"] - when), h["_first"]))
        elif chat in alone and when - alone[chat]["_notes"][-1] <= NOTE_JOINS:
            hit = alone[chat]
        else:
            hit = {"limit": UNKNOWN, "resets_at": None, "_first": when, "_last": when, "_notes": [], "records": 0, "_chats": {chat}}
            hits.append(hit)
            alone[chat] = hit
        if hit["limit"] == UNKNOWN:
            hit["_last"] = max(hit["_last"], when)
        hit["_notes"].append(when)
        hit["records"] += 1
    out = []
    for h in sorted(hits, key=lambda h: min([h["_first"], *h["_notes"]])):
        times = [h["_first"], h["_last"], *h["_notes"]]
        out.append(
            {
                "first_ts": _iso(min(times)),
                "last_ts": _iso(max(times)),
                "limit": h["limit"],
                "resets_at": _reset_iso(h["resets_at"]),
                "records": h["records"],
                "chats": len(h["_chats"]),
            }
        )
    return out


def summarize(conn: sqlite3.Connection, days: period.Days = None, now: datetime | None = None) -> dict:
    """Limit hits as plain numbers. `days`: only hits that began in the last N days."""
    rows = conn.execute(
        "SELECT uuid, ts, session_id, limit_name, resets_at FROM limit_hits ORDER BY ts, uuid"
    ).fetchall()
    hits = group([dict(zip(("uuid", "ts", "session_id", "limit_name", "resets_at"), r, strict=True)) for r in rows])
    if days is not None:
        since = _iso(period.start(days, now))
        hits = [h for h in hits if h["first_ts"] >= since]
    by_limit: dict[str, int] = {}
    by_day: dict[str, int] = {}
    for h in hits:
        by_limit[h["limit"]] = by_limit.get(h["limit"], 0) + 1
        by_day[h["first_ts"][:10]] = by_day.get(h["first_ts"][:10], 0) + 1
    return {
        "hits": len(hits),
        "records": sum(h["records"] for h in hits),
        "by_limit": dict(sorted(by_limit.items(), key=lambda kv: (-kv[1], kv[0]))),
        "by_day": [{"day": day, "hits": n} for day, n in sorted(by_day.items())],  # UTC days
        "list": hits,
        "rule": RULE,
    }
