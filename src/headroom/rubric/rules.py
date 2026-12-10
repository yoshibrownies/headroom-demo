"""Load `rules.json` and compile its patterns so Python matches exactly what the mod matches.

JavaScript regular expressions without the `u` flag only know ASCII letters, digits and
spaces for `\\w`, `\\b` and `\\d`; Python's default is Unicode. Every pattern is therefore
compiled with `re.ASCII`. The flags in the file are JavaScript's: `i` (ignore case),
`s` (dot matches new lines) and `g` (find every match, which Python does with `finditer`).
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from importlib import resources

_FLAGS = {"i": re.IGNORECASE, "s": re.DOTALL, "g": 0}


@dataclass(frozen=True)
class Bars:
    """Scoring v5's bars (rules.json "bars"): 0 to `max` per point, and the score's two shares."""

    max: int
    covered_percent: int
    bars_percent: int
    triggers: dict[str, re.Pattern]  # Sam's trigger words: a further bar for a point already met
    met_by: dict[str, re.Pattern]  # a trigger word with a real object: meets the point
    details: dict[str, tuple[re.Pattern, ...]]  # further details of a point: more bars
    specifics: dict[str, tuple[re.Pattern, ...]]  # what makes a met point specific: a bar even inside a detail
    bare_goal: re.Pattern  # a whole prompt that is a bare request: no Goal bar


@dataclass(frozen=True)
class Level:
    """What the person's level changes (rules.json "levels", Sam 9 Dec). No level: `NO_LEVEL`."""

    score_factor: float  # the number shown is min(10, score x this), one decimal
    hold_below: int  # a complex task meeting fewer points is held
    examples: bool  # a missing point's row shows one of Sam's GOOD examples
    short_tip: bool  # the tip names the missing points without the hint in parentheses


@dataclass(frozen=True)
class Rules:
    version: int
    points: tuple[str, ...]
    labels: dict[str, str]
    hints: dict[str, str]
    priority: tuple[str, ...]
    end_goal: dict[str, str]
    limits: dict[str, int]
    patterns: dict[str, re.Pattern]
    vague_goal: tuple[re.Pattern, ...]
    vague: dict[str, tuple[re.Pattern, ...]]  # vague forms per point: a match inside one does not count
    bars: Bars
    levels: dict[int, Level]  # 1 just starting to 4 expert; no level is NO_LEVEL (as before levels)
    examples: dict[str, dict[str, tuple[str, ...]]]  # Sam's GOOD / ALRIGHT / BAD sentences per point (9 Dec)
    raw: dict  # the file as read, for the mod generator and the tests


def compile_js(source: str, flags: str) -> re.Pattern:
    """Compile a JavaScript-style pattern (source + flags) with JavaScript's meaning."""
    unknown = set(flags) - set(_FLAGS)
    if unknown:
        raise ValueError(f"unsupported flag(s) {sorted(unknown)} in /{source}/{flags}")
    value = re.ASCII
    for f in flags:
        value |= _FLAGS[f]
    return re.compile(source, value)


def load(text: str | None = None) -> Rules:
    """Read the rule file (or `text`, for tests) and compile every pattern."""
    if text is None:
        text = resources.files("headroom.rubric").joinpath("rules.json").read_text(encoding="utf-8")
    raw = json.loads(text)
    points = tuple(raw["points"])
    for key in ("labels", "hints", "end_goal"):
        if set(raw[key]) != set(points):
            raise ValueError(f"rules.json {key} must name exactly the 7 points")
    if sorted(raw["priority"]) != sorted(points):
        raise ValueError("rules.json priority must list each point once")
    return Rules(
        version=raw["version"],
        points=points,
        labels=raw["labels"],
        hints=raw["hints"],
        priority=tuple(raw["priority"]),
        end_goal=raw["end_goal"],
        limits=raw["limits"],
        patterns={k: compile_js(v["source"], v["flags"]) for k, v in raw["patterns"].items()},
        vague_goal=tuple(compile_js(v["source"], v["flags"]) for v in raw["vague_goal"]),
        vague=_vague(raw["vague"], points),
        bars=_bars(raw["bars"], points),
        levels=_levels(raw["levels"]),
        examples=_examples(raw["examples"], points),
        raw=raw,
    )


def _vague(raw: dict, points: tuple[str, ...]) -> dict[str, tuple[re.Pattern, ...]]:
    """The vague forms per point (rules.json "vague"): a match inside one does not count. Goal's
    also has vague_goal, which cancels a request verb anywhere in its sentence."""
    named = {k: v for k, v in raw.items() if not k.startswith("_")}
    if not set(named) <= set(points):
        raise ValueError("rules.json vague names an unknown point")
    return {k: tuple(compile_js(v["source"], v["flags"]) for v in vs) for k, vs in named.items()}


LEVELS = (1, 2, 3, 4)


def _levels(raw: dict) -> dict[int, Level]:
    """The levels section (rules.json "levels"): levels 1 to 4, each with its four settings. A
    factor is a whole number of hundredths, so both engines weight the score in whole numbers."""
    named = {k: v for k, v in raw.items() if not k.startswith("_")}
    if set(named) != {str(n) for n in LEVELS}:
        raise ValueError("rules.json levels must give levels 1, 2, 3 and 4")
    out: dict[int, Level] = {}
    for key, v in named.items():
        if set(v) != {"score_factor", "hold_below", "examples", "short_tip"}:
            raise ValueError(f"rules.json levels.{key} must give score_factor, hold_below, examples and short_tip")
        factor = v["score_factor"]
        if not isinstance(factor, (int, float)) or factor <= 0 or abs(factor * 100 - round(factor * 100)) > 1e-9:
            raise ValueError(f"rules.json levels.{key}.score_factor must be above 0, in hundredths")
        if not isinstance(v["hold_below"], int) or not isinstance(v["examples"], bool) or not isinstance(v["short_tip"], bool):
            raise ValueError(f"rules.json levels.{key}: hold_below is a whole number, examples and short_tip true or false")
        out[int(key)] = Level(float(factor), v["hold_below"], v["examples"], v["short_tip"])
    return out


def _examples(raw: dict, points: tuple[str, ...]) -> dict[str, dict[str, tuple[str, ...]]]:
    """Sam's labelled sentences (rules.json "examples"): every point, each tier, at least one GOOD."""
    named = {k: v for k, v in raw.items() if not k.startswith("_")}
    if set(named) != set(points) or any(set(v) != {"good", "alright", "bad"} or not v["good"] for v in named.values()):
        raise ValueError("rules.json examples must give every point a good, alright and bad list")
    return {k: {tier: tuple(texts) for tier, texts in v.items()} for k, v in named.items()}


def _bars(raw: dict, points: tuple[str, ...]) -> Bars:
    """Scoring v5's section of the rule file, checked and compiled."""
    for key in ("triggers", "met_by", "details", "specifics"):
        if not set(raw[key]) <= set(points):
            raise ValueError(f"rules.json bars.{key} names an unknown point")
    if raw["covered_percent"] + raw["bars_percent"] != 100 or raw["max"] < 1:
        raise ValueError("rules.json bars: the two shares must add up to 100, and max must be 1 or more")
    return Bars(
        max=raw["max"],
        covered_percent=raw["covered_percent"],
        bars_percent=raw["bars_percent"],
        triggers={k: compile_js(v["source"], v["flags"]) for k, v in raw["triggers"].items()},
        met_by={k: compile_js(v["source"], v["flags"]) for k, v in raw["met_by"].items()},
        details={k: tuple(compile_js(v["source"], v["flags"]) for v in vs) for k, vs in raw["details"].items()},
        specifics={k: tuple(compile_js(v["source"], v["flags"]) for v in vs) for k, vs in raw["specifics"].items()},
        bare_goal=compile_js(raw["bare_goal"]["source"], raw["bare_goal"]["flags"]),
    )


RULES = load()
