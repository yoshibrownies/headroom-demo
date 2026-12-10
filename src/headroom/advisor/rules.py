"""The three detectors. Each is `(Inputs) -> list[Finding]` and silent when data is missing or thin."""

from __future__ import annotations

from headroom.advisor import fmt
from headroom.advisor.findings import Finding
from headroom.advisor.inputs import Inputs

# Every threshold: placeholder until the design review settles it.
MISSED_RATE = 0.40  # a point counts when it was missed at least this often
MISSED_MIN = 3  # ... in at least this many tasks
MISSED_MAX = 2  # report at most this many points
CONFIDENCE_FULL_TASKS = 30  # tasks for full confidence in a missed point
STARTUP_MEDIAN = 25_000  # typical tokens read at the start of a chat
STARTUP_SHARE = 40  # percent of all tokens that was re-reading the startup
TAX_SHARE = 20  # percent of all tokens that was re-reading earlier tasks
TAX_BIG = 3  # tasks that carried a big load of earlier work
CONFIDENCE_FULL_CHATS = 10  # chats or tasks for full confidence in the two token rules


def missed_points(inputs: Inputs) -> list[Finding]:
    p = inputs.profile
    if not p.enough_data:
        return []
    hit = [s for s in p.points if s.miss_rate >= MISSED_RATE and s.missed >= MISSED_MIN]
    hit.sort(key=lambda s: (-s.miss_rate, -s.missed, s.point))
    return [
        Finding(
            f"missed-{s.point}",
            {"point": s.point, "label": s.label, "missed": s.missed, "tasks": s.tasks,
             "miss_pct": round(s.missed / s.tasks * 100) if s.tasks else 0},  # raw, like the counts
            [f"missed {s.label} in {s.missed} of {s.tasks} tasks"],
            None,
            min(1.0, s.tasks / CONFIDENCE_FULL_TASKS),
        )
        for s in hit[:MISSED_MAX]
    ]


def heavy_startup(inputs: Inputs) -> list[Finding]:
    s = inputs.startup
    if s.get("empty") or s.get("median") is None:
        return []
    median, share = s["median"], s.get("share") or 0
    if median < STARTUP_MEDIAN and share < STARTUP_SHARE:
        return []
    facts = {"median": median, "largest": s["largest"], "share": share, "chats": s["chats"]}
    top = (s.get("projects") or [{}])[0]
    if top.get("project") not in (None, "", "Other"):  # "Other": chats with no project name
        facts |= {"project": top["project"], "project_median": top["median"]}
    return [Finding(
        "heavy-startup", facts,
        [f"a typical chat starts by reading {fmt.approx(median)} tokens",
         f"re-reading it was {share}% of all tokens"],
        s["carried"], min(1.0, s["chats"] / CONFIDENCE_FULL_CHATS),
    )]


def long_chats(inputs: Inputs) -> list[Finding]:
    t = inputs.tax
    if t.get("empty") or t.get("share") is None:
        return []
    if t["share"] < TAX_SHARE and t["big"] < TAX_BIG:
        return []
    facts = {"share": t["share"], "tax": t["tax"], "big": t["big"], "big_at": t["big_at"], "tasks": t["tasks"]}
    return [Finding(
        "long-chats", facts,
        [f"{t['big']} of {t['tasks']} later tasks carried over {fmt.approx(t['big_at'])} tokens",
         f"re-reading earlier tasks was {t['share']}% of all tokens"],
        t["tax"], min(1.0, t["tasks"] / CONFIDENCE_FULL_CHATS),
    )]


def detect(inputs: Inputs) -> list[Finding]:
    return [f for rule in (missed_points, heavy_startup, long_chats) for f in rule(inputs)]
