"""Run the review gates of `wt done` alone, changing nothing."""

from typing import Annotated

from ... import review_gates, worktree
from ...registry import CliOption, cli_command


@cli_command
def gates(worktree_name: Annotated[str, CliOption(positional=True)] = "", skip_build: bool = False) -> int:
    """Run the deterministic review gates of ``wt done`` on a worktree, without syncing, building or marking it.

    The gates ``wt done`` runs for a film ticket after the watertight count, in this order: the
    acceptance sheet (``expect:`` lines of the definition of done or ``dsl/plans/<object>.md``, read
    against the ``mesh-topology`` of each output just built), the film part contract (the part's
    files, ``part.json``, a three-view ``preview.png`` newer than ``source.glb``, Trellis concept and
    prompt, ``SOURCES.md`` rows for added references, a launch entry named ``<ID>: ...`` that opens
    an existing ``.dsl``), the reference comparison (``ixd compare``), the main-checkout guard (no
    render or export that appeared in the main Ixdar or cromwell_movie checkout since the oldest open
    worktree began) and the film site's models row. Each refuses with the file and the rule. Use it
    to see what ``wt done`` will say without moving a worktree that is already in REVIEW.

    :param worktree_name: worktree path or bare name, defaulting to the one holding the current directory
    :param skip_build: do not build the outputs headless; the acceptance sheet is then not read
    """
    path, branch, _ = worktree.resolve_worktree(worktree_name)
    review_gates.require_review_gates(path, branch, [] if skip_build else None)
    return 0
