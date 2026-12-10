"""Installs Headroom's Claude Code mod so it loads in every session.

Claude Code installs a mod from a "marketplace": a folder (or repository) with a
`.claude-plugin/marketplace.json` that lists it. Headroom carries its own copy of
that folder inside the package, puts it in Headroom's data folder, and asks the
`claude` command to register and install it. The same steps work on macOS and
Windows, so nothing here is OS-specific.
"""

from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

from headroom import platform

MARKETPLACE = "headroom"
PLUGIN = f"headroom@{MARKETPLACE}"
# Parts of the mod that a user's computer does not need. scripts/package_mod.py uses the same list.
SKIP_PATTERNS = (
    "*.test.ts", "*.test.tsx", "golden-cases.ts", "sandbox-test.sh", "tsconfig.json", "tsconfig.check.json", "design", ".gitignore"
)
_SKIP = shutil.ignore_patterns(*SKIP_PATTERNS)


class ModError(Exception):
    """A step failed; the message is ready to show to the user."""


def bundled_dir() -> Path:
    """The marketplace folder Headroom ships: inside the package when installed,
    the repository root when run from a checkout."""
    packaged = Path(__file__).resolve().parent / "_marketplace"
    if (packaged / ".claude-plugin" / "marketplace.json").is_file():
        return packaged

    checkout = Path(__file__).resolve().parents[2]
    if (checkout / ".claude-plugin" / "marketplace.json").is_file() and (checkout / "mod").is_dir():
        return checkout

    raise ModError("the mod's files are missing from this Headroom install. Install Headroom again.")


def installed_dir() -> Path:
    """Where the mod's files live on this computer once installed."""
    return platform.data_dir() / "claude-mod"


def _claude() -> str:
    path = shutil.which("claude")
    if path is None:
        raise ModError("the `claude` command was not found. Install Claude Code, then run: headroom mod install")
    return path


def _run(*args: str, check: bool = True) -> subprocess.CompletedProcess[str]:
    # Read as UTF-8: on Windows the default (cp1252) cannot decode every character in `claude plugin list`,
    # which made `headroom mod status` crash. A character it cannot read is replaced, never fatal.
    result = subprocess.run(
        [_claude(), "plugin", *args], capture_output=True, text=True, encoding="utf-8", errors="replace"
    )
    if check and result.returncode != 0:
        detail = (result.stderr or result.stdout).strip().splitlines()
        raise ModError(f"`claude plugin {' '.join(args)}` failed: {detail[-1] if detail else 'no message'}")
    return result


def _copy_files() -> Path:
    source = bundled_dir()
    target = installed_dir()
    if target.exists():
        shutil.rmtree(target)
    target.mkdir(parents=True)
    shutil.copytree(source / ".claude-plugin", target / ".claude-plugin")
    shutil.copytree(source / "mod", target / "mod", ignore=_SKIP)
    return target


def is_installed() -> bool:
    return PLUGIN in _run("list", check=False).stdout


def install() -> Path:
    """Copy the mod to the data folder and install it for this user. Running it
    again replaces the files, which is how an upgrade reaches Claude Code."""
    _claude()
    target = _copy_files()
    # Registering again is safe; an old registration may point somewhere else.
    _run("marketplace", "remove", MARKETPLACE, check=False)
    _run("marketplace", "add", str(target))
    _run("install", PLUGIN, "--scope", "user")
    return target


def uninstall() -> None:
    _run("uninstall", PLUGIN, check=False)
    _run("marketplace", "remove", MARKETPLACE, check=False)
    if installed_dir().exists():
        shutil.rmtree(installed_dir())
