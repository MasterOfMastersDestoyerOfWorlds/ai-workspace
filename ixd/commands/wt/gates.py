"""Run the review gates of `wt done` alone, changing nothing."""

from typing import Annotated

from ... import review_gates, worktree
from ...registry import CliOption, cli_command


@cli_command
def gates(worktree_name: Annotated[str, CliOption(positional=True)] = "", skip_build: bool = False) -> int:
    """Run the deterministic review gates of ``wt done`` on a worktree, without syncing, building or marking it.

    In order: the ``expect:`` acceptance sheet (definition of done or ``dsl/plans/<object>.md``)
    against each output's ``mesh-topology``, the film part contract (``part.json``, a ``preview.png``
    newer than ``source.glb``, Trellis concept and prompt, ``SOURCES.md``, a ``<ID>: ...`` launch
    entry), the reference comparison, no render in a main checkout, and the film site's models row.
    Each refuses with the file and the rule. Shows what ``wt done`` will say without moving a
    worktree already in REVIEW.

    :param worktree_name: worktree path or bare name, defaulting to the one holding the current directory
    :param skip_build: do not build the outputs headless; the acceptance sheet is then not read
    """
    path, branch, _ = worktree.resolve_worktree(worktree_name)
    review_gates.require_review_gates(path, branch, [] if skip_build else None)
    return 0
