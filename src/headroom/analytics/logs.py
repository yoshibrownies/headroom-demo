"""Read token usage from Claude Code's chat logs. Read-only: Headroom never writes there.

Claude Code writes one JSONL file per chat at `<claude dir>/projects/<project folder>/<chat id>.jsonl`
and one per sub-agent helper at `.../<chat id>/subagents/*.jsonl`. Every reply records the API's own
usage counts. One reply is often written as several records with the same counts, so replies are
counted once, by message id (checked on a real log: 26 records were 10 replies).

The app no longer uses this full read: since the port of Pompy's reader (3 Dec) the Analytics page
reads the store through `tokens.load()`. `read_replies()` stays as an independent check: the tests
compare the store's numbers with it. `Reply` is the row every analytics component takes.
"""

from __future__ import annotations

import json
import os
from dataclasses import dataclass, replace
from datetime import datetime
from pathlib import Path

from headroom import platform


@dataclass(frozen=True)
class Reply:
    """One reply from Claude, with its four token counts."""

    message_id: str
    chat_id: str  # the chat; a helper's replies keep their parent chat's id
    context_id: str  # the context window: the chat itself, or one helper run
    project: str
    helper: bool  # True when a sub-agent helper wrote it
    ts: datetime
    cache_read: int  # cached: re-read from the prompt cache
    cache_write: int  # new: read for the first time, then cached
    input: int  # new: read without caching
    output: int  # new: written by Claude
    cache_write_1h: int  # part of cache_write kept for an hour rather than 5 minutes
    prompt_no: int  # prompts typed in this chat so far (0 for helpers)

    @property
    def cached(self) -> int:
        return self.cache_read

    @property
    def new(self) -> int:
        return self.cache_write + self.input + self.output


def projects_dir() -> Path:
    """Claude Code's `projects` folder; `CLAUDE_CONFIG_DIR` moves it."""
    base = os.environ.get("CLAUDE_CONFIG_DIR")
    return (Path(base).expanduser() if base else platform.claude_dir()) / "projects"


def read_replies(root: Path | None = None) -> list[Reply]:
    """Every reply under `root`, each counted once, oldest first. Unreadable lines are skipped."""
    root = root or projects_dir()
    if not root.is_dir():
        return []

    found: dict[str, Reply] = {}
    project_of: dict[str, str | None] = {}  # None: a sandbox test chat, left out
    for path in sorted(root.glob("*/*.jsonl")):
        project = _read(path, path.stem, path.stem, False, path.parent.name, found)
        project_of[path.stem] = project
    for path in sorted(root.glob("*/*/subagents/*.jsonl")):
        chat_id = path.parent.parent.name
        if chat_id in project_of and project_of[chat_id] is None:
            continue  # a sandbox test chat's helper
        fallback = project_of.get(chat_id) or path.parent.parent.parent.name
        _read(path, chat_id, f"{chat_id}/{path.stem}", True, fallback, found)
    return sorted(found.values(), key=lambda r: r.ts)


def _read(
    path: Path, chat_id: str, context_id: str, helper: bool, fallback: str, found: dict
) -> str | None:
    """Add the file's replies to `found`; returns the project name used, or None for a chat run
    by mod/sandbox-test.sh, which is left out (`store.is_sandbox_chat`, the ingest's rule)."""
    project = ""
    cwds: list[str] = []
    prompt_no = 0
    pending: list[tuple[dict, dict, datetime, int]] = []
    try:
        with path.open(encoding="utf-8", errors="replace") as lines:
            for line in lines:
                try:
                    record = json.loads(line)
                except ValueError:
                    continue
                if not isinstance(record, dict):
                    continue
                if isinstance(record.get("cwd"), str):
                    cwds.append(record["cwd"])
                    if not project:
                        project = _name(record["cwd"])
                kind = record.get("type")
                if kind == "user" and not helper and _is_typed(record):
                    prompt_no += 1
                elif kind == "assistant":
                    message = record.get("message") or {}
                    ts = _time(record.get("timestamp"))
                    if message.get("id") and message.get("model") != "<synthetic>" and ts:
                        pending.append((message, message.get("usage") or {}, ts, prompt_no))
    except OSError:
        return project or fallback

    from headroom.store import is_sandbox_chat

    log_folder = path.parent.parent.parent.name if helper else path.parent.name
    if is_sandbox_chat(cwds, log_folder):
        return None
    project = project or fallback
    for message, usage, ts, number in pending:
        cache = usage.get("cache_creation") if isinstance(usage.get("cache_creation"), dict) else {}
        reply = Reply(
            message_id=message["id"],
            chat_id=chat_id,
            context_id=context_id,
            project=project,
            helper=helper,
            ts=ts,
            cache_read=_n(usage.get("cache_read_input_tokens")),
            cache_write=_n(usage.get("cache_creation_input_tokens")),
            input=_n(usage.get("input_tokens")),
            output=_n(usage.get("output_tokens")),
            cache_write_1h=_n(cache.get("ephemeral_1h_input_tokens")),
            prompt_no=number,
        )
        old = found.get(reply.message_id)
        if old:  # same reply written again: keep the largest of each count
            reply = replace(
                old,
                cache_read=max(old.cache_read, reply.cache_read),
                cache_write=max(old.cache_write, reply.cache_write),
                input=max(old.input, reply.input),
                output=max(old.output, reply.output),
                cache_write_1h=max(old.cache_write_1h, reply.cache_write_1h),
            )
        found[reply.message_id] = reply
    return project


def _is_typed(record: dict) -> bool:
    """A prompt the user typed: not a tool result, not text Claude Code inserted."""
    if record.get("isMeta") or record.get("isSidechain"):
        return False
    content = (record.get("message") or {}).get("content")
    if isinstance(content, list):
        if any(isinstance(b, dict) and b.get("type") == "tool_result" for b in content):
            return False
        content = " ".join(
            b.get("text", "") for b in content if isinstance(b, dict) and b.get("type") == "text"
        )
    if not isinstance(content, str):
        return False
    text = content.strip()
    return bool(text) and not text.startswith(("<", "[Request interrupted"))


def _name(cwd: str) -> str:
    from headroom.store import project_name  # one rule for both readers

    return project_name(cwd)


def _time(value) -> datetime | None:
    if not isinstance(value, str):
        return None
    try:
        ts = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None
    return ts if ts.tzinfo else None


def _n(value) -> int:
    return value if isinstance(value, int) and value > 0 else 0
