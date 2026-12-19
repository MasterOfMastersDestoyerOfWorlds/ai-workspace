"""Move existing ticket groups into the shared worktree layout."""

import json
from typing import Annotated

from ... import migration, paths
from ...registry import CliOption, cli_command


@cli_command
def migrate(
    ticket: Annotated[str, CliOption(positional=True)] = "",
    dry_run: bool = False,
    all: bool = False,
    exclude: Annotated[list[str], CliOption(multiple=True)] = (),
) -> int:
    """Move registered legacy worktrees to .ixd/worktrees, grouped by name.

    Keeps compatibility links for existing environments. Saves snapshots and verifies
    Git state and changed files. Stops on failure and attempts to reverse that group.
    Reports go under reports/migrations. Close programs using the folders first.

    :param ticket: one worktree name across all repositories
    :param dry_run: check paths and Git metadata without moving anything
    :param all: migrate all remaining registered legacy worktrees
    :param exclude: skip a worktree group currently in use, repeatable
    """
    if ((all or exclude) and ticket) or not (ticket or all or dry_run):
        raise SystemExit("Choose a ticket, --all or --dry-run")
    names = json.loads(paths.MANIFEST.read_text(encoding="utf-8"))
    roots = [paths.WORKSPACE_ROOT]
    roots.extend(
        paths.repo_path(name).resolve() for name in names if (paths.repo_path(name) / ".git").is_dir()
    )
    return migration.run(roots, ticket.lower(), dry_run, paths.WORKSPACE_ROOT / "reports/migrations", exclude)
