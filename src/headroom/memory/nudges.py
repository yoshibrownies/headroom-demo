"""The nudge catalog the mod reads (`<data folder>/nudges.json`).

The catalog is data, `skills/nudges.json` in the repository (PLAN.md 1.3, "Nudge catalog"). The mod
reads it from the data folder, like the snapshot, so it never needs to know where Headroom is
installed. Every ingest copies the packaged catalog there, so an update to Headroom reaches the mod.
Never raises: a catalog that cannot be copied must not fail the ingest that called it.
"""

from __future__ import annotations

import json
import os
import tempfile
from importlib import resources
from pathlib import Path

FILE_NAME = "nudges.json"
# The mod reads at most this much (hooks/optimizer.ts MAX_CATALOG_BYTES); a bigger file is never read.
MAX_BYTES = 65_536


def source_text() -> str | None:
    """The catalog text: packaged with the wheel, else the repository's own `skills/` folder."""
    try:
        packaged = resources.files("headroom").joinpath("_skills", FILE_NAME)
        if packaged.is_file():
            return packaged.read_text(encoding="utf-8")
    except (ModuleNotFoundError, FileNotFoundError, OSError):
        pass
    repo = Path(__file__).resolve().parents[3] / "skills" / FILE_NAME
    try:
        return repo.read_text(encoding="utf-8")
    except OSError:
        return None


def publish(data: Path, text: str | None = None) -> bool:
    """Copy the catalog into `data` in one step. True when it was written; False when there is
    nothing usable to write (no catalog, not JSON, too big) or the write failed."""
    try:
        text = source_text() if text is None else text
        if text is None or len(text.encode("utf-8")) > MAX_BYTES:
            return False
        json.loads(text)  # never publish a catalog the mod would refuse
        data.mkdir(parents=True, exist_ok=True)
        fd, tmp = tempfile.mkstemp(prefix=".nudges-", suffix=".tmp", dir=data)
        try:
            with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as f:
                f.write(text)
                f.flush()
                os.fsync(f.fileno())
            os.replace(tmp, data / FILE_NAME)
        except BaseException:
            Path(tmp).unlink(missing_ok=True)
            raise
        return True
    except Exception:  # noqa: BLE001 (any failure here must leave the ingest running)
        return False
