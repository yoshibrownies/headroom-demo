"""Builds demo mode's throwaway data folder, and points Headroom at it.

`build(root)` makes, all under `root`:

- `claude/projects/`: the made-up logs (`generate.py`), where Claude Code's own folder would be
- `claude/skills/`: empty, so no real skill list is read
- `work/<project>/`: stub files the made-up chats name
- `headroom-data/`: the store, filled by Headroom's own reader, and `mod-log/`, the hold and nudge
  log the mod would have written (scores and point names only, never prompt text)

`environment(demo)` sets `HEADROOM_DATA`, `HEADROOM_SOURCE` and `CLAUDE_CONFIG_DIR` to those folders
for as long as the demo runs, so any code that falls back to a default still lands inside `root`,
never in the real `~/.claude` or `~/.headroom`.
"""

from __future__ import annotations

import json
import os
import random
import sqlite3
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path

from headroom import ingest, store
from headroom.analytics import holds
from headroom.demo import generate
from headroom.rubric import RULES

ENV_NAMES = ("HEADROOM_DEMO", "HEADROOM_DATA", "HEADROOM_SOURCE", "CLAUDE_CONFIG_DIR")
HOLDOUT_EVERY = 8  # in the made-up nudge log, every 8th decision is held back so the card has a baseline


@dataclass(frozen=True)
class Demo:
    root: Path
    claude: Path
    source: Path  # claude/projects
    data: Path
    work: Path


def build(root: Path, now: datetime | None = None, seed: int = generate.SEED) -> Demo:
    """The demo's folders, logs read into the store and the mod's log written. `root` may be new or empty."""
    now = (now or datetime.now(UTC)).astimezone(UTC).replace(microsecond=0)
    root = Path(root)
    claude, data, work = root / "claude", root / "headroom-data", root / "work"
    demo = Demo(root, claude, claude / "projects", data, work)
    (claude / "skills").mkdir(parents=True, exist_ok=True)
    data.mkdir(parents=True, exist_ok=True)
    generate.write_logs(demo.source, work, now, seed=seed)
    ingest.ingest(demo.source, data)
    _write_mod_log(data, now, seed)
    return demo


@contextmanager
def environment(demo: Demo) -> Iterator[Demo]:
    """Headroom's default folders are the demo's, until the block ends (then the old values come back)."""
    wanted = {
        "HEADROOM_DEMO": "1",
        "HEADROOM_DATA": str(demo.data),
        "HEADROOM_SOURCE": str(demo.source),
        "CLAUDE_CONFIG_DIR": str(demo.claude),
    }
    before = {name: os.environ.get(name) for name in ENV_NAMES}
    os.environ.update(wanted)
    try:
        yield demo
    finally:
        for name, value in before.items():
            if value is None:
                os.environ.pop(name, None)
            else:
                os.environ[name] = value


def _stamp(value: str, seconds: float = 0) -> str:
    when = datetime.fromisoformat(value.replace("Z", "+00:00")) + timedelta(seconds=seconds)
    return when.strftime("%Y-%m-%dT%H:%M:%S.000Z")


def _write_mod_log(data: Path, now: datetime, seed: int) -> None:
    """What the mod would have logged for these chats: each hold and what came next, tips, and nudges.

    Built from the scores the reader just stored, so the log agrees with the Analytics numbers."""
    rng = random.Random(seed + 1)
    conn = sqlite3.connect(data / store.DB_NAME)
    conn.row_factory = sqlite3.Row
    try:
        rows = conn.execute(
            """SELECT p.session_id, p.ts, s.verdict, s.met, s.score10, s.goal, s."where", s.context, s.done,
                      s.example, s.constraints, s.plan
               FROM prompt_scores s JOIN prompts p ON p.uuid = s.uuid
               WHERE s.role = 'task' ORDER BY p.session_id, p.ts"""
        ).fetchall()
    finally:
        conn.close()
    by_chat: dict[str, list[sqlite3.Row]] = {}
    for row in rows:
        by_chat.setdefault(row["session_id"], []).append(row)

    folder = data / holds.LOG_DIR
    folder.mkdir(parents=True, exist_ok=True)
    catalog = {"id": "grill-me-before-build", "skill": "grill-me"}
    decisions = 0
    for chat, tasks in by_chat.items():
        entries: list[dict] = []
        nudges_here = 0
        for i, row in enumerate(tasks):
            met = row["met"]
            missing = [p for p in RULES.points if not row[p]]
            base = {"kind": "task", "score10": row["score10"], "met": met, "rules_version": RULES.version}
            if row["verdict"] == "hold":
                entries.append({"t": _stamp(row["ts"], -1), "event": "hold", "missing": missing, **base})
                later = tasks[i + 1] if i + 1 < len(tasks) else None
                if later is not None and later["score10"] > row["score10"]:
                    entries.append({"t": _stamp(later["ts"], -1), "event": "sent_edited", "kind": "task",
                                    "score10": later["score10"], "met": later["met"],
                                    "verdict": later["verdict"], "rules_version": RULES.version})
                else:
                    entries.append({"t": _stamp(row["ts"], 20), "event": "sent_same", "via": "enter"})
            elif row["verdict"] == "nudge":
                entries.append({"t": _stamp(row["ts"], -1), "event": "tip", **base})
            if row["plan"] == 0 and (row["met"] or 0) <= 3 and nudges_here < 3:
                nudges_here += 1
                decisions += 1
                shown = decisions % HOLDOUT_EVERY != 0
                accepted = rng.random() < (0.62 if shown else 0.12)
                head = {"nudge_id": catalog["id"], "skill": catalog["skill"], "shown": shown}
                entries.append({"t": _stamp(row["ts"], -2), "event": "nudge", **head})
                entries.append({"t": _stamp(row["ts"], 60), "event": "nudge_accepted" if accepted else "nudge_ignored", **head})
        if entries:
            (folder / f"{chat}.jsonl").write_text("\n".join(json.dumps(e) for e in entries) + "\n", encoding="utf-8")
