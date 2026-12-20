"""Count whether a production DSL's outputs are watertight and wound outward, the check `wt done` runs."""

import subprocess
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
    """Build each output of the changed DSLs headless; refuse one that is open or wound inward, naming the node.

    The same gate ``wt done`` runs: every output (``out_<material>``, ``final``, each ``export_mesh``)
    of a ``.dsl`` the ticket changes under cromwell_movie's ``assets/`` or ``dsl/`` is counted by
    ``ixdar-cli mesh-topology`` and must have no boundary or non-manifold edge. An output is exempt
    when its DSL line, or the comment line above, says ``# open: <reason>``. The scene runs in the
    ticket's Ixdar worktree, else in a kept master checkout ``Ixdar/.ixd/worktrees/.watertight``.
    All outputs, including bundled Ixdar DSLs, must have consistent winding, no inward shells
    and no folds through their own shell. A new mirror may not hide a fault. No exemption applies.
    ``ixdar-cli mesh-dsl-winding`` names the first node that caused the fault.

    :param worktree_name: worktree path or bare name whose changed DSLs are checked, defaulting to the one holding the current directory
    :param file: a ``.dsl`` file to check instead of the worktree's changed ones, whether or not it is production (repeatable)
    :param checkout: the Ixdar checkout to run the scene in instead of the ticket's worktree or the master slot
    """
    if not file:
        path, branch, _ = worktree.resolve_worktree(worktree_name)
        check.require_watertight(path, branch)
        return 0
    host = (Path(checkout).resolve(), False) if checkout else (check.slot_path(), True)
    files = [Path(name).resolve() for name in file]
    roots = [
        Path(
            subprocess.run(
                ["git", "-C", str(one.parent), "rev-parse", "--show-toplevel"], capture_output=True, text=True
            ).stdout.strip()
            or one.parent
        )
        for one in files
    ]
    findings = check.check_files(files, host, check.change_mirrors(list(zip(roots, files))))
    text, refused = check.summary(findings)
    print(text)
    for finding in refused:
        print(f"  {finding.describe()}")
    return 1 if refused else 0
