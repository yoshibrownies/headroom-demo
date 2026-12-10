"""Installs Headroom's skills (`skills/` in the repository) where Claude Code finds them.

Claude Code reads a skill from `~/.claude/skills/<name>/SKILL.md` (`$CLAUDE_CONFIG_DIR/skills` when
that is set). The catalog of nudges only
suggests a skill that is installed, so without this step the Token Optimizer stays quiet.

Changing `~/.claude` is the user's call (PLAN.md 1.3: consent, preview, backup), so:
- `plan()` only looks: which skills are new, already the same, or different from the user's own;
- `install()` copies the new ones, never touches one that is the same, and leaves a different one
  alone (a user may have their own `caveman`) unless `force` is set, when it is moved to a backup
  folder first, never deleted.
Same on macOS and Windows: no OS-specific code.
"""

from __future__ import annotations

import filecmp
import os
import shutil
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path

SKILL_FILE = "SKILL.md"
BACKUP_DIR = ".headroom-backup"


class SkillsError(Exception):
    """A step failed; the message is ready to show to the user."""


@dataclass(frozen=True)
class Item:
    name: str
    # new: not there yet. same: already installed, identical. differs: there, but not ours.
    state: str
    # What install() did: copied, replaced (old one backed up), skipped.
    done: str = ""


def bundled_dir() -> Path:
    """The skills folder Headroom ships: inside the package when installed, the repository's when
    run from a checkout."""
    packaged = Path(__file__).resolve().parent / "_skills"
    if packaged.is_dir():
        return packaged
    checkout = Path(__file__).resolve().parents[2] / "skills"
    if checkout.is_dir():
        return checkout
    raise SkillsError("the skills are missing from this Headroom install. Install Headroom again.")


def default_dest() -> Path:
    """Where Claude Code looks for skills: `CLAUDE_CONFIG_DIR` moves Claude Code's folder, as the
    reader assumes too (an empty value counts as unset)."""
    from headroom import platform

    base = os.environ.get("CLAUDE_CONFIG_DIR")
    return (Path(base).expanduser() if base else platform.claude_dir()) / "skills"


def _names(source: Path) -> list[str]:
    return sorted(p.name for p in source.iterdir() if p.is_dir() and (p / SKILL_FILE).is_file())


def _same(a: Path, b: Path) -> bool:
    cmp = filecmp.dircmp(a, b)
    if cmp.left_only or cmp.right_only or cmp.funny_files:
        return False
    _, mismatch, errors = filecmp.cmpfiles(a, b, cmp.common_files, shallow=False)
    return not mismatch and not errors and all(_same(a / d, b / d) for d in cmp.common_dirs)


def plan(dest: Path | None = None, source: Path | None = None) -> list[Item]:
    """What installing would do, changing nothing."""
    source, dest = source or bundled_dir(), dest or default_dest()
    if (dest.exists() or dest.is_symlink()) and not dest.is_dir():
        raise SkillsError(f"{dest} is not a folder, so no skill can go there. Move it away, then try again.")
    out = []
    try:
        for name in _names(source):
            target = dest / name
            if not target.exists() and not target.is_symlink():
                out.append(Item(name, "new"))
            elif not target.is_dir():
                # A file, or a link to nothing or to a file: something of the user's is in the way.
                # Never "new" (copying would fail); left alone unless forced, then backed up.
                out.append(Item(name, "differs"))
            else:
                out.append(Item(name, "same" if _same(source / name, target) else "differs"))
    except OSError as error:
        raise SkillsError(f"could not read {dest}: {error}") from error
    return out


def install(dest: Path | None = None, source: Path | None = None, force: bool = False, now: datetime | None = None) -> list[Item]:
    """Copy the skills in. Never deletes: a replaced skill is moved under `dest/.headroom-backup/`."""
    source, dest = source or bundled_dir(), dest or default_dest()
    stamp = (now or datetime.now(UTC)).strftime("%Y%m%d-%H%M%S")
    out = []
    try:
        dest.mkdir(parents=True, exist_ok=True)
        for item in plan(dest, source):
            target = dest / item.name
            if item.state == "new":
                shutil.copytree(source / item.name, target)
                out.append(Item(item.name, item.state, "copied"))
            elif item.state == "differs" and force:
                backup = dest / BACKUP_DIR / f"{item.name}-{stamp}"
                backup.parent.mkdir(parents=True, exist_ok=True)
                shutil.move(str(target), str(backup))
                shutil.copytree(source / item.name, target)
                out.append(Item(item.name, item.state, "replaced"))
            else:
                out.append(Item(item.name, item.state, "skipped"))
    except OSError as error:
        raise SkillsError(f"could not write to {dest}: {error}") from error
    return out
