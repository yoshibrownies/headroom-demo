"""Episodes (PLAN.md 1.3, Memory: "episodes (past prompts and scores)"): each task the user gave
Claude, with its rubric score, what it cost in tokens, and how it went.

An episode starts at a typed prompt the rubric scored as a task (small or complex) and runs until
the next task in the same chat, or the end of the chat. What happens in between belongs to it:
- Claude's replies (and its helpers' replies), whose tokens are the episode's cost;
- the user's other prompts in that span: answers to Claude, short questions, /commands, shell
  commands. A vague rejection among them ("no, not like that") counts as a redo;
- the friction events in that span: interrupts, refused tools, a compaction.

Built from what `headroom ingest` already stores, so nothing new is kept and nothing is copied.
Episodes stay off the Enter path (PLAN.md 1.3): they feed later features, such as search over
past prompts and the advisor ("a stronger prompt you wrote for a similar task").

An episode carries the user's own words of the task prompt (`text`), read from the store on this
computer. Nothing here prints or logs them (an episode's repr leaves them out); anything that
shows them must be the user's own view.

Known limits, because the store does not record which prompt each reply answers:
- a task typed while Claude was still answering the one before (`queued`) is stamped at Enter, so
  the end of the earlier task's replies count toward it; its cost is approximate;
- a resumed chat is stored as a new chat, and its work before its first new task (an answer to
  Claude, a "continue") belongs to no episode.
"""

from __future__ import annotations

import sqlite3
from bisect import bisect_right
from collections import defaultdict
from dataclasses import asdict, dataclass, field
from datetime import UTC, datetime
from pathlib import Path

from headroom.rubric.rules import RULES, Rules

FRICTION = ("interrupt", "tool_rejected", "compaction")
# Refusing a tool writes the refusal and, right after it, "[Request interrupted by user for tool
# use]", which ingest keeps as an interrupt. Within this gap the interrupt is the same refusal.
SAME_REFUSAL = 5  # seconds


@dataclass
class Episode:
    uuid: str  # the task prompt's id
    session_id: str
    project: str  # the chat's folder name ("" if unknown)
    ts: str  # when the task was sent (UTC, as Claude Code wrote it)
    end_ts: str | None  # when the next task in the chat was sent; None: the chat's last task
    text: str = field(repr=False)  # the user's own words of the task prompt (pasted blocks removed)
    words: int
    verdict: str  # pass (small task) | hold | nudge | silent (complex task)
    score10: float | None
    met: int | None
    missing: list[str]  # points not met, in rubric order
    queued: bool = False  # typed while Claude was still answering: its token cost is approximate
    replies: int = 0  # Claude's replies in the episode (helpers not counted)
    follow_ups: int = 0  # the user's other prompts in the episode
    redos: int = 0  # of those, vague rejections of Claude's work
    interrupts: int = 0
    tool_rejections: int = 0
    compacted: bool = False
    tokens: dict = field(default_factory=dict)  # cached / new / total, and helpers' total

    @property
    def is_complex(self) -> bool:
        return self.verdict in ("hold", "nudge", "silent")

    def to_dict(self) -> dict:
        return asdict(self)


def _time(value) -> datetime | None:
    if not isinstance(value, str):
        return None
    try:
        when = datetime.fromisoformat(value)
    except ValueError:
        return None
    return when.astimezone(UTC) if when.tzinfo else when.replace(tzinfo=UTC)


def build(conn: sqlite3.Connection, sessions: list[str] | None = None, rules: Rules = RULES) -> list[Episode]:
    """Every episode in the store, oldest first. `sessions`: only these chats (None: every chat)."""
    only, args = "", []
    if sessions is not None:
        if not sessions:
            return []
        only, args = f" WHERE p.session_id IN ({', '.join('?' * len(sessions))})", list(sessions)
    points = ", ".join(f's."{p}"' for p in rules.points)
    prompts = conn.execute(
        f"""SELECT p.uuid, p.session_id, p.ts, p.own_text, p.word_len, p.id,
                   s.role, s.verdict, s.score10, s.met, p.source, {points}
            FROM prompts p LEFT JOIN prompt_scores s ON s.uuid = p.uuid{only}""",
        args,
    ).fetchall()
    projects = dict(conn.execute("SELECT session_id, COALESCE(project_name, '') FROM sessions").fetchall())

    by_chat: dict[str, list] = defaultdict(list)
    for row in prompts:
        when = _time(row[2])
        if when is not None:
            by_chat[row[1]].append((when, row[5], row))
    episodes: list[Episode] = []
    starts: dict[str, list[datetime]] = {}  # per chat: when each episode began
    index: dict[str, list[Episode]] = {}
    for chat, rows in by_chat.items():
        rows.sort(key=lambda t: (t[0], t[1]))
        tasks = [(when, row) for when, _, row in rows if row[6] == "task"]
        chat_episodes = []
        for i, (when, row) in enumerate(tasks):
            flags = row[11:]
            episode = Episode(
                uuid=row[0],
                session_id=chat,
                project=projects.get(chat, ""),
                ts=row[2],
                end_ts=tasks[i + 1][1][2] if i + 1 < len(tasks) else None,
                text=row[3] or "",
                words=row[4] or 0,
                verdict=row[7],
                score10=row[8],
                met=row[9],
                missing=[p for p, ok in zip(rules.points, flags, strict=True) if not ok],
                queued=row[10] == "queued",
                tokens={"cached": 0, "new": 0, "total": 0, "helpers": 0},
            )
            chat_episodes.append(episode)
        if not chat_episodes:
            continue
        starts[chat] = [when for when, _ in tasks]
        index[chat] = chat_episodes
        episodes.extend(chat_episodes)
        # The user's other prompts: each belongs to the latest task before it.
        for when, _, row in rows:
            if row[6] == "task":
                continue
            episode = _owner(starts[chat], index[chat], when)
            if episode is not None:
                episode.follow_ups += 1
                episode.redos += row[6] == "vague_rejection"

    for chat, ts, read, write, inp, out in conn.execute(
        """SELECT session_id, ts, cache_read_tokens, cache_creation_tokens, input_tokens, output_tokens
           FROM turns"""
    ):
        episode = _owner(starts.get(chat), index.get(chat), _time(ts))
        if episode is not None:
            episode.replies += 1
            cached, new = read or 0, (write or 0) + (inp or 0) + (out or 0)
            episode.tokens["cached"] += cached
            episode.tokens["new"] += new
            episode.tokens["total"] += cached + new
    # A helper's whole run belongs to the task that started it (the one running at its first
    # reply), even if the run goes on after the user sends the next task.
    runs: dict[tuple, list] = defaultdict(list)
    for chat, agent, ts, read, write, inp, out in conn.execute(
        """SELECT session_id, agent_id, ts, cache_read_tokens, cache_creation_tokens, input_tokens,
                  output_tokens FROM agent_turns"""
    ):
        when = _time(ts)
        if when is not None:
            runs[(chat, agent)].append((when, (read or 0) + (write or 0) + (inp or 0) + (out or 0)))
    for (chat, _agent), turns in runs.items():
        episode = _owner(starts.get(chat), index.get(chat), min(when for when, _ in turns))
        if episode is not None:
            episode.tokens["helpers"] += sum(n for _, n in turns)
    friction = sorted(
        (when, chat, kind)
        for chat, ts, kind in conn.execute(
            f"SELECT session_id, ts, kind FROM events WHERE kind IN ({', '.join('?' * len(FRICTION))})", FRICTION
        )
        if (when := _time(ts)) is not None
    )
    refused: dict[str, datetime] = {}  # each chat's last refused tool
    for when, chat, kind in friction:
        episode = _owner(starts.get(chat), index.get(chat), when)
        if kind == "tool_rejected":
            refused[chat] = when
        if episode is None:
            continue
        if kind == "interrupt":
            if chat in refused and (when - refused[chat]).total_seconds() <= SAME_REFUSAL:
                continue  # the interrupt Claude Code writes for the refusal just counted
            episode.interrupts += 1
        elif kind == "tool_rejected":
            episode.tool_rejections += 1
        else:
            episode.compacted = True

    episodes.sort(key=lambda e: (_time(e.ts), e.session_id, e.uuid))
    return episodes


def _owner(starts: list[datetime] | None, episodes: list[Episode] | None, when: datetime | None) -> Episode | None:
    """The episode a moment belongs to: the latest task sent at or before it. Before a chat's
    first task (or with no time), none."""
    if not starts or episodes is None or when is None:
        return None
    i = bisect_right(starts, when) - 1
    return episodes[i] if i >= 0 else None


def summarize(episodes: list[Episode]) -> dict:
    """Counts only, never the words: how many episodes, how many complex, how they went."""
    complex_ = [e for e in episodes if e.is_complex]
    return {
        "episodes": len(episodes),
        "complex": len(complex_),
        "with_redo": sum(1 for e in episodes if e.redos),
        "interrupted": sum(1 for e in episodes if e.interrupts),
        "with_refused_tool": sum(1 for e in episodes if e.tool_rejections),
        "compacted": sum(1 for e in episodes if e.compacted),
        "queued": sum(1 for e in episodes if e.queued),
        "tokens": sum(e.tokens.get("total", 0) for e in episodes),
    }


def load(source: Path | None = None, data: Path | None = None) -> list[Episode]:
    """Bring the store (and its scores) up to date with Claude Code's logs, then build the episodes."""
    from headroom import ingest, store

    data = data or ingest.data_dir()
    ingest.ingest(source, data)
    conn = store.connect(data / store.DB_NAME)
    try:
        return build(conn)
    finally:
        conn.close()
