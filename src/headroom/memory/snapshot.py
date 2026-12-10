"""The snapshot file the mod reads (`<data folder>/snapshot.json`): the hot path reads this small
precomputed file, never the database (docs/specs/2026-12-02-mod-framework.md, design doc option C).

Written after every `headroom ingest` (and so by every command that ingests first, such as
`headroom profile` and `headroom scores`). Only these keys, no prompt text:

- `snapshot_version`: 1. The mod ignores a file with any other version (built-in defaults).
- `generated_at`: when the profile was built, UTC ISO-8601.
- `rules_version`: the rules (`rules.json` `version`) the stored scores were made with.
- `enough_data`: at least `MIN_TASKS` tasks; the mod only personalises when this is true.
- `tasks`: how many tasks the profile rests on.
- `weakest`: point names with a miss rate above 0, most missed first.
- `miss_rate`: each of the 7 points' weighted miss rate, 0..1.
- `projects` (added 5 Dec, optional, so still version 1): one entry per project with scored
  tasks, newest first, at most `MAX_PROJECTS`: `key` (`store.project_key`: the first 12 hex
  digits of the SHA-1 of the project folder, a Claude Code worktree folded into its repository),
  `tasks`, `enough_data` and `weakest`, the same as the top-level keys but counting that
  project's chats only. No folder path or name: the mod hashes the folder it runs in the same
  way to find its entry, and takes the name from its own folder.

Always built with the default half-life (14 days), whatever `headroom profile --half-life` asks
for, so the order the mod shows never depends on which command ran last.

Where it goes: Python's data folder, `~/.headroom` (`ingest.data_dir()`). The mod finds the same
folder by the same rule (`mod/hooks/datadir.ts`): `HEADROOM_DATA` when set, `~` expanded; else
`.headroom` in the home folder, USERPROFILE on Windows (as `Path.home()` there) and HOME elsewhere.
It reads the snapshot and the nudge catalog there and writes its hold log there.
"""

from __future__ import annotations

import json
import os
import tempfile
from datetime import UTC, datetime
from pathlib import Path

from headroom.memory.profile import Profile, build_profile
from headroom.rubric.rules import RULES

SNAPSHOT_VERSION = 1
FILE_NAME = "snapshot.json"
MAX_PROJECTS = 40  # well under the mod's 64 KiB read limit (an entry is about 200 bytes)


def build_snapshot(profile: Profile, rules_version: int | None, projects: list[dict] | None = None) -> dict:
    """The snapshot's contents: counts, rates, point names and (with `projects`) project hashes."""
    data = {
        "snapshot_version": SNAPSHOT_VERSION,
        "generated_at": profile.now,
        "rules_version": rules_version,
        "enough_data": profile.enough_data,
        "tasks": profile.tasks,
        "weakest": list(profile.weakest),
        "miss_rate": {s.point: s.miss_rate for s in profile.points},
    }
    if projects is not None:
        data["projects"] = projects
    return data


def build_projects(conn, now: datetime) -> list[dict]:
    """One entry per project with scored tasks, newest first, at most `MAX_PROJECTS`."""
    from headroom import store

    groups: dict[str, dict] = {}  # project key -> its chats and newest task
    rows = conn.execute(
        """SELECT s.session_id, s.cwd, MAX(p.ts)
           FROM sessions s JOIN prompts p ON p.session_id = s.session_id
           JOIN prompt_scores ps ON ps.uuid = p.uuid AND ps.role = 'task'
           WHERE s.cwd IS NOT NULL AND s.cwd != ''
           GROUP BY s.session_id"""
    ).fetchall()
    for session_id, cwd, last in rows:
        group = groups.setdefault(store.project_key(cwd), {"sessions": [], "last": ""})
        group["sessions"].append(session_id)
        group["last"] = max(group["last"], last or "")
    newest = sorted(groups.items(), key=lambda kv: kv[1]["last"], reverse=True)[:MAX_PROJECTS]
    out = []
    for key, group in newest:
        p = build_profile(conn, now, sessions=group["sessions"])
        out.append({"key": key, "tasks": p.tasks, "enough_data": p.enough_data, "weakest": list(p.weakest)})
    return out


def write_snapshot(path: Path, data: dict) -> None:
    """Write `data` to `path` in one step: a temp file in the same folder, then `os.replace`, so
    a reader sees the old file or the new one, never half of one. Raises on failure (and leaves
    no temp file behind)."""
    path.parent.mkdir(parents=True, exist_ok=True)
    text = json.dumps(data, sort_keys=True, separators=(",", ":"), ensure_ascii=False) + "\n"
    fd, tmp = tempfile.mkstemp(prefix=".snapshot-", suffix=".tmp", dir=path.parent)
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as f:
            f.write(text)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, path)
    except BaseException:
        Path(tmp).unlink(missing_ok=True)
        raise


def refresh(data: Path, now: datetime | None = None) -> bool:
    """Rebuild the snapshot from the store in `data`. Never raises: a snapshot that cannot be
    built or written must not fail the ingest that called it. True when it was written."""
    from headroom import store
    from headroom.memory import nudges

    try:
        conn = store.connect(data / store.DB_NAME)
        try:
            when = now or datetime.now(UTC)
            profile = build_profile(conn, when)  # no hold log: not needed here
            try:
                projects = build_projects(conn, when)
            except Exception:  # noqa: BLE001 (projects are extra: the rest of the snapshot still goes)
                projects = None
        finally:
            conn.close()
        write_snapshot(data / FILE_NAME, build_snapshot(profile, RULES.version, projects))
        nudges.publish(data)  # the mod's nudge catalog, next to the snapshot; fails quietly
        return True
    except Exception:  # noqa: BLE001 (any failure here must leave the ingest running)
        return False
