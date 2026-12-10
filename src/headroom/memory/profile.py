"""The user profile behind `headroom profile`: the points this user usually misses, and how they
answer the Prompt Coach. Scores, counts and point names only, never prompt text.

Learning over time (design doc, "Learning over time"): recent behaviour counts more than old.
Each task's weight halves every `half_life_days` (14 by default): a task sent today counts 1,
one sent 14 days ago counts 0.5, one sent 28 days ago 0.25. The points this user misses most
(by weighted miss rate) are the ones the mod flags first, once there are at least `MIN_TASKS`
tasks to go on.

Computed from what is already stored, so nothing new is kept:
- the `prompt_scores` table that `headroom ingest` fills (typed prompts with role 'task', small
  and complex, the same tasks as "points missed most" in `headroom scores`);
- the mod's hold log (`<data folder>/mod-log/`), read and counted by `analytics/holds.py`, and
  its nudge entries, counted by `analytics/nudges.py` ("nudge accept rates", PLAN.md 1.3).
"""

from __future__ import annotations

import math
import sqlite3
from dataclasses import asdict, dataclass, field
from datetime import UTC, datetime
from pathlib import Path

from headroom.analytics import holds
from headroom.analytics import nudges as nudge_log
from headroom.rubric.rules import RULES, Rules

MIN_TASKS = 10  # fewer tasks than this: too little to go on, the mod does not personalise
HALF_LIFE_DAYS = 14.0
COMPLEX_VERDICTS = ("hold", "nudge", "silent")  # as in analytics/scores.py: small tasks 'pass'


@dataclass
class PointStat:
    point: str
    label: str
    miss_rate: float  # weighted share of tasks that missed this point, 0..1
    missed: int  # tasks that missed it (not weighted)
    tasks: int  # tasks it was checked on (not weighted)


@dataclass
class Profile:
    now: str  # when the profile was built (UTC, ISO-8601)
    half_life_days: float
    rules_version: int | None  # the rules the stored scores were made with (newest if mixed)
    tasks: int
    weighted_tasks: float
    complex_tasks: int
    average: float | None  # weighted average score /10 of tasks
    complex_average: float | None  # the same, of complex tasks only
    enough_data: bool  # at least MIN_TASKS tasks: the mod may personalise
    points: list[PointStat]  # all 7, in rubric order
    weakest: list[str]  # points with miss rate > 0, most missed first
    coach: dict  # how the person answered the Prompt Coach's holds (all time, not weighted)
    # Nudge accept rates (PLAN.md 1.3): per nudge id, how often it was shown and how often the
    # person then did the suggested thing (all time, not weighted). Held-back nudges are left out:
    # nobody saw them. For example {"grill-me-before-build": {"shown": 12, "accepted": 5, "rate": 0.417}}.
    nudges: dict = field(default_factory=dict)

    def to_dict(self) -> dict:
        return asdict(self)


def weight(age_days: float, half_life_days: float = HALF_LIFE_DAYS) -> float:
    """How much a task this many days old counts: 1 today, 0.5 at one half-life."""
    return 0.5 ** (max(age_days, 0.0) / half_life_days)


def build_profile(
    conn: sqlite3.Connection,
    now: datetime,
    *,
    half_life_days: float = HALF_LIFE_DAYS,
    mod_log_dir: Path | None = None,
    rules: Rules = RULES,
    sessions: list[str] | None = None,
) -> Profile:
    """The profile as of `now`. `mod_log_dir`: the mod's hold log folder (None: no coach numbers).
    `sessions`: count only these chats (one project's, for the snapshot); None: every chat."""
    if not (half_life_days > 0 and math.isfinite(half_life_days)):
        raise ValueError("half_life_days must be a number more than 0")
    if now.tzinfo is None:
        now = now.replace(tzinfo=UTC)
    points_sql = ", ".join(f'"{p}"' for p in rules.points)
    # Only the columns needed: never `text`, `own_text` or `evidence` (the words that met a point).
    only = ""
    if sessions is not None:
        only = f" AND p.session_id IN ({', '.join('?' * len(sessions))})" if sessions else " AND 0"
    rows = conn.execute(
        f"""SELECT p.ts, s.verdict, s.score10, {points_sql}
            FROM prompt_scores s JOIN prompts p ON p.uuid = s.uuid
            WHERE s.role = 'task'{only}""",
        sessions or [],
    ).fetchall()
    tasks = [(_weight_at(r[0], now, half_life_days), r) for r in rows]
    total = _counted(sum(w for w, _ in tasks))

    stats = []
    for i, p in enumerate(rules.points, start=3):
        missed = [w for w, r in tasks if not r[i]]
        stats.append(
            PointStat(
                point=p,
                label=rules.labels[p],
                miss_rate=round(sum(missed) / total, 3) if total else 0.0,
                missed=len(missed),
                tasks=len(tasks),
            )
        )
    ranked = sorted((s for s in stats if s.miss_rate > 0), key=lambda s: (-s.miss_rate, rules.priority.index(s.point)))
    complex_ = [(w, r) for w, r in tasks if r[1] in COMPLEX_VERDICTS]
    version = conn.execute("SELECT MAX(rules_version) FROM prompt_scores").fetchone()[0]

    return Profile(
        now=now.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ"),
        half_life_days=half_life_days,
        rules_version=version,
        tasks=len(tasks),
        weighted_tasks=round(total, 2),
        complex_tasks=len(complex_),
        average=_weighted_average(tasks),
        complex_average=_weighted_average(complex_),
        enough_data=len(tasks) >= MIN_TASKS,
        points=stats,
        weakest=[s.point for s in ranked],
        coach=coach(mod_log_dir),
        nudges=nudge_rates(mod_log_dir),
    )


def _weight_at(ts: str | None, now: datetime, half_life_days: float) -> float:
    """The weight of a task sent at `ts`. A task with no readable time is counted but carries no
    weight; one dated after `now` (a clock running ahead) counts as sent now."""
    if not ts:
        return 0.0
    try:
        when = datetime.fromisoformat(ts)  # Python 3.11+ reads a trailing Z
    except ValueError:
        return 0.0
    if when.tzinfo is None:
        when = when.replace(tzinfo=UTC)
    return weight((now - when).total_seconds() / 86400, half_life_days)


def _counted(total: float) -> float:
    """A total weight as the rates use it: one that rounds to 0 in `weighted_tasks` (every task
    undated, or months old) is 0, so no rate or average rests on weight the profile shows as none."""
    return total if round(total, 2) else 0.0


def _weighted_average(tasks: list) -> float | None:
    scored = [(w, r[2]) for w, r in tasks if r[2] is not None]
    total = _counted(sum(w for w, _ in scored))
    return round(sum(w * s for w, s in scored) / total, 1) if total else None


def coach(mod_log_dir: Path | None) -> dict:
    """The Prompt Coach's "nudge accept rates" for now: what happened after its holds."""
    s = holds.summarize(holds.read(mod_log_dir)) if mod_log_dir else holds.summarize([])
    return {
        "holds": s["holds"],
        "improved": s["improved"],
        "sent_unchanged": s["sent_unchanged"],
        "skipped": s["skipped_with_marker"],
        "tips": s["tips"],
        "hold_helped_rate": round(s["improved"] / s["holds"], 3) if s["holds"] else None,
    }


def nudge_rates(mod_log_dir: Path | None) -> dict:
    """Per nudge id: shown, accepted after being shown, and the rate. Ids only, never words."""
    if mod_log_dir is None:
        return {}
    rates = {}
    for n in nudge_log.build(nudge_log.read(mod_log_dir))["nudges"]:
        if n["shown"]:
            # An accept whose nudge line was trimmed from a long log would count without its show.
            accepted = min(n["accepted_shown"], n["shown"])
            rates[n["id"]] = {"shown": n["shown"], "accepted": accepted, "rate": round(accepted / n["shown"], 3)}
    return rates


def load(half_life_days: float = HALF_LIFE_DAYS, source: Path | None = None, data: Path | None = None) -> Profile:
    """Bring the store (and its scores) up to date with Claude Code's logs, then build the profile."""
    from headroom import ingest, store

    data = data or ingest.data_dir()
    ingest.ingest(source, data)
    conn = store.connect(data / store.DB_NAME)
    try:
        return build_profile(
            conn, datetime.now(UTC), half_life_days=half_life_days, mod_log_dir=data / holds.LOG_DIR
        )
    finally:
        conn.close()


def _pct(rate: float) -> str:
    """A rate as a whole percent; a small rate that is not 0 reads "<1%", never "0%"."""
    return "<1%" if 0 < rate < 0.005 else f"{round(100 * rate)}%"


def _days(n: float) -> str:
    return f"{n:g} day" + ("" if n == 1 else "s")


def report(p: Profile) -> str:
    """The profile as the lines `headroom profile` prints."""
    out = [f"Your prompt profile (rules version {p.rules_version})" if p.rules_version else "Your prompt profile"]
    out.append("")
    if not p.tasks:
        out.append("No tasks scored yet: the profile fills in as you use Claude Code.")
    else:
        labels = {s.point: s.label for s in p.points}
        rates = {s.point: s.miss_rate for s in p.points}
        out.append(
            f"Based on {p.tasks} task" + ("" if p.tasks == 1 else "s")
            + f", recent ones count more (a task {_days(p.half_life_days)} old counts half)."
        )
        missed = [s for s in p.points if s.missed]
        if p.weakest:
            out.append("Usually missing: " + ", ".join(f"{labels[w]} ({_pct(rates[w])})" for w in p.weakest))
        elif missed:
            # Misses that carry no weight (too old, or undated): say so, never "met all 7 points".
            missed.sort(key=lambda s: -s.missed)
            out.append(
                "Usually missing: nothing recently. Missed only in old or undated tasks: "
                + ", ".join(f"{s.label} ({s.missed} task" + ("" if s.missed == 1 else "s") + ")" for s in missed)
            )
        else:
            out.append("Usually missing: nothing, every task met all 7 points.")
        if not p.weighted_tasks:  # every task undated, or so old its weight rounds to 0
            out.append("None of these tasks is recent (or dated) enough to count towards the rates.")
        if p.average is not None:
            line = f"Average score of tasks: {p.average}/10"
            if p.complex_average is not None:
                line += f", of complex tasks: {p.complex_average}/10"
            out.append(line)
        if not p.enough_data:
            out.append(f"Not enough tasks yet for the coach to use this ({p.tasks} of {MIN_TASKS}).")
    c = p.coach
    out.append("")
    if c["holds"]:
        out.append(f"Holds: {c['holds']}, improved after a hold: {c['improved']} ({_pct(c['hold_helped_rate'])})")
        out.append(f"  sent unchanged {c['sent_unchanged']}, skipped with !! {c['skipped']}, one-line tips {c['tips']}")
    else:
        out.append(f"Holds: none logged yet (skipped with !! {c['skipped']}, one-line tips {c['tips']}).")
    if p.nudges:
        out.append(
            "Nudges taken: "
            + ", ".join(f"{nid} {n['accepted']} of {n['shown']} ({_pct(n['rate'])})" for nid, n in p.nudges.items())
        )
    return "\n".join(out) + "\n"
