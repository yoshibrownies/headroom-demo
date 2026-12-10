"""Order findings: confidence, then tokens at stake (None last), then rule id. Keep five."""

from __future__ import annotations

from headroom.advisor.findings import Finding

MAX_ADVICE = 5


def rank(findings: list[Finding]) -> list[Finding]:
    def key(f: Finding) -> tuple:
        return (-f.confidence, f.tokens_at_stake is None, -(f.tokens_at_stake or 0), f.rule_id)

    return sorted(findings, key=key)[:MAX_ADVICE]
