"""What happened after Headroom held a prompt: the summary behind `headroom holds`.

The mod writes one small log file per chat in `<data folder>/mod-log/` (see
`mod/hooks/log.ts`): each hold, tip and skipped hold, and what the person did next.
Those files hold scores and point names only, never prompt text. This module
reads them and counts; it writes nothing.

"Helped" means: after a hold, the person sent a different prompt that scored higher. Two scores
are compared only when the same rules scored them (`rules_version`, absent before version 5), so a
version 4 hold is never set against a version 5 edit (review of scoring v5).
"""

from __future__ import annotations

import json
from datetime import datetime
from pathlib import Path

from headroom.analytics import period

LOG_DIR = "mod-log"
EVENTS = ("hold", "tip", "sent_same", "sent_edited", "skip", "dismiss")


def read(folder: Path) -> list[dict]:
    """Every readable entry, oldest first within each chat. Damaged lines are skipped."""
    entries: list[dict] = []
    if not folder.is_dir():
        return entries
    for path in sorted(folder.glob("*.jsonl")):
        for line in path.read_text(encoding="utf-8", errors="replace").splitlines():
            try:
                entry = json.loads(line)
            except json.JSONDecodeError:
                continue
            if isinstance(entry, dict) and entry.get("event") in EVENTS and isinstance(entry.get("t"), str):
                entry["session"] = path.stem
                entries.append(entry)
    return entries


def summarize(entries: list[dict], days: period.Days = None, now: datetime | None = None) -> dict:
    """The summary as plain numbers. `days`: only entries from the last N days."""
    if days is not None:
        since = period.since(days, now)
        entries = [e for e in entries if e["t"] >= since]

    counts = {event: 0 for event in EVENTS}
    improved = now_ok = 0
    gains: list[float] = []
    missing: dict[str, int] = {}
    open_hold: dict[str, dict] = {}  # chat -> its last hold with no answer yet

    for e in sorted(entries, key=lambda e: (e["session"], e["t"])):
        event, chat = e["event"], e["session"]
        counts[event] += 1
        if event == "hold":
            open_hold[chat] = e
            for point in e.get("missing") or []:
                missing[point] = missing.get(point, 0) + 1
        elif event == "sent_edited":
            before = open_hold.pop(chat, None)
            old, new = (before or {}).get("score10"), e.get("score10")
            same_rules = (before or {}).get("rules_version") == e.get("rules_version")
            if isinstance(old, (int, float)) and isinstance(new, (int, float)) and same_rules:
                gains.append(new - old)
                improved += new > old
            now_ok += e.get("verdict") in ("nudge", "silent", "pass")
        elif event in ("sent_same", "dismiss"):
            open_hold.pop(chat, None)

    dates = sorted(e["t"] for e in entries)
    holds = counts["hold"]
    return {
        "days": days,
        "first": dates[0][:10] if dates else None,
        "last": dates[-1][:10] if dates else None,
        "chats": len({e["session"] for e in entries}),
        "holds": holds,
        "edited": counts["sent_edited"],
        "improved": improved,
        "no_longer_weak": now_ok,
        "average_gain": round(sum(gains) / len(gains), 1) if gains else None,
        "sent_unchanged": counts["sent_same"],
        "dismissed": counts["dismiss"],
        "unanswered": max(holds - counts["sent_edited"] - counts["sent_same"] - counts["dismiss"], 0),
        "skipped_with_marker": counts["skip"],
        "tips": counts["tip"],
        "missing_at_hold": sorted(missing.items(), key=lambda kv: (-kv[1], kv[0])),
    }


def load(days: period.Days = None, data: Path | None = None) -> dict:
    from headroom import platform

    return summarize(read((data or platform.data_dir()) / LOG_DIR), days)


def _pct(n: int, total: int) -> str:
    return f"{round(100 * n / total)}%" if total else "0%"


def report(s: dict) -> str:
    """The summary as the lines `headroom holds` prints."""
    n = s["days"]
    span = "all time" if n is None else "today" if n == period.TODAY else f"last {n} day" + ("" if n == 1 else "s")
    if not (s["holds"] or s["tips"] or s["skipped_with_marker"]):
        return f"Holds ({span}): nothing logged yet. The mod logs from the first hold after it is installed.\n"
    h = s["holds"]
    out = [
        f"Holds ({span}: {s['first']} to {s['last']}, {s['chats']} chat" + ("" if s["chats"] == 1 else "s") + ")",
        "",
        f"Prompts held: {h}",
        f"  edited and sent    {s['edited']:>4}  {_pct(s['edited'], h):>4}",
        f"  sent unchanged     {s['sent_unchanged']:>4}  {_pct(s['sent_unchanged'], h):>4}",
        f"  panel closed       {s['dismissed']:>4}  {_pct(s['dismissed'], h):>4}",
        f"  nothing sent after {s['unanswered']:>4}  {_pct(s['unanswered'], h):>4}",
    ]
    if s["edited"]:
        out += [
            "",
            f"Of the {s['edited']} edited: {s['improved']} scored higher, {s['no_longer_weak']} were no longer weak",
        ]
        if s["average_gain"] is not None:
            out.append(f"Average change after editing: {s['average_gain']:+.1f} points out of 10")
    out += ["", f"Holds skipped with !!: {s['skipped_with_marker']}", f"One-line tips shown: {s['tips']}"]
    if s["missing_at_hold"]:
        out += ["", "Missing most often when held:"]
        out += [f"  {point:<12} {count:>4}" for point, count in s["missing_at_hold"]]
    return "\n".join(out) + "\n"
