"""Picks the one file for this computer's OS. All OS-specific code lives in
`macos.py` (Sam) and `windows.py` (Yoshi); the rest of Headroom imports from here.

Each OS file provides the same six names:

- `NAME`: a short label for messages ("macos", "windows").
- `data_dir()`: the folder for Headroom's own files.
- `claude_dir()`: Claude Code's folder, which Headroom only reads.
- `open_url(url)`: open a page in the default browser; True if it was handed over.
- `start_background(argv, log)`: start a process that outlives this one (the platform app).
- `stop_process(pid)`: end that process (`headroom stop`, when the app does not stop itself).

Only the file for the running OS is imported, so a mistake in one cannot break the other.
"""

import importlib
import sys

from headroom.platform import _generic

_FILES = {"darwin": "macos", "win32": "windows"}


def _load(os_key: str):
    """The OS file for `os_key`, or the generic fallback when there is none yet."""
    name = _FILES.get(os_key)

    if name is None:
        return _generic

    try:
        return importlib.import_module(f"headroom.platform.{name}")
    except ModuleNotFoundError as error:
        # Only a missing OS file falls back; a broken import inside one must be seen.
        if error.name != f"headroom.platform.{name}":
            raise
        return _generic


_current = _load(sys.platform)

NAME = _current.NAME
data_dir = _current.data_dir
claude_dir = _current.claude_dir
open_url = _current.open_url
start_background = _current.start_background
stop_process = _current.stop_process
