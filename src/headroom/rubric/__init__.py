"""Headroom's 7-point rubric (PLAN.md 1.3, docs/rubric.md).

- `rules.json`: the ONE rule file, shared with the mod (copied into the mod by
  `scripts/gen_mod_rules.py`, because the mod cannot open files while it runs).
- `rules.py`: loads it and compiles each pattern the way JavaScript reads it.
- The engine (score, complex check, decision) comes in step 3 of the rubric plan.
"""

from headroom.rubric.rules import RULES, Rules, load

__all__ = ["RULES", "Rules", "load"]
