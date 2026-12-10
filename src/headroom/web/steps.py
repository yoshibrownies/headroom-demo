"""The seven rubric steps in the user's words (Sam's rubric, 6 Dec; ralph/platform-framework/TASK.md
section 2): one per rubric point, in rubric order. Home names the check of the point missed most;
the Plan and build page shows all seven as its builder.

These are words for people, not rules: the score always comes from the rubric engine
(`headroom.rubric`), so a change to `rules.json` never needs a change here.
"""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class Step:
    point: str  # the rubric point's key in rules.json
    title: str
    question: str
    ask: str
    check: str
    say: str


STEPS: tuple[Step, ...] = (
    Step(
        "goal",
        "Goal",
        "What do I actually want?",
        'What should be different when this is done? Am I describing a wish ("make it better") or a result?',
        'One sentence, a verb, and a specific thing. "Add a dark mode toggle", not "improve the settings".',
        '"Add…", "Fix…", "Build…", "Write…", followed by the exact thing.',
    ),
    Step(
        "where",
        "Where",
        "Where does this live?",
        "Which files, folders, pages or tools does this touch? Could someone find them without asking me?",
        "At least one real file or folder name.",
        'src/settings/page.tsx, "in src/theme/", "the settings page".',
    ),
    Step(
        "context",
        "Context",
        "What do I know that Claude doesn't?",
        "What exists now, why does this matter, who is it for, what have I tried, and where am I in the "
        "project (for example, roadmap step 6)?",
        "Would a new teammate understand why you're asking?",
        '"Right now…", "Currently…", "Since Monday\'s deploy…", "We use…".',
    ),
    Step(
        "done",
        "Finished product",
        "How will I know it worked?",
        "What will I look at or run to decide it's done?",
        "A test, a command, or a result you can see.",
        '"Done when…", "Check it by…", "…so the tests pass".',
    ),
    Step(
        "example",
        "Example",
        "Can I show instead of describe?",
        "Is there something it should look or work like? A sample input and output?",
        "One concrete reference.",
        '"Like the toggle in src/header.tsx", "for example…", "e.g.".',
    ),
    Step(
        "constraints",
        "Constraints",
        "What must not happen?",
        "What must stay as it is? Which tools or packages are allowed or off-limits? How big may it be?",
        'At least one "don\'t" or one limit.',
        '"Don\'t add new packages", "Keep the colours as they are", "Only change…".',
    ),
    Step(
        "plan",
        "Plan",
        "In what order, and when do I want to check in?",
        "Should Claude plan before building? Where do I want to stop it and review?",
        "An order, or a stop for your approval.",
        '"First show me a short plan, then wait for my OK", "First… then…", or numbered steps (1. 2.).',
    ),
)

BY_POINT = {s.point: s for s in STEPS}
