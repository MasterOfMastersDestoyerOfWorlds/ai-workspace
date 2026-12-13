"""Run the launch gate of `wt done` alone."""

from pathlib import Path
from typing import Annotated

from ... import launch_check as gate
from ... import worktree
from ...registry import CliOption, cli_command


@cli_command(name="launch-check")
def launch_check(
    worktree_name: Annotated[str, CliOption(positional=True)] = "",
    entry: str = "",
    since: str = "",
    ticket: str = "",
) -> int:
    """Run the ticket's launch entry once with the changed-method probe and refuse unless it shows the change.

    The gate ``wt done`` runs after the build, alone; it never marks the ticket. The worktree must
    be built (``mvn -q compile``), since the probe reads the compiled classes.

    Every method holding a line the diff adds or edits under a module's ``src/main/java`` is
    instrumented (``ixdar.automation.ChangedMethodProbe``, attached by ``ixdar-cli launch
    --probe-changes``, one call at each method's entry and nothing else), and the launch run must
    enter each one. A method no scene can run (a CLI route, a helper only tests call) is excused
    by a definition-of-done line ``Launch does not run <Class.method>: <reason>``, or ``<Class>``
    for a whole class, and the reason is printed with it; code under ``ixdar/automation/`` (the
    routes ixdar-cli drives) is excused by itself, never the engine code a route calls. A diff with no changed method must have
    the entry open a ``.dsl`` the change adds or edits, in any of the ticket's worktrees, or one
    that imports such a file. An entry that sets ``-Dixdar.model`` must run a scene that loads that
    model (``health`` reports the file it loaded), so a scene that ignores the property refuses.
    The screenshot is the run's own ``tmp/<branch>-launch.png``; the verdict, with every probed
    method, is written to ``tmp/<branch>-launch-check.txt`` and the probe's rows to
    ``tmp/<branch>-probe.tsv``.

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
    for line in gate.check(path, branch, chosen, record, base, places):
        print(line)
    print(f"== launch check passed; verdict in tmp/{branch}-launch-check.txt")
    return 0
