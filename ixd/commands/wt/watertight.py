"""Count whether a production DSL's outputs are watertight, the check `wt done` runs."""

from pathlib import Path
from typing import Annotated

from ... import watertight as check
from ... import worktree
from ...registry import CliOption, cli_command


@cli_command
def watertight(
    worktree_name: Annotated[str, CliOption(positional=True)] = "",
    file: Annotated[list[str], CliOption(multiple=True)] = (),
    checkout: str = "",
) -> int:
    """Build each output of the changed production DSLs headless and refuse any that is not a closed solid.

    The same gate ``wt done`` runs right after the diagnostics, duplicate-block and reuse checks and
    before the build: the film's meshes are closed solids, so a ``.dsl`` the ticket adds or edits
    under ``assets/`` or ``dsl/`` of the cromwell_movie repository (its worktree, or the ticket's
    cromwell_movie worktree when this is the Ixdar one, and the other way round) must have no
    output with a boundary edge or a non-manifold edge. Ixdar's own DSLs, fixtures and demos are
    not production and are not checked.

    The outputs are the statements named ``out_<material>``, the geometry each ``export_mesh``
    writes and a ``final`` that does not just pass an ``out_`` on; a file with none has its last
    statement. Each is built with ``ixdar-cli mesh-dsl --node`` in a ``mesh-viewer`` scene and
    counted by ``ixdar-cli mesh-topology``; no second counter exists. The scene runs in the
    ticket's Ixdar worktree when it has one, else in ``Ixdar/.claude/worktrees/.watertight``, a
    detached checkout of Ixdar's master that ixd creates, builds and keeps.

    An output is exempt only when its DSL marks it open and says why, in a comment on the output's
    line or on the comment line directly above it::

        out_flag = transform_geometry(geometry=sheet.geometry)  # open: a flag is one sheet by design

    For an ``export_mesh`` the marker may sit on the export line or on the exported node's line.
    ``# open`` or ``# open:`` with no reason, or one word, is refused. The output lists every
    exemption with its reason. Refusal names the file, the line, the node and the counts.

    :param worktree_name: worktree path or bare name whose changed DSLs are checked, defaulting to the one holding the current directory
    :param file: a ``.dsl`` file to check instead of the worktree's changed ones, whether or not it is production (repeatable)
    :param checkout: the Ixdar checkout to run the scene in instead of the ticket's worktree or the master slot
    """
    if not file:
        path, branch, _ = worktree.resolve_worktree(worktree_name)
        check.require_watertight(path, branch)
        return 0
    host = (Path(checkout).resolve(), False) if checkout else (check.slot_path(), True)
    findings = check.check_files([Path(name).resolve() for name in file], host)
    text, refused = check.summary(findings)
    print(text)
    for finding in refused:
        print(f"  {finding.describe()}")
    return 1 if refused else 0
