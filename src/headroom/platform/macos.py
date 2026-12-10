"""macOS only. Reviewed by Sam (CODEOWNERS). Imported only when running on a Mac."""

import os
import signal
import subprocess
from pathlib import Path

NAME = "macos"

_OPEN = "/usr/bin/open"


def data_dir() -> Path:
    """`~/.headroom`: one folder the user can inspect or delete."""
    return Path.home() / ".headroom"


def claude_dir() -> Path:
    """Claude Code's folder. Headroom only reads from it."""
    return Path.home() / ".claude"


def open_url(url: str) -> bool:
    """Opens `url` in the default browser with the system `open` command."""
    if not url.startswith(("http://127.0.0.1", "http://localhost", "https://")):
        return False

    try:
        return subprocess.run([_OPEN, url], check=False, timeout=10).returncode == 0
    except (OSError, subprocess.TimeoutExpired):
        return False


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
