"""One read-only way in to everything Headroom remembers (docs/specs/2026-12-06-platform-framework.md
section 4.1), for the platform app's Profile page.

Each layer answers the same shape:

- `{"layer": name, "status": "ok", "data": ...}`: the layer is built and has data;
- `{"layer": name, "status": "no data", "message": ...}`: built, but nothing kept yet (no store,
  no snapshot, fewer tasks than it needs, or a store it cannot read);
- `{"layer": name, "status": "not built", "message": ...}`: its module is not on `main` yet.

The layers: `profile`, `snapshot`, `nudge_rates`, `episodes`, `limit_hits`, and `search(query)`,
a socket for the advisor. No page uses search yet.

Read-only: the store is opened read-only (SQLite `mode=ro`), so no data is changed (SQLite may
open its own -wal/-shm lock files next to a WAL store); nothing is ingested or rebuilt, and the
vector cache is never touched (search here is keywords only). It answers counts,
scores, point names and ids, never prompt text. Memory never changes the score shown.

Off the Enter path: only `headroom.web` imports this (a test checks it), never the mod's hooks or
the commands the mod runs.
"""

from __future__ import annotations

import importlib.util
import json
import sqlite3
from collections.abc import Callable
from contextlib import closing
from datetime import UTC, datetime
from pathlib import Path

DB_NAME = "headroom.db"  # store.DB_NAME, named here so a missing store module is "not built"
HOLD_LOG = "mod-log"  # analytics/holds.py LOG_DIR
SNAPSHOT = "snapshot.json"  # memory/snapshot.py FILE_NAME

# layer -> (the module it needs on `main`, what it is)
LAYERS: dict[str, tuple[str, str]] = {
    "profile": ("headroom.memory.profile", "the points you usually miss, and how holds went"),
    "snapshot": ("headroom.memory.snapshot", "what the mod reads at Enter, per project too"),
    "nudge_rates": ("headroom.memory.profile", "how often you took each nudge"),
    "episodes": ("headroom.memory.episodes", "each task and how it went"),
    "limit_hits": ("headroom.analytics.limits", "when you reached a usage limit"),
    "search": ("headroom.memory.search", "find past tasks like these words"),
}

OK, NO_DATA, NOT_BUILT = "ok", "no data", "not built"


def _built(module: str) -> bool:
    try:
        return importlib.util.find_spec(module) is not None
    except ModuleNotFoundError:  # a missing parent package
        return False


class Memory:
    """Every memory layer over one data folder (`~/.headroom` unless a test gives its own)."""

    def __init__(self, data: Path | None = None, now: datetime | None = None) -> None:
        if data is None:
            from headroom import ingest

            data = ingest.data_dir()
        self.data = Path(data)
        self.now = now

    # ---------- the shape ----------

    def _answer(self, layer: str, build: Callable[[], object]) -> dict:
        module, _ = LAYERS[layer]
        if not _built(module):
            return {"layer": layer, "status": NOT_BUILT, "message": "Not built yet."}
        try:
            data = build()
        except (sqlite3.Error, OSError, ValueError, KeyError, TypeError):
            data = None
        if data is None:
            return {"layer": layer, "status": NO_DATA, "message": "No data yet."}
        return {"layer": layer, "status": OK, "data": data}

    def _store(self) -> sqlite3.Connection | None:
        """The store, read-only, or None if there is none. Never creates or migrates it."""
        path = self.data / DB_NAME
        if not path.is_file():
            return None
        return sqlite3.connect(f"{path.resolve().as_uri()}?mode=ro", uri=True)

    def _when(self) -> datetime:
        return self.now or datetime.now(UTC)

    # ---------- the layers ----------

    def profile(self) -> dict:
        def build():
            from headroom.memory import profile

            conn = self._store()
            if conn is None:
                return None
            with closing(conn):
                p = profile.build_profile(conn, self._when(), mod_log_dir=self.data / HOLD_LOG)
            if not p.tasks:
                return None
            return p.to_dict()

        return self._answer("profile", build)

    def snapshot(self) -> dict:
        def build():
            path = self.data / SNAPSHOT
            if not path.is_file():
                return None
            body = json.loads(path.read_text(encoding="utf-8"))
            return body if isinstance(body, dict) else None

        return self._answer("snapshot", build)

    def nudge_rates(self) -> dict:
        def build():
            from headroom.memory import profile

            folder = self.data / HOLD_LOG
            rates = profile.nudge_rates(folder) if folder.is_dir() else {}
            return rates or None

        return self._answer("nudge_rates", build)

    def episodes(self) -> dict:
        def build():
            from headroom.memory import episodes

            conn = self._store()
            if conn is None:
                return None
            with closing(conn):
                found = episodes.build(conn)
            return episodes.summarize(found) if found else None  # counts only, never the words

        return self._answer("episodes", build)

    def limit_hits(self, days: int | None = None) -> dict:
        def build():
            from headroom.analytics import limits

            conn = self._store()
            if conn is None:
                return None
            with closing(conn):
                return limits.summarize(conn, days=days)

        return self._answer("limit_hits", build)

    def search(self, query: str, limit: int = 5) -> dict:
        """Past tasks like `query`, best first: ids, scores and ranks, never the words.
        Keywords only (the meaning model's cache is never written from here)."""

        def build():
            from headroom.memory import search

            conn = self._store()
            if conn is None or not query.strip():
                return None
            with closing(conn):
                result = search.search(conn, query, limit=limit, meaning="off (read-only)")
            return [
                {
                    "uuid": h.episode.uuid,
                    "ts": h.episode.ts,
                    "score10": h.episode.score10,
                    "missing": h.episode.missing,
                    "score": h.score,
                    "keyword_rank": h.keyword_rank,
                }
                for h in result.hits
            ]

        return self._answer("search", build)

    def project_names(self) -> dict[str, str]:
        """Each project's folder name by its key (the snapshot's `key`), for the Profile page. Names
        only, never paths; they stay on this computer. Empty if the store cannot be read."""
        from headroom import store

        try:
            conn = self._store()
            if conn is None:
                return {}
            with closing(conn):
                rows = conn.execute("SELECT DISTINCT cwd FROM sessions WHERE cwd IS NOT NULL AND cwd != ''").fetchall()
        except sqlite3.Error:
            return {}
        return {store.project_key(cwd): store.project_name(cwd) for (cwd,) in rows}

    def layers(self) -> dict[str, dict]:
        """Every layer's answer, search left out (it needs words to look for)."""
        return {
            "profile": self.profile(),
            "snapshot": self.snapshot(),
            "nudge_rates": self.nudge_rates(),
            "episodes": self.episodes(),
            "limit_hits": self.limit_hits(),
        }
