"""Windows only. Reviewed by Yoshi (CODEOWNERS). Imported only when running on Windows."""

import os
import signal
import subprocess
from pathlib import Path

NAME = "windows"


def data_dir() -> Path:
    """`~/.headroom` (C:\\Users\\<you>\\.headroom): the same name as on a Mac, one folder
    the user can inspect or delete."""
    return Path.home() / ".headroom"


def claude_dir() -> Path:
    """Claude Code's folder. Headroom only reads from it."""
    return Path.home() / ".claude"


def open_url(url: str) -> bool:
    """Opens `url` in the default browser through Windows' own file association.

    Only a local page or an https page is opened, so a bad link can never start a program.
    """
    if not url.startswith(("http://127.0.0.1", "http://localhost", "https://")):
        return False

    try:
        os.startfile(url)  # type: ignore[attr-defined]  # exists on Windows only
    except (OSError, AttributeError):
        return False

    return True


def start_background(argv: list[str], log: Path) -> bool:
    """Starts `argv` as its own process, with no console window, that keeps running after this
    one ends (the platform app, started by `headroom`). Its output goes to `log`."""
    flags = getattr(subprocess, "DETACHED_PROCESS", 0) | getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
    try:
        with open(log, "ab") as out:
            subprocess.Popen(  # noqa: S603 (argv is Headroom's own command, never user text)
                argv, stdin=subprocess.DEVNULL, stdout=out, stderr=subprocess.STDOUT,
                creationflags=flags, close_fds=True,
            )
    except OSError:
        return False
    return True


def stop_process(pid: int) -> bool:
    """Ends process `pid` (TerminateProcess), as `headroom stop` does when the app does not stop
    itself. True if it was ended."""
    try:
        os.kill(pid, signal.SIGTERM)  # on Windows: TerminateProcess
    except (OSError, ValueError):
        return False
    return True
