"""Headroom's memory (PLAN.md 1.3 Memory): what Headroom has learnt about the user over time.

- `profile.py`: the user profile, the points usually missed (recent tasks count more) and how
  the person answers the Prompt Coach's holds. Computed from the store and the mod's hold log;
  scores, counts and point names only, never prompt text.
- `snapshot.py`: the small file the mod reads (`<data folder>/snapshot.json`), rewritten after
  every ingest: the points usually missed, most missed first. Counts and point names only.
- `episodes.py`: each task the user gave Claude, with its score, its token cost and how it went
  (follow-ups, redos, interrupts, refused tools), built from the store (PLAN.md 1.3 "episodes").
- `search.py`: search over past prompts: keywords (SQLite FTS5) and, with the optional fastembed
  package, meaning (BGE-small), joined by reciprocal rank fusion. Never at Enter.
"""

from headroom.memory.profile import MIN_TASKS, Profile, build_profile

__all__ = ["MIN_TASKS", "Profile", "build_profile"]
