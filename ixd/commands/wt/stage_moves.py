"""Lay a worktree's change out for review: moves staged, code changes unstaged."""

from typing import Annotated

from ... import worktree
from ...registry import CliOption, cli_command


@cli_command
def stage_moves(worktree_name: Annotated[str, CliOption(positional=True)] = "") -> int:
    """Uncommit the change, stage its move hunks, and leave every code hunk unstaged for review.

    Puts the change back in the working tree (undoing ``wt commit``, never below the worktree's
    base) and stages the mechanical part: renames, hunks of only ``package``/``import`` lines naming
    a moved class, and Java files whose changes are only comments, blanks or such imports. ``git
    diff --cached`` then shows the mechanical part and ``git diff`` the code to read. A worktree
    stacked on this one cannot sync until this one is committed again or landed.

    :param worktree_name: worktree path or bare name, defaulting to the one holding the current directory
    """
    path, branch, main_branch = worktree.resolve_worktree(worktree_name)
    worktree.stage_moves(path, branch, main_branch)
    return 0
