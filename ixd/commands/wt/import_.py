"""Recreate the working state another machine exported."""

from typing import Annotated

from ... import transfer
from ...registry import CliOption, cli_command


@cli_command
def import_(
    folder: Annotated[str, CliOption(positional=True)],
    ticket: Annotated[list[str], CliOption(multiple=True)] = (),
    overwrite: bool = False,
    no_seed: bool = False,
    dry_run: bool = False,
) -> int:
    """Recreate an ``ixd wt export`` folder's worktrees, changes and files on this machine.

    A missing repository is cloned and a missing worktree is made, on the same commit with the same
    uncommitted changes, checked by tree id. A checkout that is here already takes the export's state
    when it is unchanged since a transfer, or clean and behind; a snapshot is kept first. One that
    changed on both machines is refused and left as it is, the rest still go in, and the exit code is
    1. A worktree landed or archived here is not brought back.

    Of two versions of an ignored file the newer stays, and a replaced one is moved to
    ``.ixd-replaced`` beside the repositories. Ignored files deleted on the other machine stay here.

    :param folder: the export folder
    :param ticket: bring only this worktree, also one that was landed or archived here, repeatable
    :param overwrite: take the export's version of a checkout that changed on both machines, after a snapshot of this one
    :param no_seed: skip creating the virtualenv of each new worktree
    :param dry_run: print what would happen to each checkout and change nothing
    """
    return transfer.import_export(folder, ticket, overwrite, not no_seed, dry_run)
