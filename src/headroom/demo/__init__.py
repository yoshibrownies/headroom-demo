"""Demo mode: Headroom's own app on made-up data only (PLAN.md section 3, "Deployment").

For the hosted Hugging Face Space and for anyone who wants to look around without their own logs.
A demo has no live AI, no API key, no network call and no read of the real `~/.claude` or
`~/.headroom`: everything comes from a throwaway folder the demo builds from `generate.py`, and
advice is the template advisor. See `docs/demo-mode.md`.

- `enabled()`: whether `HEADROOM_DEMO` is on in the environment.
- `ai_allowed()`: the one gate every opt-in AI feature (Plan and write's rewrite, the advisor's
  Claude CLI backend) must pass before it calls anything. Always False in a demo.
- `generate`: the made-up Claude Code logs. `build`: the throwaway data folder and its environment.
- `ratelimit`: the per-address limit on `/api/*`. `run`: `headroom demo`.
"""

from __future__ import annotations

import os

TRUE_WORDS = frozenset({"1", "true", "yes", "on"})
BANNER = "Demo: made-up data"
AI_NOTE = (
    "AI features are off in the demo: no live AI, no API key and no network call, "
    "so the rewrite and the Claude backend only work in the app you install."
)


def enabled(environ: dict[str, str] | None = None) -> bool:
    """True when `HEADROOM_DEMO` is 1, true, yes or on (any case)."""
    env = os.environ if environ is None else environ
    return env.get("HEADROOM_DEMO", "").strip().lower() in TRUE_WORDS


def ai_allowed() -> bool:
    """False in demo mode: an opt-in AI feature must check this first and stay off when it is False."""
    return not enabled()
