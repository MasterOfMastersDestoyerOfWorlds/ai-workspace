"""Where the user's repositories live on this machine.

Every tool and hook in this repo reaches the other repositories (Ixdar, ixdar-tickets, autofix,
obsidian) through ``repo_home()`` instead of a literal path, so one checkout of ai-workspace works
on every machine and operating system.

Resolution order:

1. ``REPO_HOME`` environment variable, when set and non-empty (``setup`` writes it).
2. The directory containing the ai-workspace main checkout. The repositories are siblings, which
   ``.claude/settings.json`` already assumes through its ``../Ixdar`` style directory entries.
"""

import os
from pathlib import Path

REPO_HOME_VARIABLE = "REPO_HOME"

WORKSPACE_ROOT = Path(__file__).resolve().parent.parent

MANIFEST = WORKSPACE_ROOT / "repos.json"

WORKTREE_DIRS = (Path(".claude/worktrees"), Path(".ixd/worktrees"))


def worktree_slot(repository, name):
    """Keep existing slots in place regardless of the preference for new ones."""
    slots = [repository / folder / name for folder in WORKTREE_DIRS]
    for slot in reversed(slots):
        if (slot / ".git").is_file():
            return slot
    for slot in slots:
        if slot.exists():
            return slot
    layout = os.environ.get("IXD_WORKTREE_LAYOUT", "ixd")
    if layout not in ("legacy", "ixd"):
        raise SystemExit("IXD_WORKTREE_LAYOUT must be legacy or ixd")
    return slots[1 if layout == "ixd" else 0]


def repo_home():
    """The directory that holds every repository, as an absolute path."""
    configured = os.environ.get(REPO_HOME_VARIABLE, "").strip()
    if configured:
        return Path(os.path.expanduser(configured)).resolve()
    return main_workspace().parent


def main_workspace():
    """The ai-workspace main checkout, also when this code runs from one of its worktrees."""
    folder = WORKSPACE_ROOT.parent
    in_worktree = any(folder.parts[-2:] == slot.parts for slot in WORKTREE_DIRS)
    return folder.parent.parent if in_worktree else WORKSPACE_ROOT


def repo_path(name):
    """The checkout of one repository by its manifest name, whether or not it exists yet."""
    return repo_home() / name
