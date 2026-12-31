"""Replay a worktree's proposed change onto the current main branch."""

from typing import Annotated

from ... import worktree
from ...registry import CliOption, cli_command


@cli_command
def sync(
    worktree_name: Annotated[str, CliOption(positional=True)] = "",
    base: str = "",
    carry_base: bool = False,
    build_host: str = "",
) -> int:
    """Rebase local commits onto the current base and keep loose edits uncommitted.

    Only loose edits are parked temporarily. If a conflict stops the rebase, resolve the listed
    files and run `continue`, or run `abort` to restore the previous state.

    A worktree stacked with ``wt new --base`` replays onto its base branch instead. Afterwards the
    tree is compiled and Maven's classes are copied over the IDE's ``target-ide/``, so F5 never runs
    classes or registries older than the source; a failed build leaves the sync in place and exits 1.

    :param worktree_name: worktree path or bare name, defaulting to the one holding the current directory
    :param base: stack this worktree on that worktree branch from now on (only its own change moves), or the main branch to unstack it
    :param build_host: SSH host or local for Ixdar compilation
    :param carry_base: unstack onto the main branch with the base's commits in this change, base left as it was; an aborted run stays unstacked
    """
    path, branch, main_branch = worktree.resolve_worktree(worktree_name)
    if carry_base:
        if base:
            raise SystemExit("--carry-base always moves onto the main branch; drop --base")
        if not worktree.stack_fork_of(path, branch):
            raise SystemExit(f"{branch} is not stacked, so it has no base to carry")
        for key in (worktree.BASE_KEY, worktree.FORK_KEY):
            worktree.git(path, "config", "--unset", f"branch.{branch}.{key}", check=False)
        main_branch = worktree.main_branch_of(path)
    if base:
        base = base.strip().lower()
        if base == branch or not worktree.git(
            path, "rev-parse", "--verify", "--quiet", f"refs/heads/{base}", check=False
        ):
            raise SystemExit(f"{base!r} is not another existing branch")
        fork = worktree.stack_fork_of(path, branch) or worktree.git(path, "merge-base", branch, main_branch)
        worktree.git(path, "config", f"branch.{branch}.{worktree.FORK_KEY}", fork)
        if base == worktree.main_branch_of(path):
            # Unstacked: the fork stays, so only this change moves, exactly as after a base lands.
            worktree.git(path, "config", "--unset", f"branch.{branch}.{worktree.BASE_KEY}", check=False)
        else:
            worktree.git(path, "config", f"branch.{branch}.{worktree.BASE_KEY}", base)
        main_branch = base
    worktree.sync(path, branch, main_branch)
    return 0 if worktree.rebuild_for_ide(path, build_host) else 1
