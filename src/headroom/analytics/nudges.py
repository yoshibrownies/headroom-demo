"""Did the nudges help? The numbers behind the "Nudges that helped" component.

The mod logs, per chat, each nudge it decided (`nudge`, with `shown` true or false) and what the
person did in their next two prompts (`nudge_accepted` or `nudge_ignored`); see
`mod/hooks/optimizer.ts`. Counts and names only, never prompt text.

About 10% of nudges are held back: decided, logged, but not shown. Those people are the baseline.
A nudge "helped" when the share who did the suggested thing is clearly higher with the nudge shown
than when it was held back. Both groups need enough examples first; until then the honest answer
is "too early". This module reads and counts; it writes nothing.

Tokens before and after (PLAN.md 1.3: each nudge "is logged with ... tokens before and after"):
for every nudge decided in a chat, the chat's own replies (Claude Code's token counts, from the
store; helpers left out) are grouped by the prompt they answered. "Before" is the average tokens
per prompt over the TOKEN_WINDOW prompts before the one that fired the nudge, "after" over the
TOKEN_WINDOW prompts after it; the nudge's own prompt is skipped, since the person could not act on
the nudge yet. Each nudge gets after/before - 1, and each group (shown, held back) shows its middle
chat by that change (its before, after and change together), so the held-back group shows how much
tokens grow anyway as a chat goes on. Shown next to the uptake;
the verdict is still decided by uptake (whether "helped" should mean tokens is the founders' call).
A handoff nudge gets no token figure: taking it means /clear, which starts a new chat, so its
"after" is never in the same chat.
"""

from __future__ import annotations

import json
from bisect import bisect_left
from collections import defaultdict
from collections.abc import Iterable
from datetime import datetime
from fractions import Fraction
from pathlib import Path

from headroom.analytics import period

LOG_DIR = "mod-log"
EVENTS = ("nudge", "nudge_accepted", "nudge_ignored")
# Each group (shown, held back) needs at least this many nudges before a verdict is given.
MIN_GROUP = 5
# The shown group must beat the held-back group by at least this many points to count as "helped".
# Compared exactly from the counts (as a Fraction), never from rounded rates: 6 of 10 against 5 of
# 10 is exactly 10 points and counts.
MIN_LIFT = Fraction(1, 10)
# Prompts compared on each side of the nudge's own prompt. A placeholder, like the other
# thresholds, until the design review settles it.
TOKEN_WINDOW = 3
# Taking these nudges starts a new chat (/clear), so their tokens cannot be compared in the same chat.
NEW_CHAT_SKILLS = frozenset({"handoff"})


def read(folder: Path) -> list[dict]:
    """Every readable nudge entry. Damaged lines and other events are skipped."""
    entries: list[dict] = []
    if not folder.is_dir():
        return entries
    for path in sorted(folder.glob("*.jsonl")):
        for line in path.read_text(encoding="utf-8", errors="replace").splitlines():
            try:
                entry = json.loads(line)
            except json.JSONDecodeError:
                continue
            if (
                isinstance(entry, dict)
                and entry.get("event") in EVENTS
                and isinstance(entry.get("t"), str)
                and isinstance(entry.get("nudge_id"), str)
            ):
                entry["session"] = path.stem
                entries.append(entry)
    return entries


def _rate(done: int, of: int) -> float | None:
    return round(done / of, 3) if of else None


def verdict(shown: int, accepted_shown: int, held: int, accepted_held: int) -> str:
    """From the counts, so no rounding can move a lift of exactly MIN_LIFT below it."""
    if shown < MIN_GROUP or held < MIN_GROUP:
        return "too_early"
    lift = Fraction(accepted_shown, shown) - Fraction(accepted_held, held)
    return "helped" if lift >= MIN_LIFT else "no_clear_effect"


def _when(value: str) -> datetime | None:
    try:
        ts = datetime.fromisoformat(value)
    except ValueError:
        return None
    return ts if ts.tzinfo else None


def _per_prompt(replies: Iterable) -> dict[str, tuple[list[datetime], list[int], dict[int, int]]]:
    """Per chat: when each prompt's first reply came (oldest first), those prompts' numbers, and
    tokens per prompt number. Helpers are left out."""
    chats: dict[str, list] = defaultdict(list)
    for r in replies:
        if not r.helper:
            chats[r.chat_id].append(r)
    out = {}
    for chat, rs in chats.items():
        tokens: dict[int, int] = defaultdict(int)
        first: dict[int, datetime] = {}
        for r in rs:
            tokens[r.prompt_no] += r.cache_read + r.cache_write + r.input + r.output
            if r.prompt_no not in first or r.ts < first[r.prompt_no]:
                first[r.prompt_no] = r.ts
        starts = sorted((when, number) for number, when in first.items())
        out[chat] = ([w for w, _ in starts], [n for _, n in starts], dict(tokens))
    return out


def token_change(chat: tuple[list[datetime], list[int], dict[int, int]] | None, t: datetime) -> tuple[float, float] | None:
    """Average tokens per prompt before and after a nudge decided at `t`, or None without both.

    The nudge's prompt is the first prompt whose first reply came after `t`. Not simply the first
    reply after `t`: a prompt typed while Claude was still answering the one before (queued) is
    logged at Enter, and the earlier prompt's last replies come after it."""
    if chat is None:
        return None
    starts, numbers, tokens = chat
    i = bisect_left(starts, t)
    if i == len(starts):
        return None
    fired = numbers[i]
    before = [tokens[n] for n in range(fired - TOKEN_WINDOW, fired) if n in tokens]
    after = [tokens[n] for n in range(fired + 1, fired + 1 + TOKEN_WINDOW) if n in tokens]
    if not before or not after:
        return None
    return sum(before) / len(before), sum(after) / len(after)


def _token_summary(pairs: list[tuple[float, float]]) -> dict:
    """The middle chat by change (the lower middle for an even count), so the change, the before
    and the after shown together all come from the same chat and always agree."""
    usable = sorted((after / before - 1, before, after) for before, after in pairs if before > 0)
    if not usable:
        return {"n": 0, "before": None, "after": None, "change": None}
    change, before, after = usable[(len(usable) - 1) // 2]
    return {"n": len(usable), "before": round(before), "after": round(after), "change": round(change, 3)}


def build(entries: list[dict], days: period.Days = None, now: datetime | None = None, replies: Iterable | None = None) -> dict:
    """Per nudge: how often it fired, how often people did the suggested thing with and without it,
    and (given Claude Code's replies) tokens per prompt before and after it."""
    if days is not None:
        since = period.since(days, now)
        entries = [e for e in entries if e["t"] >= since]

    chats = _per_prompt(replies) if replies is not None else {}
    pairs: dict[str, dict[str, list]] = defaultdict(lambda: {"shown": [], "held_back": []})
    stats: dict[str, dict] = {}
    for e in entries:
        s = stats.setdefault(
            e["nudge_id"],
            {"skill": e.get("skill") if isinstance(e.get("skill"), str) else "", "shown": 0, "held_back": 0,
             "accepted_shown": 0, "accepted_held_back": 0, "ignored_shown": 0, "ignored_held_back": 0},
        )
        group = "shown" if e.get("shown") is True else "held_back"
        if e["event"] == "nudge":
            s[group] += 1
            when = _when(e["t"])
            pair = token_change(chats.get(e["session"]), when) if when is not None else None
            if pair is not None:
                pairs[e["nudge_id"]][group].append(pair)
        elif e["event"] == "nudge_accepted":
            s[f"accepted_{group}"] += 1
        else:
            s[f"ignored_{group}"] += 1

    nudges = []
    for nudge_id, s in sorted(stats.items(), key=lambda kv: -(kv[1]["shown"] + kv[1]["held_back"])):
        shown_rate = _rate(s["accepted_shown"], s["shown"])
        held_rate = _rate(s["accepted_held_back"], s["held_back"])
        exact = (
            Fraction(s["accepted_shown"], s["shown"]) - Fraction(s["accepted_held_back"], s["held_back"])
            if s["shown"] and s["held_back"] else None
        )
        nudges.append(
            {
                "id": nudge_id,
                **s,
                "shown_rate": shown_rate,
                "held_back_rate": held_rate,
                "lift": round(float(exact), 3) if exact is not None else None,
                # Whole points the card shows, rounded toward zero from the exact gap, so the card
                # never shows "10 points" for a gap the verdict counts as under 10.
                "lift_points": int(abs(exact) * 100) if exact is not None else None,
                "verdict": verdict(s["shown"], s["accepted_shown"], s["held_back"], s["accepted_held_back"]),
                "tokens": None if replies is None or s["skill"] in NEW_CHAT_SKILLS else {
                    group: _token_summary(pairs[nudge_id][group]) for group in ("shown", "held_back")
                },
                "tokens_note": "new_chat" if s["skill"] in NEW_CHAT_SKILLS else "",
            }
        )
    return {
        "days": days,
        "empty": not nudges,
        "min_group": MIN_GROUP,
        "token_window": TOKEN_WINDOW,
        "nudges": nudges,
        "chats": len({e["session"] for e in entries}),
    }


def load(days: period.Days = None, data: Path | None = None, replies: Iterable | None = None) -> dict:
    from headroom import platform

    return build(read((data or platform.data_dir()) / LOG_DIR), days, replies=replies)
