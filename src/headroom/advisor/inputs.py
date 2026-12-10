"""What the rules read. `gather` is the only step that touches the disk, so demo mode can build an
`Inputs` from synthetic data and call the same code."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path

from headroom.memory.profile import Profile


@dataclass(frozen=True)
class Inputs:
    profile: Profile
    startup: dict  # analytics.cost.startup_weight
    tax: dict  # analytics.cost.context_tax
    skills: frozenset[str]  # installed skill names
    days: int = 7
    now: datetime | None = None


def _empty_profile(now: datetime) -> Profile:
    return Profile(now=now.strftime("%Y-%m-%dT%H:%M:%SZ"), half_life_days=14.0, rules_version=None, tasks=0,
                   weighted_tasks=0.0, complex_tasks=0, average=None, complex_average=None, enough_data=False,
                   points=[], weakest=[], coach={})


def gather(days: int = 7, data: Path | None = None, now: datetime | None = None,
           source: Path | None = None, skills_dir: Path | None = None) -> Inputs:
    """Open the store the way analytics/components.py does and build the inputs."""
    from headroom import ingest, skills, store
    from headroom.analytics import cost, holds
    from headroom.memory import profile as profile_mod

    data = data or ingest.data_dir()
    now = now or datetime.now(UTC)
    ingest.ingest(source, data)
    path = data / store.DB_NAME
    dest = skills_dir or skills.default_dest()
    names = frozenset(p.name for p in dest.iterdir() if (p / skills.SKILL_FILE).is_file()) if dest.is_dir() else frozenset()
    if not path.exists():
        empty = {"empty": True, "days": days}
        return Inputs(_empty_profile(now), empty, empty, names, days, now)
    conn = store.connect(path)
    try:
        return Inputs(
            profile_mod.build_profile(conn, now, mod_log_dir=data / holds.LOG_DIR),
            cost.startup_weight(conn, days=days, now=now),
            cost.context_tax(conn, days=days, now=now),
            names, days, now,
        )
    finally:
        conn.close()
