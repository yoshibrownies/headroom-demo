"""The timeframe of an analytics number: where its window starts. One definition for every card.

`days` is the period every data function takes:

- an int N: the last N x 24 hours up to now (7d, 30d; `headroom holds --days N`);
- `TODAY`: since midnight in the computer's local time zone (Sam, 7 Dec), not the last 24 hours;
- None: everything kept.

Stored times are UTC ISO strings, so the start is turned into UTC before it is compared.
`now()` is the one clock the analytics read when no moment is passed in; tests replace it.
"""

from __future__ import annotations

from datetime import UTC, datetime, time, timedelta, tzinfo

TODAY = "today"  # a JSON-safe marker: it is echoed back as the card's `days`

Days = int | str | None


def now() -> datetime:
    """The current moment, in UTC."""
    return datetime.now(UTC)


def length(days: int | str) -> timedelta:
    """How long one period is: N x 24 hours, or one day for today (for "the period before")."""
    return timedelta(days=1 if days == TODAY else days)


def start(days: Days, at: datetime | None = None, tz: tzinfo | None = None) -> datetime | None:
    """When the window up to `at` (default: `now()`) begins, in UTC; None for everything.

    A naive `at` is UTC. `tz` is the local zone for today's midnight; None is the computer's own."""
    if days is None:
        return None
    at = at or now()
    if at.tzinfo is None:
        at = at.replace(tzinfo=UTC)
    if days == TODAY:
        local_day = at.astimezone(tz).date()
        midnight = datetime.combine(local_day, time.min)  # naive, so a DST day gets its own offset
        midnight = midnight.replace(tzinfo=tz) if tz is not None else midnight.astimezone()
        return midnight.astimezone(UTC)
    return (at - timedelta(days=days)).astimezone(UTC)


def since(days: Days, at: datetime | None = None, tz: tzinfo | None = None) -> str | None:
    """`start` as the text stored times are compared with ("2026-12-07T05:00:00"), or None."""
    moment = start(days, at, tz)
    return None if moment is None else moment.strftime("%Y-%m-%dT%H:%M:%S")
