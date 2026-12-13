"""Put a film ticket's reference picture beside its render."""

from typing import Annotated

from ... import compare as comparison
from ...registry import CliOption, cli_command


@cli_command
def compare(ticket: Annotated[str, CliOption(positional=True)], part: str = "", render: str = "") -> int:
    """Write tmp/<ID>-compare-<n>.png for a film ticket: each reference on the left, the part's render on the right.

    The ticket's references are the images named on ``references:`` lines of its definition of done
    (``generate_board.py update ID --append-definition-of-done "references: assets/refs/a.jpg,
    assets/refs/b.png"``), every file its change adds under a ``refs/`` or ``reference/`` folder,
    and the ``concept.png`` of a Trellis part. The render is the part's ``preview.png`` (three
    views); the two are scaled to one height and captioned with their file names, one image per
    reference, in the ticket's cromwell_movie worktree. No pose matching is attempted: it puts the
    two pictures next to each other so the first look the user takes is already on the page.

    ``wt done`` refuses a film ticket with no reference (or ``references: none <reason>``) and no
    comparison image newer than ``source.glb``; ``ixd review`` shows these images first, with
    ``concept.png`` beside the mesh it produced. Needs Pillow (``uv tool install --editable .
    --reinstall`` after pulling).

    :param ticket: the ticket or worktree name, such as ``dsl-79``
    :param part: the part whose preview is the render, defaulting to the first part the change touches
    :param render: an image to use as the render instead of a part's ``preview.png``, for a whole object such as the Abbey whose parts live under ``assets/westminster/``; a path in the worktree or absolute
    """
    for image in comparison.compose(ticket.strip().lower(), part, render):
        print(f"== wrote {image}")
    return 0
