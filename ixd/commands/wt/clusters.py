"""List a worktree's hunks grouped by edit pattern."""

from typing import Annotated

from ... import clusters as engine
from ... import worktree
from ...registry import CliOption, cli_command


@cli_command
def clusters(
    worktree_name: Annotated[str, CliOption(positional=True)] = "",
    every_hunk: bool = False,
    commit: str = "",
    repo: str = "Ixdar",
) -> int:
    """List the change's hunks grouped by the edit they make, with the rest as unclustered.

    The diff is the one ``ixd review`` reads, without the mechanical hunks ``stage-moves`` stages.
    Hunks join at the first level that matches: identical lines, the same token rewrite with
    differing names and literals abstracted, or the same syntax-tree edit (ast-grep, for Java,
    Python, JavaScript and TypeScript). Each cluster prints its number (what ``stage-cluster``
    takes), level, counts, pattern, files and one representative hunk; the unclustered hunks, the
    ones to read, follow as ``path:line``. Nothing is staged or changed.

    :param worktree_name: worktree path or bare name, defaulting to the one holding the current directory
    :param every_hunk: print every hunk of each cluster, not just one
    :param commit: cluster this commit's diff against its parent instead of a worktree (read only)
    :param repo: repository under REPO_HOME holding ``--commit``
    """
    if commit:
        path = worktree.CODE_ROOT / repo
        result, _ = engine.of_commit(path, commit)
        label = f"{repo} {commit}"
    else:
        path, branch, base = worktree.resolve_worktree(worktree_name)
        result, _ = engine.of_worktree(path, base)
        label = f"{branch} against {base}"
    print("\n".join(engine.report(result, label, show_hunks=every_hunk)))
    return 0
