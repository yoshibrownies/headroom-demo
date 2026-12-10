"""The advisor pipeline: inputs -> findings -> rank -> templates -> persist. Everything after
`gather` is pure, so demo mode can feed it synthetic `Inputs`. No network, no subprocess, no AI."""

from __future__ import annotations

import json
import os
import tempfile
from datetime import UTC, datetime
from pathlib import Path

from headroom.advisor import rank, rules, templates
from headroom.advisor.inputs import Inputs

ADVICE_FILE = "advice.json"
EMPTY_NOTE = ("Not enough history yet: the advisor needs about 10 scored tasks, or chats in the days it looks at.")
NONE_NOTE = "Nothing stands out in your recent history. Check again after more work."


def _enough(inputs: Inputs) -> bool:
    """Whether there is history to judge: the profile has enough tasks, or the chats show up."""
    return bool(inputs.profile.enough_data) or not (inputs.startup.get("empty", True) and inputs.tax.get("empty", True))


def advise(inputs: Inputs) -> dict:
    now = inputs.now or datetime.now(UTC)
    enough = _enough(inputs)
    advice = [templates.explain(f, inputs.skills) for f in rank.rank(rules.detect(inputs))] if enough else []
    if not enough:
        note = EMPTY_NOTE
    elif not advice:
        note = NONE_NOTE
    else:
        note = "Every number here comes from your own history on this computer. Nothing is guessed or sent anywhere."
    return {
        "generated_at": now.strftime("%Y-%m-%dT%H:%M:%SZ"),
        "days": inputs.days,
        "enough_data": enough,
        "advice": advice,
        "note": note,
    }


def report(result: dict) -> str:
    """The short ranked list the command prints: headline, why, next step."""
    if not result["advice"]:
        return result["note"] + "\n"
    lines = [f"Advice: tokens from the last {result['days']} days, missed points from all your tasks", ""]
    for n, item in enumerate(result["advice"], start=1):
        lines += [f"{n}. {item['headline']}", f"   {item['why']}", f"   Next step: {item['next_step']}", ""]
    lines.append(result["note"])
    return "\n".join(lines) + "\n"


def persist(result: dict, data_dir: Path) -> Path:
    """Writes advice.json atomically (a temp file in the same folder, then a rename)."""
    data_dir.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=data_dir, prefix=f".{ADVICE_FILE}-", suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(result, f, indent=1)
        os.chmod(tmp, 0o600)
        os.replace(tmp, data_dir / ADVICE_FILE)
    except BaseException:
        Path(tmp).unlink(missing_ok=True)
        raise
    return data_dir / ADVICE_FILE


def load_saved(data_dir: Path) -> dict | None:
    """The saved advice, or None if the file is missing, damaged or not an advice result."""
    try:
        body = json.loads((data_dir / ADVICE_FILE).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if not isinstance(body, dict) or not isinstance(body.get("advice"), list):
        return None
    return body
