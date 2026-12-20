"""Pack every repository's working state into one folder for another machine."""

from typing import Annotated

from ... import transfer
from ...registry import CliOption, cli_command


@cli_command
def export(
    folder: Annotated[str, CliOption(positional=True)],
    ticket: Annotated[list[str], CliOption(multiple=True)] = (),
    repo: Annotated[list[str], CliOption(multiple=True)] = (),
    tmp: Annotated[str, CliOption(choices=transfer.TMP_CHOICES)] = transfer.TMP_ALL,
    skip: Annotated[list[str], CliOption(multiple=True)] = (),
    full: bool = False,
    dry_run: bool = False,
    exclude: Annotated[list[str], CliOption(multiple=True)] = (),
) -> int:
    """Pack the working state of every repository into a folder that ``ixd wt import`` unpacks elsewhere.

    Carries what a push does not: each worktree and main checkout with its uncommitted and new files,
    unpushed commits, local branches, archive tags, the git-ignored files (meshes, renders, ``tmp/``)
    and the outside folders ``transfer.json`` names. No file, index or branch here is changed;
    ``skipped.txt`` lists every ignored path left behind, such as build output. Exporting to the same
    folder again copies only new content. Stop agents first: later work is not in it. Snapshots and
    Claude transcripts are not carried. Exits 1 when a checkout could not go, such as mid-sync.

    :param folder: the folder to write, outside the repositories; an external disk or a synced folder works
    :param ticket: carry only this worktree, in every repository that has it, repeatable
    :param repo: carry only this repository, repeatable
    :param tmp: files under tmp/ to carry: all, evidence (notes, logs and pictures, no meshes or videos) or none
    :param skip: leave this behind too, a name at any depth or a path below the checkout such as tmp/armor_review, repeatable
    :param full: put the whole history in the bundles, for a machine that cannot clone from the remotes
    :param dry_run: print what each checkout would carry and write nothing
    :param exclude: leave this worktree and its branch here, such as one whose agent is still running, repeatable
    """
    return transfer.export(folder, ticket, repo, tmp, skip, full, dry_run, exclude)
