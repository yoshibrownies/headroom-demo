"""A finding: one habit the rules measured. Numbers only from the user's own data."""

from __future__ import annotations

from dataclasses import dataclass, field


@dataclass(frozen=True)
class Finding:
    rule_id: str
    facts: dict  # the measured numbers a template may quote, and nothing else
    evidence: list[str] = field(default_factory=list)  # short plain lines
    # A measured figure (tokens re-read), never a promise of savings. The design doc calls it
    # `est_tokens_saved`; we do not invent savings, so it is renamed.
    tokens_at_stake: int | None = None
    confidence: float = 0.0  # 0 to 1
