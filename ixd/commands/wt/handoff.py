"""Save a local worktree note independent of chat history."""

from datetime import datetime, timezone
from typing import Annotated

from ... import worktree
from ...registry import CliOption, cli_command


@cli_command
def handoff(worktree_name: Annotated[str, CliOption(positional=True)], note: str = "") -> int:
    """Save a dated handoff for wt status, or print the latest one.

    Notes stay in the linked checkout's ignored tmp/ixd-handoffs folder. They survive client changes
    on this machine and disappear with the checkout. Keep permanent decisions in the ticket.

    :param worktree_name: worktree path or bare ticket name
    :param note: progress, checks, evidence and remaining work, omitted to read
    """
    path, branch, _ = worktree.resolve_worktree(worktree_name)
    if note.strip():
        folder = worktree.handoff_folder(path)
        if not folder.resolve().is_relative_to(path) or not worktree.git(
            path, "check-ignore", "tmp/ixd-handoffs/note.md", check=False
        ):
            raise SystemExit("Handoffs require an ignored tmp/ixd-handoffs folder inside the worktree.")
        folder.mkdir(parents=True, exist_ok=True)
        stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S.%fZ")
        with (folder / f"{stamp}.md").open("x", encoding="utf-8") as stream:
            stream.write(
                f"# {branch} at {worktree.git(path, 'rev-parse', '--short', 'HEAD')}\n\n{note.strip()}\n"
            )
    latest = worktree.latest_handoff(path)
    if latest:
        print(latest.read_text(encoding="utf-8"))
    else:
        print("No local handoff yet.")
    return 0
