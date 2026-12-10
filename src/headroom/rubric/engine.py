"""Score a prompt on the 7 points and decide what to do with it: Python's twin of the mod.

The same rules (`rules.json`), applied the same way as `mod/hooks/rubric.ts` and
`mod/hooks/gate.ts`, so a prompt gets the same points and the same verdict in Claude Code
(the mod, at Enter) and on Headroom's dashboard (this file, over the stored history).
Pure: no clock, and no files unless a project folder is given for the Where check.

Decisions (PLAN.md 1.3, docs/rubric.md):
- `bypass`: not scored (an answer to Claude, a question, a short reply with no task).
- `pass`: a small task, scored, never held.
- `hold` / `nudge` / `silent`: a complex task meeting fewer than 3 / 3-4 / 5+ points.

Scoring v5 (Sam, 8 Dec): each point also gets 0-5 bars (`PointResult.bars`), and the score is
10 x (0.8 x covered/7 + 0.2 x bars/35) (`score10_of`). The verdict still counts points met. What
memory knows fills bars in the score shown (`shown_score`), never in the verdict.

The person's level (Sam, 9 Dec; rules.json "levels"): 1 just starting to 4 expert, or None when
not answered (exactly as before levels). It weights the number shown (`level_score`), sets how
few points are held (`hold_below`), and for experts drops the GOOD examples and shortens the tip.
"""

from __future__ import annotations

import bisect
import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field, replace
from pathlib import Path

from headroom.rubric.rules import RULES, Level, Rules


MAX_MATCHES = 5  # the most matches a point keeps as evidence


@dataclass(frozen=True)
class PointResult:
    met: bool
    evidence: str  # the words that made the point count ("" when not met): matches[0], as the mod shows
    found: bool | None = None  # Where only: does the named file exist in the project?
    matches: tuple[str, ...] = ()  # every distinct match, trimmed, in text order, at most MAX_MATCHES
    bars: int = 0  # scoring v5: 0 (not covered) to 5, from this prompt alone


@dataclass(frozen=True)
class Score:
    points: dict[str, PointResult]
    met: int  # points met: decides hold, tip and quiet
    score10: float  # scoring v5: 10 x (0.8 x covered/7 + 0.2 x bars/35), one decimal (score10_of)
    missing: list[str]  # in the order a held prompt names them
    covered: int = 0  # points with at least one bar
    bars: int = 0  # bars over all points, 0 to 35

    def evidence_line(self, point: str, rules: Rules = RULES) -> str:
        """'Where: found `src/auth/login.ts`', for the dashboard."""
        result = self.points[point]
        label = rules.labels[point]
        if not result.met:
            return f"{label}: missing"
        if result.found is True:
            return f"{label}: found `{result.evidence}`"
        if result.found is False:
            return f"{label}: `{result.evidence}` (not found in the project)"
        return f'{label}: "{result.evidence}"'


@dataclass(frozen=True)
class Decision:
    verdict: str  # bypass | pass | hold | nudge | silent
    role: str  # empty | reply | vague_rejection | quick_ask | task
    reason: str
    score: Score | None = field(default=None)  # tasks only
    level: int | None = None  # the person's level it was decided for: scored tasks only (None: not answered)


# One text form for both engines (the mod's `normalize`). Curly quotes become straight ones, every
# line break becomes \n, and every other space becomes a plain space. After it, JavaScript's \s, `.`,
# trim and split agree with Python's re.ASCII \s, `.`, strip and split. A fixed character map, not
# a rule (rules live in rules.json).
_NORMALIZE = str.maketrans(
    {
        "\u2018": "'",
        "\u2019": "'",
        "\u201c": '"',
        "\u201d": '"',
        "\u2028": "\n",
        "\u2029": "\n",
        **{c: " " for c in "\u00a0\u1680\u202f\u205f\u3000\ufeff\x1c\x1d\x1e\x1f\x85"},
        **{chr(c): " " for c in range(0x2000, 0x200B)},
    }
)


def normalize(text: str) -> str:
    """The text both engines score: straight quotes, \n line breaks, plain spaces, and every
    character outside the BMP (an emoji) as its two UTF-16 halves, as JavaScript holds it, so a
    limit like {0,60} counts the same in both engines (review of scoring v5). `_text` turns a
    match back into ordinary text."""
    text = text.replace("\r\n", "\n").replace("\r", "\n").translate(_NORMALIZE)
    return _ASTRAL.sub(_halves, text) if _ASTRAL.search(text) else text


_ASTRAL = re.compile("[\U00010000-\U0010ffff]")


def _halves(m: re.Match) -> str:
    code = ord(m.group(0)) - 0x10000
    return chr(0xD800 + (code >> 10)) + chr(0xDC00 + (code & 0x3FF))


def _text(units: str) -> str:
    """A string in UTF-16 halves back as ordinary text; a half without its pair stays as it is,
    as JavaScript would show it."""
    return units.encode("utf-16-le", "surrogatepass").decode("utf-16-le", "surrogatepass")


def _lower(units: str) -> str:
    """JavaScript's toLowerCase on UTF-16 halves: lowered as whole characters, kept in halves."""
    return _ASTRAL.sub(_halves, _text(units).lower()) if any("\ud800" <= c <= "\udfff" for c in units) else units.lower()


def _all(pattern: re.Pattern, text: str) -> list[str]:
    """Every non-overlapping match, trimmed, without empties or repeats, at most MAX_MATCHES (the mod's `all`)."""
    return _distinct(m.group(0).strip() for m in pattern.finditer(text))


def _distinct(found) -> list[str]:
    out: list[str] = []
    for item in found:
        if item and item not in out:
            out.append(item)
            if len(out) == MAX_MATCHES:
                break
    return out


def _vague_spans(name: str, text: str, rules: Rules) -> list[tuple[int, int]]:
    """Where the point's vague forms are ('Keep it simple', 'like Apple.'): merged, in text order,
    so `_hits` can search them (the mod's `vagueSpans`)."""
    merged: list[tuple[int, int]] = []
    for start, end in sorted(span for pattern in rules.vague.get(name, ()) for span in _spans(pattern, text)):
        if merged and start < merged[-1][1]:
            merged[-1] = (merged[-1][0], max(merged[-1][1], end))
        else:
            merged.append((start, end))
    return merged


def _all_clear(pattern: re.Pattern, text: str, vague: list[tuple[int, int]]) -> list[str]:
    """`_all`, leaving out a match that touches one of the `vague` spans (the mod's `allClear`)."""
    if not vague:
        return _all(pattern, text)
    return _distinct(m.group(0).strip() for m in pattern.finditer(text) if _hits(vague, m.span()) < 0)


def _yes(matches: list[str]) -> PointResult:
    return PointResult(bool(matches), matches[0] if matches else "", matches=tuple(matches))


def paths(text: str, rules: Rules = RULES) -> list[str]:
    return [m.group(0) for m in rules.patterns["path"].finditer(text)]


def words(text: str) -> int:
    return len(text.split())


def _spans(pattern: re.Pattern, text: str) -> list[tuple[int, int]]:
    """Every match's start and end (the mod's `spans`)."""
    return [m.span() for m in pattern.finditer(text)]


def _overlaps(a: tuple[int, int], b: tuple[int, int]) -> bool:
    return a[0] < b[1] and b[0] < a[1]


def _hits(spans: list[tuple[int, int]], span: tuple[int, int]) -> int:
    """The index of the span in `spans` (non-overlapping, in text order) that overlaps `span`
    and starts last before its end, or -1. A binary search, so long text stays fast."""
    i = bisect.bisect_left(spans, (span[1],)) - 1
    return i if i >= 0 and _overlaps(spans[i], span) else -1


def _requests(text: str, rules: Rules, names: tuple[str, ...]) -> list[re.Match]:
    """Request-verb matches, pattern by pattern, in text order. 'make sure' and 'make certain'
    ask for a check, not for something to be built, so a verb inside them is dropped."""
    checks = _spans(rules.patterns["not_build"], text)
    return [m for name in names for m in rules.patterns[name].finditer(text) if _hits(checks, m.span()) < 0]


def _vague_sentences(text: str, rules: Rules) -> tuple[list[tuple[int, int]], set[int]]:
    """The sentences, and which of them hold a vague phrase ('make it better')."""
    sentences = _spans(rules.patterns["sentence"], text)
    vague: set[int] = set()
    for pattern in (*rules.vague_goal, rules.patterns["vague_verbs"]):
        for span in _spans(pattern, text):
            i = max(bisect.bisect_right(sentences, (span[0], len(text) + 1)) - 1, 0)
            while i < len(sentences) and sentences[i][0] < span[1]:
                if _overlaps(sentences[i], span):
                    vague.add(i)
                i += 1
    return sentences, vague


def _goal(text: str, rules: Rules) -> PointResult:
    """Every request verb counts, unless it sits inside one of Goal's vague asks ('Don't make
    mistakes'), or its sentence also holds a vague phrase ('make it better') and nothing anchors
    the prompt (a symptom or a path)."""
    p = rules.patterns
    vague_asks = _vague_spans("goal", text, rules)
    # A verb inside a vague ask ('Don't make mistakes', 'Make it like Apple.') is no request.
    candidates = [m for m in _requests(text, rules, ("build_verbs", "other_verbs")) if _hits(vague_asks, m.span()) < 0]
    is_anchored = bool(p["symptom"].search(text)) or bool(paths(text, rules))
    if candidates and not is_anchored:
        sentences, vague = _vague_sentences(text, rules)
        if vague:
            # A request verb never holds . ! ? or a line break, so it lies in one sentence.
            candidates = [m for m in candidates if _hits(sentences, m.span()) not in vague]
    return _yes(_distinct(m.group(0).strip() for m in candidates))


def _where(text: str, rules: Rules, project: Path | None) -> PointResult:
    """All paths, then named places, then named tools; a found file is checked for the first path."""
    found_paths = paths(text, rules)
    matches = _distinct(
        [
            *(x.strip() for x in found_paths),
            *_all(rules.patterns["named_place"], text),
            *_all(rules.patterns["named_tool"], text),
        ]
    )
    if found_paths:
        return PointResult(True, matches[0], _exists(project, _text(found_paths[0])), tuple(matches))
    return _yes(matches)


def _exists(project: Path | None, named: str) -> bool | None:
    """The file-exists check for Where (PLAN.md 1.3). A missing file still counts as partly
    met, so the score never changes: only the evidence says 'not found' (docs/rubric.md)."""
    if project is None:
        return None
    try:
        path = project / named.strip("/")
        return path.exists() or _exists_any_case(project, named)
    except (OSError, ValueError):
        return False


def _exists_any_case(project: Path, named: str) -> bool:
    """'plan.md' finds PLAN.md on every computer, as it already does on macOS and Windows."""
    here = project
    for part in [p for p in named.strip("/").split("/") if p not in ("", ".")]:
        if part == "..":
            return False
        match = next((c for c in here.iterdir() if c.name.lower() == part.lower()), None) if here.is_dir() else None
        if match is None:
            return False
        here = match
    return True


def score(text: str, project: Path | None = None, rules: Rules = RULES) -> Score:
    """Score a prompt on the 7 points. `project`: the folder to check named files in."""
    p = rules.patterns
    text = normalize(text)

    def point(name: str) -> PointResult:
        return _yes(_all_clear(p[name], text, _vague_spans(name, text, rules)))

    found = {
        "goal": _goal(text, rules),
        "where": _where(text, rules, project),
        "context": point("context"),
        "done": point("done"),
        "example": point("example"),
        "constraints": point("constraints"),
        "plan": point("plan"),
    }
    is_bare = bool(rules.bars.bare_goal.search(text.strip()))
    points = {
        name: _as_text(_graded(name, _met_by(name, found[name], text, rules), text, rules, is_bare))
        for name in rules.points
    }
    met = sum(1 for name in rules.points if points[name].met)
    bars = {name: points[name].bars for name in rules.points}
    return Score(
        points=points,
        met=met,
        score10=score10_of(bars, rules),
        # What the user is asked for: every point with no bar, so a bare request ("build a website",
        # Goal met for the verdict but no bar) asks for its goal too (review of scoring v5).
        missing=[name for name in rules.priority if bars[name] == 0],
        covered=sum(1 for b in bars.values() if b > 0),
        bars=sum(bars.values()),
    )


def _as_text(result: PointResult) -> PointResult:
    """The point's words as ordinary text (normalize keeps emoji in UTF-16 halves while matching)."""
    if not any("\ud800" <= c <= "\udfff" for m in result.matches for c in m):
        return result
    matches = tuple(_text(m) for m in result.matches)
    return replace(result, evidence=matches[0] if matches else "", matches=matches)


def _met_by(name: str, result: PointResult, text: str, rules: Rules) -> PointResult:
    """Scoring v5: one of Sam's trigger words with a real object meets the point too ('deploy it
    to Vercel', 'I have 3 projects'). Its matches come after the rule's own, so the evidence of a
    point v4 already met does not change."""
    pattern = rules.bars.met_by.get(name)
    extra = _all(pattern, text) if pattern is not None else []
    if not extra:
        return result
    matches = _distinct([*result.matches, *extra])
    return replace(result, met=True, evidence=matches[0], matches=tuple(matches))


def _graded(name: str, result: PointResult, text: str, rules: Rules, is_bare: bool) -> PointResult:
    """The point's bars (the mod's `graded`): 0 when not met, or for Goal when the whole prompt is
    a bare request; else 1 for the first detail and 1 for each further one, at most `max`. The
    details: the point's matches, then Sam's trigger words for it, then its detail patterns, in
    that order; one inside an earlier one (either way, ignoring case) is the same detail. Then a
    bar for each of its specifics (Sam's labelled examples, 9 Dec), at most `max` in all."""
    if not result.met or (name == "goal" and is_bare):
        return result
    b = rules.bars
    found = [*result.matches]
    if name in b.triggers:
        found += _all(b.triggers[name], text)
    for pattern in b.details.get(name, ()):
        found += _all(pattern, text)
    kept: list[str] = []
    for item in found:
        low = _lower(item)
        if low and not any(low in k or k in low for k in kept):
            kept.append(low)
            if len(kept) == b.max:
                break
    # What makes the point specific ('exclusively', 'existing', 'by date and category') counts even
    # inside a detail already counted, but not when it holds one, and once each.
    specific: list[str] = []
    for pattern in b.specifics.get(name, ()):
        for item in _all(pattern, text):
            low = _lower(item)
            if low and not any(k in low for k in kept) and not any(low in s or s in low for s in specific):
                specific.append(low)
    return replace(result, bars=min(len(kept) + len(specific), b.max))


def example_for(point: str, n: int = 0, rules: Rules = RULES) -> str:
    """One of Sam's GOOD examples for the point (the mod's `exampleFor`): the n-th, wrapping around,
    so a caller can vary it by a hash and stay the same for the same prompt. KeyError for a name
    that is not a point."""
    good = rules.examples[point]["good"]
    return good[n % len(good)]


def score10_of(bars: Mapping[str, int], rules: Rules = RULES) -> float:
    """The score out of 10 for bars per point (the mod's `score10Of`): 10 x (0.8 x covered/7 +
    0.2 x bars/35) with rules.json's shares, to one decimal, rounding half up. Whole numbers
    only, so Python and JavaScript round alike. Bars past `max` (or below 0) count as `max` (0);
    names that are not points are ignored."""
    b = rules.bars
    each = [min(max(int(bars.get(p, 0)), 0), b.max) for p in rules.points]
    covered = sum(1 for x in each if x > 0)
    num = b.covered_percent * b.max * covered + b.bars_percent * sum(each)  # tenths x den
    den = len(rules.points) * b.max
    return ((2 * num + den) // (2 * den)) / 10


def known_bars(result: Score, known: Mapping[str, int], rules: Rules = RULES) -> dict[str, int]:
    """What memory and project info add to each point (the mod's `knownBarsFor`): the bars memory
    knows, past the prompt's own, so prompt and memory together never pass `max`. Memory below
    what the prompt already gives adds nothing."""
    top = rules.bars.max
    return {p: max(0, min(max(int(known.get(p, 0)), 0), top) - result.points[p].bars) for p in rules.points}


def level_rule(level: int | None, rules: Rules = RULES) -> Level:
    """What the person's level changes (the mod's `levelRule`). None, or a level the rule file does
    not know: as before levels (factor 1, limits' hold_below, examples shown, full tips)."""
    found = rules.levels.get(level) if level is not None else None
    return found or Level(1.0, rules.limits["hold_below"], True, False)


def level_factor(level: int | None, rules: Rules = RULES) -> float:
    """The weight on the number shown for the level (the mod's `levelFactor`): 1.0 for None."""
    return level_rule(level, rules).score_factor


def level_score(value: float, level: int | None, rules: Rules = RULES) -> float:
    """The number shown for a score at the person's level (the mod's `levelScore`): min(10,
    value x factor), one decimal, rounding half up. In whole numbers (tenths x hundredths), so
    Python and JavaScript round alike; 0 stays 0, and None changes nothing."""
    tenths = int(value * 10 + 0.5)
    percent = int(level_factor(level, rules) * 100 + 0.5)
    return min(100, (tenths * percent + 50) // 100) / 10


def shown_score(result: Score, known: Mapping[str, int], rules: Rules = RULES, level: int | None = None) -> float:
    """The score shown with what memory knows (Sam, 8 Dec: memory counts in the number), weighted
    for the person's level (Sam, 9 Dec). Hold, tip and quiet never use it: they stay the prompt's
    own (`decide`)."""
    extra = known_bars(result, known, rules)
    return level_score(score10_of({p: result.points[p].bars + extra[p] for p in rules.points}, rules), level, rules)


def _is_build(text: str, rules: Rules) -> bool:
    return bool(_requests(text, rules, ("build_verbs",))) or bool(rules.patterns["vague_verbs"].search(text))


def is_complex(text: str, rules: Rules = RULES) -> bool:
    """A complex task: long, or a build request, or about two or more files."""
    text = normalize(text)
    return (
        words(text) >= rules.limits["complex_words"]
        or _is_build(text, rules)
        or len(paths(text, rules)) >= 2
    )


def asks_question(claude_last: str | None, rules: Rules = RULES) -> bool:
    """True when Claude's last message asks the user something."""
    return claude_last is not None and bool(
        rules.patterns["ends_with_question"].search(claude_last.strip())
    )


_REJECTED = "rejects the work without saying what to change"


def decide(
    text: str,
    claude_last: str | None = None,
    project: Path | None = None,
    rules: Rules = RULES,
    level: int | None = None,
) -> Decision:
    """What the mod does with this prompt at Enter. `claude_last`: Claude's previous message
    (only whether it ends with a question matters, plus whether there was one). `level`: the
    person's level (None: not answered), which sets how few points are held."""
    p, limits = rules.patterns, rules.limits
    prompt = normalize(text).strip()
    has_claude = claude_last is not None and claude_last.strip() != ""

    if prompt == "":
        return Decision("bypass", "empty", "empty")

    if asks_question(claude_last, rules):
        # "no" answers the question; "no, not like that" rejects the work behind it.
        after_no = p["leading_no"].sub("", prompt, count=1)
        is_rejection = (
            after_no != ""
            and bool(p["rejection"].search(after_no))
            and not p["plain_no"].search(after_no)
            and words(prompt) < limits["short_rejection_words"]
        )
        if is_rejection:
            return Decision("hold", "vague_rejection", _REJECTED)
        return Decision("bypass", "reply", "answers Claude")

    if has_claude and p["rejection"].search(prompt):
        if words(prompt) < limits["short_rejection_words"]:
            return Decision("hold", "vague_rejection", _REJECTED)
        return Decision("bypass", "reply", "rejection that says what to change")

    is_ask = bool(p["question_start"].search(prompt)) and not (
        p["polite_request"].search(prompt) and _is_build(prompt, rules)
    )
    if is_ask:
        return Decision("bypass", "quick_ask", "a question, not a task")

    result = score(prompt, project, rules)

    if not is_complex(prompt, rules):
        # A short message after Claude's turn with nothing to build is a reply.
        if result.points["goal"].met:
            return Decision("pass", "task", "small task", result, level)
        return Decision("bypass", "reply", "no task in it")

    reason = f"complex task, {result.met} of 7 points"
    if result.met < level_rule(level, rules).hold_below:
        return Decision("hold", "task", reason, result, level)
    if result.met < limits["quiet_from"]:
        return Decision("nudge", "task", reason, result, level)
    return Decision("silent", "task", reason, result, level)


def ordered_missing(result: Score, usual: Sequence[str] | None = None) -> list[str]:
    """The missing points in the order to name them (the mod's `orderMissing`). `usual`: the
    points this user usually misses, most missed first (the snapshot's `weakest`). Missing points
    in `usual` come first, in its order, then the rest in rubric priority; names that are not
    missing, unknown or repeated are ignored. No `usual` (or an empty one): `result.missing`.
    Display only: the score, `result.missing` and the verdict never change."""
    if not usual:
        return list(result.missing)
    first = list(dict.fromkeys(p for p in usual if p in result.missing))
    return first + [p for p in result.missing if p not in first]


def top_missing(result: Score, usual: Sequence[str] | None = None) -> list[str]:
    """The one or two missing points to name, most useful first (the user's usual ones first)."""
    return ordered_missing(result, usual)[:2]


def add_line(result: Score, rules: Rules = RULES, usual: Sequence[str] | None = None, level: int | None = None) -> str:
    """'where (which file, folder or page) and finished product (...)', as the mod's band says.
    An expert's (short_tip): 'where and finished product'."""
    if level_rule(level, rules).short_tip:
        return " and ".join(rules.labels[p].lower() for p in top_missing(result, usual))
    return " and ".join(
        f"{rules.labels[p].lower()} ({rules.hints[p].removesuffix('?')})" for p in top_missing(result, usual)
    )


def end_goal_question(result: Score, rules: Rules = RULES, usual: Sequence[str] | None = None) -> str:
    """The question on the held panel: about the user's most-missed point when this prompt
    misses it too; otherwise about the finished product (or the first missing point)."""
    habit = next((p for p in usual or [] if p in result.missing), None)
    if habit is not None:
        return rules.end_goal[habit]
    point = "done" if "done" in result.missing else (result.missing[0] if result.missing else "done")
    return rules.end_goal[point]


def tip_line(result: Score, rules: Rules = RULES, usual: Sequence[str] | None = None, level: int | None = None) -> str:
    """The one-line tip for a prompt meeting too few points to be quiet but enough not to be
    held, with the number shown for the person's level (no memory here: the dashboard has none)."""
    shown = shown_score(result, {}, rules, level)
    return f"{_js_number(shown)}/10. Tip: add {add_line(result, rules, usual, level)}."


def _js_number(value: float) -> str:
    """How JavaScript prints a number: 4.3 as '4.3', 10.0 as '10'."""
    return str(int(value)) if value == int(value) else str(value)
