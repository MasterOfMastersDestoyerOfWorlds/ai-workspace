"""Run the launch gate of `wt done` alone."""

from pathlib import Path
from typing import Annotated

from ... import launch_check as gate
from ... import watertight, worktree
from ...registry import CliOption, cli_command


@cli_command(name="launch-check")
def launch_check(
    worktree_name: Annotated[str, CliOption(positional=True)] = "",
    entry: str = "",
    since: str = "",
    ticket: str = "",
) -> int:
    """Run the ticket's launch entry once with the changed-method probe and refuse unless it shows the change.

    The gate ``wt done`` runs after the build, alone; it never marks the ticket, and needs a built
    worktree. The run must enter every method the diff changes under ``src/main/java`` (unless the
    definition of done says ``Launch does not run <Class.method>: <reason>``), open a changed
    ``.dsl`` when no method changed, and load the ``-Dixdar.model`` it sets. The screenshot is
    ``tmp/<branch>-launch.png``, the verdict ``tmp/<branch>-launch-check.txt``, the probe's rows
    ``tmp/<branch>-probe.tsv``; the rules are in ``ixd/launch_check.py``. A film worktree's entry
    runs through Ixdar's ixdar-cli, in the Ixdar worktree of its name or the master slot.

    :param worktree_name: worktree path or bare name, defaulting to the one holding the current directory
    :param entry: the launch entry to run, by exact name, instead of the one named after the ticket
    :param since: read the change against this commit instead of the branch's base; with it the directory may be a detached copy, such as a scratch reproduction
    :param ticket: the ticket whose definition of done applies, when the branch does not name it
    """
    if since:
        path = Path(worktree_name or ".").resolve()
        branch, base = (ticket or path.name).lower(), since
    else:
        path, branch, base = worktree.resolve_worktree(worktree_name)
    record = worktree.ticket_for(ticket or branch) or {}
    chosen = worktree.entry_for_ticket(path, branch)
    if entry:
        chosen = next((one for one in worktree.launch_entries(path) if one.get("name") == entry), None)
    if chosen is None:
        raise SystemExit(
            f"no launch entry {entry or branch.upper() + ': ...'} in {path / '.vscode' / 'launch.json'}"
        )
    places = list(dict.fromkeys([path, *worktree.ticket_worktrees(branch)]))
    if (path / "pom.xml").exists():
        lines = gate.check(path, branch, chosen, record, base, places)
    else:
        with watertight.ixdar_cli_project(path, branch) as (project, _):
            lines = gate.check(path, branch, chosen, record, base, places, project=project)
    for line in lines:
        print(line)
    print(f"== launch check passed; verdict in tmp/{branch}-launch-check.txt")
    return 0
