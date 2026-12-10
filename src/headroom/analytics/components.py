"""The analytics components shown on the Analytics page (rule: Sam, 3 Dec).

Each component is one card on the page: an id, a title, a one-line summary, and a data function
that turns the user's replies and a period into the JSON its card draws. The card lives in
`headroom/web/components/<id>.js` and registers a `render(element, data)` function.

The period is the page's timeframe picker: `days` is `period.TODAY` (since local midnight), 7 or
30, or None for everything kept (`analytics/period.py`, the one place a window's start is worked
out). Every data function takes it, so one picker sets every card.

A planned component is registered before it is built, as a socket: its data function answers
`{"status": "not built", ...}` (TASK.md seed 1), and its card says when it arrives. Whoever builds
it replaces `not_built(...)` with a real data function (pure, with tests) and fills in the card.

To add a component: write its data function, add it to `COMPONENTS`, and add
`web/components/<id>.js`. Keep to what can change what the user does.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime

from headroom.analytics import nudges, period, roadmap
from headroom.analytics.logs import Reply

Data = Callable[..., dict]  # (replies, days=7) -> dict

ALL_DAYS_CAP = 365  # "all" on a day-by-day chart: at most a year of days


Headline = Callable[[dict], tuple[str, str]]  # card data -> (value, note) for the overview tile


@dataclass(frozen=True)
class Component:
    id: str  # also the file name of its card and its address on the page (#id)
    title: str
    summary: str
    data: Data
    headline: Headline | None = None  # built cards: their tile on the overview

    @property
    def built(self) -> bool:
        return not getattr(self.data, "is_socket", False)


def short(n: int | float) -> str:
    """A big count at a glance: 950, 12.4k, 20.3M, 896M, 1.2B."""
    for size, unit in ((1e9, "B"), (1e6, "M"), (1e3, "k")):
        if abs(n) >= size:
            value = n / size
            return f"{value:.0f}{unit}" if value >= 100 else f"{value:.1f}{unit}"
    return f"{n:.0f}"


def not_built(component_id: str, message: str) -> Data:
    """The data function of a socket: a component that has its place but no data yet."""

    def data(_replies: list[Reply] | None = None, days: period.Days = 7) -> dict:
        return {"id": component_id, "status": "not built", "headline": None, "message": message, "days": days}

    data.is_socket = True  # type: ignore[attr-defined]
    return data


def _data_dir():
    from headroom import ingest

    return ingest.data_dir()


def _roadmap(replies: list[Reply], days: period.Days = 7, now: datetime | None = None) -> dict:
    if days is None:  # everything: from the first reply kept, up to a year
        now = now or period.now().astimezone()
        first = min((r.ts for r in replies), default=now)
        days = min(max((now - first).days + 1, 1), ALL_DAYS_CAP)
    return roadmap.build(replies, now=now, days=days)


def _holds(_replies: list[Reply] | None = None, days: period.Days = 7) -> dict:
    from headroom.analytics import holds

    return holds.load(days=days, data=_data_dir())


def _model_usage(_replies: list[Reply] | None = None, days: period.Days = 7) -> dict:
    from headroom import store
    from headroom.analytics import usage

    path = _data_dir() / store.DB_NAME
    if not path.exists():
        return {"days": days, "empty": True, "total": 0, "models": []}
    conn = store.connect(path)
    try:
        return usage.model_usage(conn, days=days)
    finally:
        conn.close()


def _session_length(replies: list[Reply], days: period.Days = 7) -> dict:
    from headroom.analytics import usage

    return usage.session_length(replies, days=days)


def _plural(n: int, word: str) -> str:
    return f"{n} {word}{'' if n == 1 else 's'}"


def _roadmap_tile(d: dict) -> tuple[str, str]:
    if d.get("empty"):
        return "0", "No Claude Code replies"
    change = d.get("change_pct")
    note = "No earlier period to compare" if change is None else f"{'up' if change >= 0 else 'down'} {abs(round(change))}% on the period before"
    return short(d["total"]["total"]), note


def _nudges_tile(d: dict) -> tuple[str, str]:
    shown = sum(n["shown"] for n in d.get("nudges", []))
    taken = sum(n["accepted_shown"] for n in d.get("nudges", []))
    return str(shown), f"{taken} taken" if shown else "No nudge shown"


def _holds_tile(d: dict) -> tuple[str, str]:
    if not d.get("holds"):
        return "0", "No prompt held"
    return str(d["holds"]), f"{d['edited']} edited · {d['sent_unchanged']} sent unchanged"


def _limits_tile(d: dict) -> tuple[str, str]:
    hits = d.get("hits", 0)
    return str(hits), "times a usage limit was reached" if hits else "No usage limit reached"


def _models_tile(d: dict) -> tuple[str, str]:
    if d.get("empty"):
        return "–", "No replies"
    top = d["models"][0]
    return top["model"], f"{top['share']}% of tokens · {_plural(len(d['models']), 'model')} in all"


def _sessions_tile(d: dict) -> tuple[str, str]:
    if d.get("empty"):
        return "–", "No chats"
    note = (f"{d['long_share']}% of tokens in {_plural(d['long_chats'], 'chat')} over {d['long_hours']:g} hours"
            if d["long_chats"] else f"No chat over {d['long_hours']:g} hours")
    return f"{d['median_minutes']} min", f"typical chat · {note}"


def _from_store(fn_name: str, empty: dict) -> Data:
    """A card's data function over the store: `analytics.cost.<fn_name>`, or `empty` with no store."""

    def data(_replies: list[Reply] | None = None, days: period.Days = 7) -> dict:
        from headroom import store
        from headroom.analytics import cost

        path = _data_dir() / store.DB_NAME
        if not path.exists():
            return {**empty, "days": days}
        conn = store.connect(path)
        try:
            return getattr(cost, fn_name)(conn, days=days)
        finally:
            conn.close()

    return data


def _startup_tile(d: dict) -> tuple[str, str]:
    if d.get("empty"):
        return "–", "No chats"
    return short(d["median"]), f"typical start of a chat · {d['share']}% of tokens re-read it"


def _tax_tile(d: dict) -> tuple[str, str]:
    if d.get("empty"):
        return "–", "No later task in a chat"
    return f"{d['share']}%", f"of tokens re-read earlier tasks · {_plural(d['big'], 'task')} carried over {short(d['big_at'])}"


def _by_score_tile(d: dict) -> tuple[str, str]:
    if d.get("empty"):
        return "–", "No scored tasks"
    if d.get("weak") is None or d.get("strong") is None:
        return "–", "Too few scored tasks in a band yet"
    return f"{short(d['weak'])} vs {short(d['strong'])}", "median tokens per task, 0-2 vs 5-7 points"


def _moments(_replies: list[Reply] | None = None, days: period.Days = 7) -> dict:
    from headroom import store
    from headroom.analytics import moments

    data = _data_dir()
    entries = moments.read_log(data)
    path = data / store.DB_NAME
    if not path.exists():
        return moments.find(None, entries, days=days)
    conn = store.connect(path)
    try:
        return moments.find(conn, entries, days=days)
    finally:
        conn.close()


def _moments_tile(d: dict) -> tuple[str, str]:
    if d.get("empty"):
        return "–", "Nothing missed"
    held, full = d["held"]["count"], d["carried"]
    return str(held + full["count"]), (
        f"{_plural(held, 'held prompt')} sent unchanged · /clear could have saved about {short(full['saving'])}"
    )


def _limit_hits(_replies: list[Reply] | None = None, days: period.Days = 7) -> dict:
    from headroom import store
    from headroom.analytics import limits

    path = _data_dir() / store.DB_NAME
    if not path.exists():
        return {"hits": 0, "records": 0, "by_limit": {}, "by_day": [], "list": [], "rule": limits.RULE, "days": days}
    conn = store.connect(path)
    try:
        return {**limits.summarize(conn, days=days), "days": days}
    finally:
        conn.close()


COMPONENTS: tuple[Component, ...] = (
    Component(
        id="token-roadmap",
        title="Token roadmap",
        summary="Where your tokens went, cached and new kept apart.",
        data=_roadmap,
        headline=_roadmap_tile,
    ),
    Component(
        id="nudges-helped",
        title="Nudges that helped",
        summary="Did people do what a nudge suggested more often when they saw it than when it was held back?",
        # The mod's own log, plus Claude Code's replies for tokens before and after each nudge.
        data=lambda replies, days=7: nudges.load(days=days, replies=replies),
        headline=_nudges_tile,
    ),
    Component(
        id="holds",
        title="Holds",
        summary="What you did after the mod held a prompt: edited it, sent it anyway, or left it.",
        data=_holds,
        headline=_holds_tile,
    ),
    Component(
        id="limit-hits",
        title="Limit hits",
        summary="How often Claude Code told you a usage limit was reached.",
        data=_limit_hits,
        headline=_limits_tile,
    ),
    Component(
        id="model-usage",
        title="Model usage",
        summary="Which models did the work, and their share of your tokens.",
        data=_model_usage,
        headline=_models_tile,
    ),
    Component(
        id="session-length",
        title="Session length",
        summary="How long your chats run, so you can start fresh earlier.",
        data=_session_length,
        headline=_sessions_tile,
    ),
    # Sockets: planned components with their place and no data yet (TASK.md table 3.3). "Projects
    # worked in" was dropped (Sam, 7 Dec): Token roadmap's "Where it went" shows the projects.
    Component(
        id="startup-weight",
        title="Startup weight",
        summary="Tokens loaded at the start of every chat, before you type.",
        data=_from_store("startup_weight", {"empty": True, "chats": 0, "projects": []}),
        headline=_startup_tile,
    ),
    Component(
        id="context-tax",
        title="Context tax",
        summary="Tokens an old chat carries into a new task.",
        data=_from_store("context_tax", {"empty": True, "tasks": 0, "projects": []}),
        headline=_tax_tile,
    ),
    Component(
        id="tokens-by-score",
        title="Tokens per task by score",
        summary="What a task costs, by how specific its prompt was.",
        data=_from_store("tokens_by_score", {"empty": True, "tasks": 0, "bands": []}),
        headline=_by_score_tile,
    ),
    Component(
        id="moments",
        title="Moments",
        summary="Moments where you could have done better: a held prompt sent anyway, a new task in a full chat.",
        data=_moments,
        headline=_moments_tile,
    ),
    Component(
        id="tool-output-bloat",
        title="Tool-output bloat",
        summary="Tokens spent reading long tool output.",
        data=not_built("tool-output-bloat", "Tool-output bloat is not built yet."),
    ),
    Component(
        id="retry-by-point",
        title="Retry rate by missing point",
        summary="Which missing point leads to the most redos.",
        data=not_built("retry-by-point", "Retry rate by missing point comes after the top five analytics."),
    ),
    Component(
        id="model-fit",
        title="Model fit",
        summary="Tasks a smaller model could have done.",
        data=not_built("model-fit", "Model fit comes with the model router (Sat 12 Dec)."),
    ),
)


def get(component_id: str) -> Component | None:
    return next((c for c in COMPONENTS if c.id == component_id), None)


BUILT_ORDER: tuple[str, ...] = tuple(c.id for c in COMPONENTS if c.built)


def listing() -> list[dict]:
    return [{"id": c.id, "title": c.title, "summary": c.summary, "built": c.built} for c in COMPONENTS]


def overview(replies: list[Reply], days: period.Days = 7) -> list[dict]:
    """One tile per built card: its headline value and a short note. A card that fails shows a dash."""
    tiles = []
    for c in COMPONENTS:
        if not c.built or c.headline is None:
            continue
        try:
            value, note = c.headline(c.data(replies, days))
        except Exception:  # noqa: BLE001 (one card's failure never hides the others)
            value, note = "–", "Could not be read"
        tiles.append({"id": c.id, "title": c.title, "value": value, "note": note})
    return tiles
