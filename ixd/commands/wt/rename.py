"""Give an unticketed experiment its ticket number."""

import re
import subprocess
from typing import Annotated

from ... import migration, snapshots, worktree
from ...registry import CliOption, cli_command


@cli_command
def rename(
    source: Annotated[str, CliOption(positional=True)],
    ticket: Annotated[str, CliOption(positional=True)],
) -> int:
    """Move an unticketed checkout, its branch and its snapshots to a ticket number.

    Close programs using the checkout first. Refresh any path-dependent virtual
    environment after the move. Ignored files and local handoffs move with the folder.

    :param source: experiment name or absolute worktree path
    :param ticket: existing ticket for the same repository
    """
    path, old, _ = worktree.resolve_worktree(source)
    root = worktree.main_checkout_of(path)
    name = ticket.lower()
    if not re.fullmatch(r"[a-z][a-z0-9]*-[0-9]+", name):
        raise SystemExit("Expected a ticket ID")
    if path != root / migration.NEW / old or worktree.ticket_for(old):
        raise SystemExit("Expected an unticketed .ixd/worktrees checkout matching its branch")
    if root.name not in worktree.ticket_repos(worktree.ticket_for(name)):
        raise SystemExit(f"{ticket} does not name {root.name}")
    target = path.with_name(name)
    for folder in (migration.OLD, migration.NEW):
        slot = root / folder / name
        if slot.exists() or slot.is_symlink():
            raise SystemExit(f"Already exists: {slot}")
    refs = snapshots.REF_ROOT
    if worktree.git(root, "for-each-ref", f"refs/heads/{name}", f"{refs}/{name}"):
        raise SystemExit(f"Branch or snapshots already exist for {name}")
    updates = []
    for number, commit, *_ in snapshots.snapshot_refs(path, old):
        updates.extend([f"create {refs}/{name}/{number} {commit}", f"delete {refs}/{old}/{number} {commit}"])
    before = migration.state(path)
    worktree.git(root, "worktree", "move", str(path), str(target))
    renamed = False
    try:
        worktree.git(target, "branch", "-m", name)
        renamed = True
        if migration.state(target) != dict(before, branch=name):
            raise SystemExit("Unexpected change during move")
        if updates:
            subprocess.run(
                ["git", "-C", str(root), "update-ref", "--stdin"],
                input="\n".join(updates) + "\n",
                text=True,
                check=True,
            )
    except (SystemExit, RuntimeError, OSError, subprocess.CalledProcessError):
        if renamed:
            worktree.git(target, "branch", "-m", old)
        worktree.git(root, "worktree", "move", str(target), str(path))
        raise
    print(f"{old} -> {name} at {target}")
    return 0
