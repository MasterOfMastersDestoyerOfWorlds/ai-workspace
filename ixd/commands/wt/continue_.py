"""Finish a sync that stopped on conflicts."""

from typing import Annotated

from ... import worktree
from ...registry import CliOption, cli_command


@cli_command(name="continue")
def continue_sync(
    worktree_name: Annotated[str, CliOption(positional=True)] = "", build_host: str = ""
) -> int:
    """After the conflict markers are gone, finish the interrupted sync.

    Refuses while any tracked file outside tmp/ still holds a marker, and refuses when a file git
    listed as unmerged has vanished from the working tree. Like `sync`, it then compiles and
    refreshes the IDE's ``target-ide/``, exiting 1 when that build fails.

    :param worktree_name: worktree path or bare name, defaulting to the one holding the current directory
    :param build_host: SSH host or local for Ixdar compilation
    """
    path, branch, main_branch = worktree.resolve_worktree(worktree_name, allow_rebase=True)
    worktree.require_sync_in_progress(path, branch)
    worktree.continue_rebase(path, branch, main_branch)
    return 0 if worktree.rebuild_for_ide(path, build_host) else 1
