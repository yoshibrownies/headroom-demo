"""The files the platform app writes, kept apart from the read-only memory facade (TASK.md 3.1):
for now the latest prompts built on the Plan and build page.

`<data folder>/plan-prompts.json` holds the last `MAX_PROMPTS` prompts saved there, newest first,
each with its score. It is prompt text, so it stays on this computer: never in the repository,
never sent anywhere, readable by this user only (mode 600). A damaged or missing file reads as
"no prompts yet", never as an error.
"""

from __future__ import annotations

import json
import os
import tempfile
from datetime import UTC, datetime
from pathlib import Path

from headroom.rubric import engine

PROMPTS_FILE = "plan-prompts.json"
MAX_PROMPTS = 10
MAX_CHARS = 10_000  # longer than any prompt anyone types; refuses a pasted file


def score_view(text: str) -> dict:
    """The rubric engine's score of `text` as the page draws it: the same rules as the mod, never
    a copy of them. No project folder, so Where counts a named file without checking it exists."""
    from headroom.rubric.rules import RULES

    s = engine.score(text)
    # A point is lit when it has a bar (scoring v5), the meaning the mod shows: a bare request
    # ("build a website") leaves Goal unlit and asked for, though the verdict counts it.
    return {
        "met": s.covered,
        "of": len(RULES.points),
        "score10": s.score10,
        "points": {
            p: {
                "label": RULES.labels[p],
                "met": s.points[p].bars > 0,
                "bars": s.points[p].bars,
                "evidence": s.points[p].evidence if s.points[p].bars > 0 else "",
            }
            for p in RULES.points
        },
        "missing": [RULES.labels[p] for p in s.missing],
        "rules_version": RULES.version,
    }


def _path(data: Path) -> Path:
    return data / PROMPTS_FILE


def load_prompts(data: Path) -> list[dict]:
    """The saved prompts, newest first. One saved under other rules (`rules_version` differs, or is
    missing as before scoring v5) is scored again, so the page never mixes two scales."""
    from headroom.rubric.rules import RULES

    try:
        entries = json.loads(_path(data).read_text())
    except (OSError, ValueError):
        return []
    if not isinstance(entries, list):
        return []
    kept = [
        e for e in entries
        if isinstance(e, dict) and isinstance(e.get("text"), str) and isinstance(e.get("score10"), (int, float))
    ][:MAX_PROMPTS]
    return [e if e.get("rules_version") == RULES.version else _rescored(e) for e in kept]


def _rescored(entry: dict) -> dict:
    s = score_view(entry["text"])
    return {**entry, "score10": s["score10"], "met": s["met"], "rules_version": s["rules_version"]}


def _write(data: Path, entries: list[dict]) -> None:
    data.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=data, prefix=".plan-prompts-", suffix=".json")
    try:
        with os.fdopen(fd, "w") as f:
            json.dump(entries, f, indent=1)
        os.chmod(tmp, 0o600)
        os.replace(tmp, _path(data))
    except BaseException:
        Path(tmp).unlink(missing_ok=True)
        raise


def save_prompt(data: Path, text: str, now: datetime | None = None) -> list[dict]:
    """Scores `text` with the rubric engine and keeps it first; an exact repeat moves to the top
    instead of being kept twice. Returns the prompts, newest first."""
    text = text.strip()
    s = score_view(text)
    entry = {
        "text": text,
        "score10": s["score10"],
        "met": s["met"],
        "rules_version": s["rules_version"],
        "saved_at": (now or datetime.now(UTC)).strftime("%Y-%m-%dT%H:%M:%SZ"),
    }
    entries = [entry] + [e for e in load_prompts(data) if e["text"] != text]
    entries = entries[:MAX_PROMPTS]
    _write(data, entries)
    return entries


def delete_prompts(data: Path) -> bool:
    """Removes the saved prompts file; True if there was one."""
    try:
        _path(data).unlink()
    except FileNotFoundError:
        return False
    return True
