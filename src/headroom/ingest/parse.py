"""Turn one Claude Code log record into the items Headroom keeps.

Most records in a Claude Code log are not the user: they are tool results, reminders the app
injects, agent messages and summaries. Only a small share are prompts the user actually sent.
This file decides which, and pulls out the token counts of each reply.

Ported from Pompy's `parse.py` (3 Dec). Changes for Headroom (Sam, 3 Dec): a reply keeps only
its token counts (no reply text, no tool-call list), plus the 1-hour cache-write count the Token
roadmap uses. Pure functions, no file access; the answer key is
`tests/fixtures/claude_logs/expected.json`.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

# Blocks Claude Code injects into "user" messages that the user didn't write.
INJECTED_TAGS = (
    "system-reminder",
    "ide_opened_file",
    "ide_selection",
    "local-command-caveat",
    "local-command-stdout",
    "local-command-stderr",
    "bash-stdout",
    "bash-stderr",
    "task-notification",
    "wake",
    "relay",
    "create-pr-command",
    "project_claude_message",
    "browser_instruction",
)
_INJECTED_RE = re.compile(
    r"<(" + "|".join(INJECTED_TAGS) + r")\b[^>]*>.*?</\1>", re.DOTALL | re.IGNORECASE
)
_PASTE_RE = re.compile(r"</?pasted_content\b[^>]*>", re.IGNORECASE)
_PASTE_BLOCK_RE = re.compile(
    r"<pasted_content\b[^>]*>.*?</pasted_content\b[^>]*>", re.DOTALL | re.IGNORECASE
)
_IMAGE_MARKER_RE = re.compile(r"\[Image[: #][^\]]*\]")
_COMMAND_NAME_RE = re.compile(r"<command-name>(.*?)</command-name>", re.DOTALL)
_COMMAND_ARGS_RE = re.compile(r"<command-args>(.*?)</command-args>", re.DOTALL)
_BASH_INPUT_RE = re.compile(r"<bash-input>(.*?)</bash-input>", re.DOTALL)

# Bracketed status lines Claude Code writes on the user's behalf.
_INTERRUPT_PREFIX = "[Request interrupted by user"
_SYSTEM_BRACKET_PREFIXES = ("[Usage limit", "[Earlier usage-limit")
# The note Claude Code gives Claude when the usage limit is reached mid-turn (seen in real logs,
# Claude Code 2.1.319 and 2.1.331, always marked isMeta). It names no limit and no reset time.
_LIMIT_NOTE_PREFIX = "[Usage limit reached"

# A usage-limit message from a Claude Code too old to say which limit it was (seen: 2.1.119).
# Newer ones carry `quotaLimits`, and these words are not looked at.
_OLD_LIMIT_PREFIXES = ("You've hit your ", "You're out of ")
# What those old messages called their limit, as Claude Code's names (rateLimitType).
_OLD_LIMIT_WORDS = (("5-hour limit", "five_hour"), ("session limit", "five_hour"), ("weekly limit", "seven_day"))
# A reset time is kept only when it reads as seconds since 1970 (2001 to 5138).
_RESETS_AT_RANGE = (1_000_000_000, 100_000_000_000)
_LIMIT_NAME_RE = re.compile(r"[a-z0-9_]{1,40}")

# Notes the app writes into the prompt box without marking them textNotTyped.
_APP_TEXT_PREFIXES = ("A pull request was just created for this branch from the Claude Code UI",)

# An artifact comment sent to Claude arrives wrapped in the app's instructions. The user's words
# are only the lines quoted with ">" between its BEGIN and END markers.
_ARTIFACT_COMMENT_PREFIX = "[Artifact comment sent to Claude]"
_ARTIFACT_COMMENT_RE = re.compile(
    r"^=== BEGIN ARTIFACT COMMENT (\S+) ===\n(.*?)\n=== END ARTIFACT COMMENT \1 ===$",
    re.DOTALL | re.MULTILINE,
)

_REJECTION_MARKERS = ("doesn't want to proceed", "tool use was rejected")

# Who produced a turn. Anything other than a human is skipped.
_NON_HUMAN_TURN_ORIGINS = {
    "peer",
    "task_notification",
    "system",
    "auto_continuation",
    "scheduled",
    "host_synthetic",
}


@dataclass
class Prompt:
    """Something the user sent: typed text, a /command, a shell command or an accepted suggestion."""

    uuid: str
    session_id: str
    ts: str | None
    kind: str  # typed | command | bash | suggestion
    source: str | None  # Claude Code's promptSource: typed, sdk, queued, ...
    text: str  # everything sent, pasted text included
    own_text: str = ""  # only the words the user wrote (pasted blocks removed)
    has_paste: bool = False
    has_image: bool = False
    parent_uuid: str | None = None

    @property
    def char_len(self) -> int:
        return len(self.text)

    @property
    def word_len(self) -> int:
        """How much the user wrote (pasted text doesn't count)."""
        return len(self.own_text.split())


@dataclass
class Turn:
    """One reply from Claude: its token counts only. One reply can span several records."""

    message_id: str
    session_id: str
    ts: str | None
    model: str | None
    effort: str | None
    input_tokens: int = 0  # new: read without caching
    output_tokens: int = 0  # new: written by Claude
    cache_read_tokens: int = 0  # cached: re-read from the prompt cache
    cache_creation_tokens: int = 0  # new: read for the first time, then cached
    cache_write_1h_tokens: int = 0  # part of cache_creation kept for an hour, not 5 minutes
    # Of the reply's text, only this is kept: None (no text in this record), True if its last
    # text ended with a question, else False. The rubric needs it to spot answers to Claude.
    ends_question: bool | None = None


@dataclass
class Event:
    """A friction signal or chat milestone."""

    uuid: str
    session_id: str
    ts: str | None
    kind: str  # interrupt | tool_rejected | compaction


@dataclass
class SessionInfo:
    session_id: str
    ts: str | None = None
    cwd: str | None = None
    entrypoint: str | None = None
    version: str | None = None
    title: str | None = None


@dataclass
class LimitHit:
    """Claude Code told the user a usage limit was reached. One limit can write several of these
    (a retry, a second chat, a note to Claude): `headroom.analytics.limits` groups them."""

    uuid: str
    session_id: str
    ts: str | None
    # Claude Code's own name for the limit (`rateLimitType`: five_hour, seven_day, ...); "other"
    # for a limit message that does not name it; "unknown" for the note to Claude, which is not a
    # message to the user and only says that some limit was reached.
    limit: str = "unknown"
    resets_at: int | None = None  # when the limit resets, in seconds since 1970 (UTC), if given


Item = Prompt | Turn | Event | LimitHit | SessionInfo


def parse_record(r: dict, fallback_session_id: str) -> list[Item]:
    """Classify one log record into zero or more items."""
    if not isinstance(r, dict):
        return []
    session_id = r.get("sessionId") or fallback_session_id
    items: list[Item] = []

    info = SessionInfo(
        session_id=session_id,
        ts=r.get("timestamp"),
        cwd=r.get("cwd"),
        entrypoint=r.get("entrypoint"),
        version=r.get("version"),
        title=r.get("aiTitle") if r.get("type") == "ai-title" else None,
    )
    if any((info.ts, info.cwd, info.entrypoint, info.version, info.title)):
        items.append(info)

    rtype = r.get("type")
    if rtype == "user":
        items.extend(_parse_user(r, session_id))
    elif rtype == "assistant":
        turn = _parse_assistant(r, session_id)
        if turn:
            items.append(turn)
        hit = _parse_limit_hit(r, session_id)
        if hit:
            items.append(hit)
    return items


def _parse_limit_hit(r: dict, session_id: str) -> LimitHit | None:
    """Claude Code's own message, in the user's chat, that a usage limit was reached.

    It is a made-up "assistant" record whose `error` is `rate_limit`. That field alone is not
    enough: Claude Code also sets it on errors that are not the user's limit (a busy server, a
    model that is switched off). So the record must also say the plan's limit refused the
    request: `quotaLimits.status` is "rejected", or `apiError` is "usage_limit_reached". A
    record from a version too old to carry either counts by its opening words.

    A sub-agent running at the same moment gets its own copy (`isSidechain`), which is left out,
    so one hit is not counted once per helper. A record with no id cannot be told from another
    and is left out too.
    """
    uuid = r.get("uuid")
    if r.get("error") != "rate_limit" or r.get("isSidechain") or not isinstance(uuid, str) or not uuid:
        return None
    quota = r.get("quotaLimits") if isinstance(r.get("quotaLimits"), dict) else None
    api_error = r.get("apiError")
    if quota is not None or api_error is not None:
        refused = (quota or {}).get("status") == "rejected" or api_error == "usage_limit_reached"
    else:
        message = r.get("message")
        content = message.get("content") if isinstance(message, dict) else None
        blocks = content if isinstance(content, list) else [{"text": content}]
        text = next(
            (b["text"] for b in blocks if isinstance(b, dict) and isinstance(b.get("text"), str)), ""
        )
        refused = not r.get("apiErrorIsTransient") and text.startswith(_OLD_LIMIT_PREFIXES)
        if refused:
            return LimitHit(
                uuid,
                session_id,
                r.get("timestamp"),
                next((name for words, name in _OLD_LIMIT_WORDS if words in text), "other"),
            )
    if not refused:
        return None
    name = (quota or {}).get("rateLimitType")
    resets_at = (quota or {}).get("resetsAt")
    return LimitHit(
        uuid,
        session_id,
        r.get("timestamp"),
        name if isinstance(name, str) and _LIMIT_NAME_RE.fullmatch(name) else "other",
        resets_at
        if isinstance(resets_at, int)
        and not isinstance(resets_at, bool)
        and _RESETS_AT_RANGE[0] <= resets_at < _RESETS_AT_RANGE[1]
        else None,
    )


def _parse_user(r: dict, session_id: str) -> list[Item]:
    uuid, ts = r.get("uuid", ""), r.get("timestamp")
    if r.get("isSidechain"):
        return []
    if r.get("isMeta"):
        # Never a prompt. One of these notes is kept: the usage limit was reached mid-turn.
        message = r.get("message")
        content = message.get("content") if isinstance(message, dict) else None
        blocks = content if isinstance(content, list) else [{"text": content}]
        first = next(
            (b["text"] for b in blocks if isinstance(b, dict) and isinstance(b.get("text"), str)), ""
        )
        if first.lstrip().startswith(_LIMIT_NOTE_PREFIX) and isinstance(uuid, str) and uuid:
            return [LimitHit(uuid, session_id, ts)]
        return []
    if r.get("isCompactSummary"):
        return [Event(uuid, session_id, ts, "compaction")]

    content = (r.get("message") or {}).get("content")
    blocks = content if isinstance(content, list) else [{"type": "text", "text": content or ""}]

    tool_results = [b for b in blocks if isinstance(b, dict) and b.get("type") == "tool_result"]
    if tool_results:
        return [
            Event(uuid, session_id, ts, "tool_rejected")
            for b in tool_results
            if b.get("is_error") and _is_rejection(b.get("content"))
        ][:1]

    if r.get("promptSource") == "system":
        return []
    if (r.get("origin") or {}).get("kind", "human") != "human":
        return []
    if r.get("turnOrigin") in _NON_HUMAN_TURN_ORIGINS:
        return []
    if r.get("textNotTyped"):  # text the app inserted (wake notices, relays, PR commands)
        return []

    has_image = any(isinstance(b, dict) and b.get("type") == "image" for b in blocks)
    raw = "\n".join(
        b.get("text", "")
        for b in blocks
        if isinstance(b, dict) and b.get("type") == "text" and isinstance(b.get("text"), str)
    ).strip()

    if raw.startswith(_INTERRUPT_PREFIX):
        return [Event(uuid, session_id, ts, "interrupt")]
    if raw.startswith(_SYSTEM_BRACKET_PREFIXES) or raw.startswith(_APP_TEXT_PREFIXES):
        return []
    source = r.get("promptSource")
    if raw.startswith(_ARTIFACT_COMMENT_PREFIX):
        m = _ARTIFACT_COMMENT_RE.search(raw)
        if not m:
            return []
        raw = "\n".join(
            line[2:] if line.startswith("> ") else line.lstrip(">")
            for line in m.group(2).splitlines()
        ).strip()
        source = "artifact_comment"

    kind, text, own_text, has_paste, marker_image = _clean_text(raw)
    if not text:
        return []
    if kind == "typed" and r.get("promptSource") == "suggestion_accepted":
        kind = "suggestion"

    return [
        Prompt(
            uuid=uuid,
            session_id=session_id,
            ts=ts,
            kind=kind,
            source=source,
            text=text,
            own_text=own_text,
            has_paste=has_paste,
            has_image=has_image or marker_image,
            parent_uuid=r.get("parentUuid"),
        )
    ]


def _clean_text(raw: str) -> tuple[str, str, str, bool, bool]:
    """Return (kind, text, own_text, has_paste, has_image_marker)."""
    name = _COMMAND_NAME_RE.search(raw)
    if name:
        args = _COMMAND_ARGS_RE.search(raw)
        arg_text = args.group(1).strip() if args else ""
        command = f"{name.group(1).strip()} {arg_text}".strip()
        return "command", command, command, False, False

    bash = _BASH_INPUT_RE.search(raw)
    if bash:
        return "bash", bash.group(1).strip(), bash.group(1).strip(), False, False

    text = _INJECTED_RE.sub("", raw)
    has_image = bool(_IMAGE_MARKER_RE.search(text))
    text = _IMAGE_MARKER_RE.sub("", text)
    has_paste = bool(_PASTE_RE.search(text))
    own_text = _PASTE_BLOCK_RE.sub(" ", text)
    text = _PASTE_RE.sub("", text)
    return "typed", text.strip(), " ".join(own_text.split()), has_paste, has_image


def _is_rejection(content) -> bool:
    if isinstance(content, list):
        content = " ".join(c.get("text", "") for c in content if isinstance(c, dict))
    return isinstance(content, str) and any(m in content for m in _REJECTION_MARKERS)


def parse_agent_reply(r: dict, chat_id: str) -> Turn | None:
    """A sub-agent's reply (from its own log in `subagents/`): token counts only, filed under
    `chat_id`, the chat that started the sub-agent. Anything else in those logs is skipped."""
    if not isinstance(r, dict) or r.get("type") != "assistant":
        return None
    return _parse_assistant(r, chat_id, sidechain=True)


def _parse_assistant(r: dict, session_id: str, sidechain: bool = False) -> Turn | None:
    if r.get("isSidechain") and not sidechain:
        return None
    msg = r.get("message")
    if not isinstance(msg, dict):
        return None
    model = msg.get("model")
    if not msg.get("id") or model == "<synthetic>":
        return None
    usage = msg.get("usage") if isinstance(msg.get("usage"), dict) else {}
    cache = usage.get("cache_creation") if isinstance(usage.get("cache_creation"), dict) else {}
    return Turn(
        message_id=msg["id"],
        session_id=session_id,
        ts=r.get("timestamp"),
        model=model,
        effort=r.get("perTurnEffort") or r.get("effort"),
        input_tokens=_n(usage.get("input_tokens")),
        output_tokens=_n(usage.get("output_tokens")),
        cache_read_tokens=_n(usage.get("cache_read_input_tokens")),
        cache_creation_tokens=_n(usage.get("cache_creation_input_tokens")),
        cache_write_1h_tokens=_n(cache.get("ephemeral_1h_input_tokens")),
        ends_question=None if sidechain else _ends_question(msg.get("content")),
    )


def _ends_question(content) -> bool | None:
    """Did this record's last text end with a question? None when it has no text."""
    blocks = content if isinstance(content, list) else [{"type": "text", "text": content}]
    texts = [
        b["text"]
        for b in blocks
        if isinstance(b, dict) and b.get("type") == "text" and isinstance(b.get("text"), str)
    ]
    texts = [t for t in texts if t.strip()]
    if not texts:
        return None
    from headroom.rubric.engine import (
        asks_question,  # the mod's own test, from rules.json
    )

    return asks_question(texts[-1])


def _n(value) -> int:
    """A token count: a whole number of zero or more; anything else counts as 0."""
    return value if isinstance(value, int) and not isinstance(value, bool) and value > 0 else 0
