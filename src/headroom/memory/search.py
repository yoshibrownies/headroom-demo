"""Search over past prompts (PLAN.md 1.3, Memory: "hybrid search runs in the background, never at
Enter"; docs/ROADMAP.md Wed 9: "keyword + meaning, BGE-small, over episodes").

Two searches over the episodes (`memory/episodes.py`), joined into one ranking:
- **keywords**: SQLite's full-text search (FTS5, built into Python), ranked by bm25. Exact words
  such as file names and error messages are found this way. Always on;
- **meaning**: each task's words as a vector from a small local model (BGE-small through the
  optional `fastembed` package: `headroom[memory]`), compared with the query's vector. Finds
  "sign-in page" for "login screen". Off when the package or its model is not there: search
  then falls back to keywords only, as the roadmap's Windows note says. The model (about 70 MB)
  is downloaded from Hugging Face only when the user asks (`headroom search --get-model`), into
  `<data folder>/models`; after that it is only read from there, with no network.

The two rankings are joined by reciprocal rank fusion (each list gives 1 / (RRF_K + rank)), so
neither score scale has to be trusted. The keyword index is built in memory for each search; the
vectors are kept in `<data folder>/vectors.db`, so each past prompt is turned into a vector once.
The vectors come from the user's prompts, so they are treated like the store: kept on this
computer, rows of prompts no longer in the store are removed, and a rebuild deletes the file.

No prompt ever leaves this computer. Search never runs at Enter.
"""

from __future__ import annotations

import hashlib
import math
import re
import sqlite3
from array import array
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from pathlib import Path

from headroom.memory.episodes import Episode, build

MODEL = "BAAI/bge-small-en-v1.5"  # BGE-small (docs/ROADMAP.md, Wed 9)
VECTORS_FILE = "vectors.db"
MODELS_DIR = "models"
RRF_K = 60  # the usual constant for reciprocal rank fusion
CANDIDATES = 50  # how many of each ranking are fused
# A meaning match below this is not counted (placeholder). With BGE-small, on Sam's history on
# 6 Dec, a random past task scored about 0.55 against a query and the top tenth about 0.6 to 0.7.
MIN_SIMILARITY = 0.65
# Words as SQLite's unicode61 index sees them: letters and digits of any language, so "café",
# "Müller" and "日本語" are whole words. Kept with dots, slashes and hyphens inside, so a file
# path is one search term (it is then matched as a phrase of its parts).
_WORD_RE = re.compile(r"[^\W_]+(?:[./_-][^\W_]+)*")
INSTALL_HINT = (
    "uv tool install --force --python 3.13 'headroom[memory] @ git+https://github.com/SamSto4/Headroom'"
)

Embedder = Callable[[Sequence[str]], list[list[float]]]


@dataclass
class Hit:
    episode: Episode
    score: float  # the fused score: higher is better
    keyword_rank: int | None  # 1 = best keyword match; None: not a keyword match
    meaning_rank: int | None  # 1 = closest in meaning; None: not compared, or not close


@dataclass
class Result:
    hits: list[Hit]
    meaning: str  # "on", or why meaning search was off this time


def default_embedder(data: Path | None = None, allow_download: bool = False) -> tuple[Embedder | None, str]:
    """BGE-small through fastembed, or None and why not. Never raises. The model is read from
    `<data>/models` only; `allow_download` lets fastembed fetch it from Hugging Face first."""
    try:
        from fastembed import TextEmbedding  # optional: headroom[memory]
    except Exception:  # noqa: BLE001 (any import failure means keyword search only)
        return None, f"meaning search needs the optional fastembed package: {INSTALL_HINT}"
    if data is None:
        from headroom import ingest

        data = ingest.data_dir()
    try:  # fastembed logs its own errors to the terminal; Headroom says what happened instead
        from loguru import logger

        logger.disable("fastembed")
    except Exception:  # noqa: BLE001, S110 (only quieter output is lost)
        pass
    try:
        model = TextEmbedding(MODEL, cache_dir=str(data / MODELS_DIR), local_files_only=not allow_download)
    except Exception as e:  # noqa: BLE001 (not downloaded yet, no network, a broken cache, ...)
        if not allow_download:
            return None, "the meaning model is not downloaded yet: run 'headroom search --get-model' once (about 70 MB)"
        return None, f"the meaning model could not be downloaded ({type(e).__name__})"

    def embed(texts: Sequence[str]) -> list[list[float]]:
        return [list(map(float, v)) for v in model.embed(list(texts))]

    return embed, "on"


def _fts_query(query: str) -> str | None:
    """The query's words as an FTS5 query that matches any of them. Each word is quoted, so
    nothing the user types can be read as FTS5 syntax (AND, NEAR, *, column names)."""
    words = []
    for w in _WORD_RE.findall(query):
        quoted = '"' + w.replace('"', '""') + '"'
        if quoted not in words:
            words.append(quoted)
    return " OR ".join(words) if words else None


def keyword_ranking(episodes: Sequence[Episode], query: str) -> list[int]:
    """Indexes into `episodes`, best keyword match first (bm25). Empty when nothing matches."""
    fts = _fts_query(query)
    if fts is None or not episodes:
        return []
    db = sqlite3.connect(":memory:")
    try:
        db.execute("CREATE VIRTUAL TABLE t USING fts5(body, tokenize = 'unicode61 remove_diacritics 2')")
        db.executemany("INSERT INTO t (rowid, body) VALUES (?, ?)", ((i, e.text) for i, e in enumerate(episodes)))
        rows = db.execute(
            "SELECT rowid FROM t WHERE t MATCH ? ORDER BY bm25(t), rowid LIMIT ?", (fts, CANDIDATES)
        ).fetchall()
    finally:
        db.close()
    return [r[0] for r in rows]


def _digest(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()[:16]


def _cosine(a: Sequence[float], b: Sequence[float]) -> float:
    if len(a) != len(b):  # vectors from another model: not comparable
        return 0.0
    dot = sum(x * y for x, y in zip(a, b, strict=True))
    na, nb = math.sqrt(sum(x * x for x in a)), math.sqrt(sum(y * y for y in b))
    return dot / (na * nb) if na and nb else 0.0


def _open_cache(cache: Path | None) -> sqlite3.Connection:
    """The vector cache. A damaged file is only a cache: it is moved aside and started again."""
    for attempt in (1, 2):
        store = sqlite3.connect(cache if cache is not None else ":memory:")
        try:
            store.execute(
                "CREATE TABLE IF NOT EXISTS vectors (uuid TEXT, model TEXT, digest TEXT, vector BLOB,"
                " PRIMARY KEY (uuid, model))"
            )
            return store
        except sqlite3.DatabaseError:
            store.close()
            if cache is None or attempt == 2:
                raise
            cache.replace(cache.with_name(cache.name + ".damaged"))
    raise AssertionError("unreachable")


def _decode(blob) -> list[float] | None:
    try:
        return array("f", blob).tolist()
    except (TypeError, ValueError):
        return None


def _vectors(
    episodes: Sequence[Episode], embed: Embedder, cache: Path | None, model: str, keep: set[str] | None = None
) -> list[list[float]]:
    """Each episode's vector: from the cache when its words have not changed, else made now.
    `keep`: every prompt id still in the store; cached rows of any other prompt are removed."""
    store = _open_cache(cache)
    try:
        if keep is not None:
            gone = [u for (u,) in store.execute("SELECT DISTINCT uuid FROM vectors") if u not in keep]
            store.executemany("DELETE FROM vectors WHERE uuid = ?", ((u,) for u in gone))
            if gone:
                store.commit()
        known = {
            uuid: (digest, blob)
            for uuid, digest, blob in store.execute("SELECT uuid, digest, vector FROM vectors WHERE model = ?", (model,))
        }
        out: list[list[float] | None] = []
        missing: list[int] = []
        for i, e in enumerate(episodes):
            hit = known.get(e.uuid)
            vector = _decode(hit[1]) if hit is not None and hit[0] == _digest(e.text) else None
            if vector:
                out.append(vector)
            else:
                out.append(None)
                missing.append(i)
        if missing:
            made = embed([episodes[i].text for i in missing])
            if len(made) != len(missing):
                raise ValueError("the embedder returned the wrong number of vectors")
            for i, vector in zip(missing, made, strict=True):
                out[i] = list(vector)
                store.execute(
                    "INSERT OR REPLACE INTO vectors VALUES (?, ?, ?, ?)",
                    (episodes[i].uuid, model, _digest(episodes[i].text), array("f", vector).tobytes()),
                )
            store.commit()
        return [v if v is not None else [] for v in out]
    finally:
        store.close()


def meaning_ranking(
    episodes: Sequence[Episode],
    query: str,
    embed: Embedder,
    cache: Path | None = None,
    model: str = MODEL,
    keep: set[str] | None = None,
) -> list[int]:
    """Indexes into `episodes`, closest in meaning first; only those at least MIN_SIMILARITY."""
    if not query.strip() or not episodes:
        return []
    vectors = _vectors(episodes, embed, cache, model, keep)
    (q,) = embed([query])
    scored = sorted(
        ((sim, i) for i, v in enumerate(vectors) if (sim := _cosine(q, v)) >= MIN_SIMILARITY),
        key=lambda t: (-t[0], t[1]),
    )
    return [i for _, i in scored[:CANDIDATES]]


def search(
    conn: sqlite3.Connection,
    query: str,
    *,
    limit: int = 5,
    min_score: float | None = None,
    exclude: str | None = None,
    data: Path | None = None,
    embedder: Embedder | None = None,
    meaning: str | None = None,
    sessions: list[str] | None = None,
) -> Result:
    """Past tasks like `query`, best first. `min_score`: only tasks that scored at least this (out
    of 10), for "a stronger prompt you wrote for a similar task". `exclude`: an episode to leave
    out (the task being compared). `data`: the folder for the vector cache (None: no cache).
    `embedder`: how to turn words into vectors; None (with `meaning` None) uses BGE-small if it
    is installed. Never raises for a missing or failing meaning model: keywords are used alone."""
    episodes = [
        e
        for e in build(conn, sessions=sessions)
        if e.text.strip() and e.uuid != exclude and (min_score is None or (e.score10 or 0) >= min_score)
    ]
    if embedder is None and meaning is None:
        embedder, meaning = default_embedder(data)
    meaning = "on" if embedder is not None else (meaning or "off")
    by_keyword = keyword_ranking(episodes, query)
    by_meaning: list[int] = []
    if embedder is not None:
        keep = {u for (u,) in conn.execute("SELECT uuid FROM prompts")}
        try:
            by_meaning = meaning_ranking(
                episodes, query, embedder, None if data is None else data / VECTORS_FILE, keep=keep
            )
        except Exception as e:  # noqa: BLE001 (any model or cache failure: keywords alone)
            meaning = f"meaning search failed ({type(e).__name__})"
    scores: dict[int, float] = {}
    for ranking in (by_keyword, by_meaning):
        for rank, i in enumerate(ranking, start=1):
            scores[i] = scores.get(i, 0.0) + 1 / (RRF_K + rank)
    keyword_rank = {i: r for r, i in enumerate(by_keyword, start=1)}
    meaning_rank = {i: r for r, i in enumerate(by_meaning, start=1)}
    order = sorted(scores, key=lambda i: (-scores[i], keyword_rank.get(i, CANDIDATES + 1), i))
    hits = [
        Hit(episodes[i], round(scores[i], 6), keyword_rank.get(i), meaning_rank.get(i))
        for i in order[: max(limit, 0)]
    ]
    return Result(hits, meaning)


def report(result: Result, width: int = 100) -> str:
    """The lines `headroom search` prints. They show the user's own past prompts, on their own
    computer, shortened to one line each; nothing is logged."""
    out = []
    if not result.hits:
        out.append("No past task matches those words.")
    for n, h in enumerate(result.hits, start=1):
        e = h.episode
        # Control characters (escape codes, bells) never reach the terminal.
        words = " ".join("".join(ch if ch.isprintable() else " " for ch in e.text).split())
        project = "".join(ch for ch in e.project if ch.isprintable())
        if len(words) > width:
            words = words[: width - 3].rstrip() + "..."
        score = f"{e.score10:g}/10" if e.score10 is not None else "not scored"
        out.append(f"{n}. {(e.ts or '')[:10]}  {project or '(no project)'}  {score}")
        out.append(f"   {words}")
    out.append("")
    out.append(
        "Search: keywords and meaning." if result.meaning == "on" else f"Search: keywords only ({result.meaning})."
    )
    return "\n".join(out) + "\n"


def get_model(data: Path | None = None) -> str:
    """Download the meaning model into `<data>/models` (the user asked for it). Returns what
    happened, in words."""
    embedder, why = default_embedder(data, allow_download=True)
    return "The meaning model is ready: search now uses meaning as well as keywords." if embedder else why


def load(query: str, limit: int = 5, source: Path | None = None, data: Path | None = None) -> Result:
    """Bring the store up to date with Claude Code's logs, then search it."""
    from headroom import ingest, store

    data = data or ingest.data_dir()
    ingest.ingest(source, data)
    conn = store.connect(data / store.DB_NAME)
    try:
        return search(conn, query, limit=limit, data=data)
    finally:
        conn.close()
