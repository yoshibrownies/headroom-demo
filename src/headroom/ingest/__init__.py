"""Reads Claude Code's chat logs into Headroom's store. Ported from Pompy (Sam's earlier project).

- `parse.py`: turns one log line into a clean item (a prompt, a reply's token counts, an event,
  chat info). No file access.
- `reader.py`: reads only new lines, keeps raw copies in `~/.headroom/raw`, rebuilds the store
  from them, and saves sub-agent token counts under their chat.
"""

from headroom.ingest.reader import (
    Report,
    data_dir,
    ingest,
    is_paused,
    rebuild,
    set_paused,
    source_dir,
    summary,
)

__all__ = ["Report", "data_dir", "ingest", "is_paused", "rebuild", "set_paused", "source_dir", "summary"]
