"""Fallback with no OS-specific code: used on Linux (CI) and for an OS whose file
is not written yet. Linux is expected to work but is not a supported platform."""

import os
import signal
import subprocess
import webbrowser
from pathlib import Path

NAME = "generic"


def data_dir() -> Path:
    return Path.home() / ".headroom"


def claude_dir() -> Path:
    return Path.home() / ".claude"


def open_url(url: str) -> bool:
    return webbrowser.open(url)


def start_background(argv: list[str], log: Path) -> bool:
    """Starts `argv` as its own process that keeps running after this one ends (the platform
    app, started by `headroom`). Its output goes to `log`; True if it started."""
    try:
        with open(log, "ab") as out:
            subprocess.Popen(  # noqa: S603 (argv is Headroom's own command, never user text)
                argv, stdin=subprocess.DEVNULL, stdout=out, stderr=subprocess.STDOUT,
                start_new_session=True, close_fds=True,
            )
    except OSError:
        return False
    return True


def stop_process(pid: int) -> bool:
    """Asks process `pid` to end (SIGTERM), as `headroom stop` does when the app does not stop
    itself. True if the signal was sent."""
    try:
        os.kill(pid, signal.SIGTERM)
    except (OSError, ValueError):
        return False
    return True
