"""Fixed wording, one template per rule family. Numbers come only from `Finding.facts`, through
`fmt`. A skill is named only if it ships in `skills/` (caveman, grill-me, handoff) or is built in."""

from __future__ import annotations

from headroom.advisor import fmt
from headroom.advisor.findings import Finding

GRILL_POINTS = ("goal", "plan", "where")  # points `/grill-me` helps settle before a build


def _missed(f: Finding, skills: frozenset[str]) -> tuple[str, str, str]:
    x = f.facts
    label = x["label"].lower()
    head = f"You often leave out the {label} of a task"
    if x["missed"] == x["tasks"]:
        why = f"You missed {label} in all {fmt.num(x['tasks'])} of your scored tasks."
    else:
        why = f"You missed {label} in {fmt.num(x['missed'])} of {fmt.num(x['tasks'])} tasks, about {fmt.num(x['miss_pct'])}% of the time."
    if x["point"] in GRILL_POINTS:
        if "grill-me" in skills:
            step = f"Before your next build, run /grill-me so the {label} is settled first."
        else:
            step = f"Run `headroom skills` to install /grill-me, then use it before a build to settle the {label}."
    else:
        step = f"Before you send a task, add one line on the {label}. The Plan and build page has a step for it."
    return head, why, step


def _startup(f: Finding, skills: frozenset[str]) -> tuple[str, str, str]:
    x = f.facts
    why = (f"A typical chat starts by reading {fmt.approx(x['median'])} tokens before you type, "
           f"and re-reading that was {fmt.num(x['share'])}% of all your tokens.")
    if "project" in x:
        why += f" {x['project']} starts at {fmt.approx(x['project_median'])}."
    where = x.get("project", "your biggest project")
    step = f"Look at the always-loaded CLAUDE.md and skill files of {where} and trim what you rarely use."
    return "Every chat starts heavy", why, step


def _long(f: Finding, skills: frozenset[str]) -> tuple[str, str, str]:
    x = f.facts
    why = (f"Later tasks re-read earlier ones: {fmt.num(x['share'])}% of your tokens, and "
           f"{fmt.num(x['big'])} tasks carried over {fmt.approx(x['big_at'])} tokens of old work.")
    if "handoff" in skills:
        step = "When the subject changes, run /handoff, then /clear."
    else:
        step = "When the subject changes, run /clear. Run `headroom skills` to install /handoff, which keeps the thread."
    return "Old chats carry weight into new tasks", why, step


def explain(f: Finding, skills: frozenset[str]) -> dict:
    """The advice item for a finding. An unknown rule id raises KeyError: no filler advice."""
    family = "missed" if f.rule_id.startswith("missed-") else f.rule_id
    headline, why, step = {"missed": _missed, "heavy-startup": _startup, "long-chats": _long}[family](f, skills)
    return {"rule_id": f.rule_id, "headline": headline, "why": why, "next_step": step,
            "evidence": list(f.evidence), "tokens_at_stake": f.tokens_at_stake, "confidence": f.confidence}
