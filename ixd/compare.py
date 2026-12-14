"""Reference beside render: the picture the user looks at first when a film part comes back.

Most of the user's review feedback on film parts is "it does not look like the reference". This does
not judge the match; it makes the missing comparison impossible to skip.

* ``references`` collects what a film ticket was built from: the images named on ``references:`` lines
  of its definition of done (``references: assets/refs/willow.jpg, assets/refs/tree.png``), a
  ticket's own ``references`` list, every file the change adds under a ``refs/`` or ``reference/``
  folder, and the ``concept.png`` of a Trellis part (the Krea image Trellis made the mesh from). A
  film ticket with no honest reference says so on a line ``references: none <reason>``.
* ``compose`` (``ixd compare <ticket>``) writes ``tmp/<ID>-compare-<n>.png`` in the ticket's
  cromwell_movie worktree: the reference on the left, the part's ``preview.png`` (three views) on the
  right at the same height, each captioned with its file name. No pose matching is attempted.
* ``require_compare`` is the ``wt done`` gate: the ticket lists a reference (or ``none`` with a
  reason) and ``tmp/`` holds a ``<ID>-compare-*.png`` newer than every ``source.glb`` the change
  touches. The review page shows those images, and ``concept.png`` beside its mesh, first
  (``ixd/commands/review/_top.py``).
"""

import re
from pathlib import Path

from . import asset_paths, film_contract, worktree

IMAGE_SUFFIXES = (".png", ".jpg", ".jpeg", ".webp")
REFERENCES_LINE = re.compile(r"^[\s>*+-]*`?references`?\s*:\s*(.+?)\s*$", re.IGNORECASE | re.MULTILINE)
NONE_REASON = re.compile(r"^none\b[\s:,-]*(.*)$", re.IGNORECASE)
CAPTION_HEIGHT = 28
PANEL_HEIGHT = 640
GAP = 12
BACKGROUND = (24, 24, 28)
TEXT = (230, 230, 230)


def film_root(branch):
    """The ticket's cromwell_movie worktree, or None."""
    found = film_contract.film_worktrees(branch)
    return found[0] if found else None


def declared(branch, root):
    """The references the ticket's text and record name.

    :param branch: the ticket's branch
    :param root: the film worktree, the base of relative paths
    :return: (existing image files, the reason when it says ``references: none``, unresolved entries)
    """
    ticket = worktree.ticket_for(branch) or {}
    entries = [str(item) for item in ticket.get("references") or []]
    reason = None
    for line in REFERENCES_LINE.finditer(ticket.get("definition-of-done", "")):
        none = NONE_REASON.match(line.group(1))
        if none:
            reason = none.group(1).strip() or "(no reason given)"
        else:
            entries += [part.strip().strip("`") for part in re.split(r"[;,]", line.group(1)) if part.strip()]
    files, unresolved = [], []
    for entry in entries:
        candidate = Path(entry)
        candidate = candidate if candidate.is_absolute() else root / candidate
        (files if candidate.is_file() and candidate.suffix.lower() in IMAGE_SUFFIXES else unresolved).append(
            candidate if candidate.is_file() else entry
        )
    return files, reason, unresolved


def added_references(root):
    """The image files the change adds under a ``refs/`` or ``reference/`` folder."""
    return [
        root / name
        for name, added in film_contract.changed_files(root)
        if added
        and name.lower().endswith(IMAGE_SUFFIXES)
        and any(folder in name.split("/")[:-1] for folder in film_contract.REFERENCE_FOLDERS)
    ]


def touched_parts(root):
    """The ids of the part folders the change touches, sorted (parts live anywhere under ``assets/``)."""
    return film_contract.touched_parts(root)


def concepts(root, parts):
    """The ``concept.png`` of each touched Trellis part, as (part, file) pairs."""
    found = asset_paths.part_folders(root)
    return [
        (part, asset_paths.part_dir(part, root, found) / "concept.png")
        for part in parts
        if (asset_paths.part_dir(part, root, found) / "concept.png").is_file()
    ]


def all_references(branch, root):
    """Every reference image of a ticket, in the order the comparison images number them.

    :param branch: the ticket's branch
    :param root: the film worktree
    :return: (image files, ``none`` reason or None, unresolved entries)
    """
    files, reason, unresolved = declared(branch, root)
    files += added_references(root)
    files += [concept for _, concept in concepts(root, touched_parts(root))]
    return list(dict.fromkeys(files)), reason, unresolved


def compare_images(root, ticket_id):
    """The comparison images in a worktree's ``tmp/``, oldest first."""
    return sorted(
        (root / "tmp").glob(f"{ticket_id.lower()}-compare-*.png"), key=lambda image: image.stat().st_mtime
    )


def panel(image_module, file, caption):
    """One captioned panel scaled to the panel height.

    :param image_module: ``PIL.Image``
    :param file: the image file
    :param caption: the text under the image
    :return: an RGB image
    """
    from PIL import ImageDraw

    source = image_module.open(file).convert("RGB")
    width = max(1, round(source.width * PANEL_HEIGHT / source.height))
    scaled = source.resize((width, PANEL_HEIGHT))
    canvas = image_module.new("RGB", (width, PANEL_HEIGHT + CAPTION_HEIGHT), BACKGROUND)
    canvas.paste(scaled, (0, 0))
    ImageDraw.Draw(canvas).text((6, PANEL_HEIGHT + 8), caption, fill=TEXT)
    return canvas


def compose(branch, part="", render=""):
    """Write ``tmp/<ID>-compare-<n>.png`` for each reference of the ticket.

    :param branch: the ticket's branch
    :param part: the part whose ``preview.png`` is the render; the first touched part when empty
    :param render: an image file to use as the render instead of a part's ``preview.png`` (a path in
        the worktree or absolute), for a ticket whose object is not a part folder under ``assets/``
    :return: the files written
    """
    try:
        from PIL import Image
    except ImportError:
        raise SystemExit(
            "ixd compare needs Pillow: run `uv tool install --editable . --reinstall` in ai-workspace "
            "(pyproject.toml now lists it)"
        )
    root = film_root(branch)
    if root is None:
        raise SystemExit(f"{branch} has no worktree in cromwell_movie, so there is no render to compare")
    parts = touched_parts(root)
    chosen = part or (parts[0] if parts else "")
    if render:
        preview = Path(render) if Path(render).is_absolute() else root / render
        if not preview.is_file():
            raise SystemExit(f"--render {render}: no such image in {root}")
    else:
        folder = asset_paths.part_dir(chosen, root)
        preview = folder / "preview.png"
        if not chosen or not preview.is_file():
            shown = folder.relative_to(root).as_posix() if chosen else "<part folder>"
            raise SystemExit(
                f"no render to put beside the reference: {shown}/preview.png is missing "
                f"(the part contract needs it; pass --part to name another part, or --render to "
                f"name an image)"
            )
    references, _, unresolved = all_references(branch, root)
    if unresolved:
        print(
            f"== compare: not images in the worktree (save them under assets/refs/): {', '.join(unresolved)}"
        )
    if not references:
        raise SystemExit(
            f"{branch} lists no reference: add `references: <image>, ...` to its definition of done "
            f"(images saved under assets/refs/), or `references: none <reason>` when there is none"
        )
    ticket_id = branch.upper()
    written = []
    (root / "tmp").mkdir(exist_ok=True)
    for number, reference in enumerate(references, 1):
        left = panel(Image, reference, f"reference: {reference.name}")
        right = panel(Image, preview, f"render: {preview.parent.name}/{preview.name}")
        sheet = Image.new("RGB", (left.width + GAP + right.width, left.height), BACKGROUND)
        sheet.paste(left, (0, 0))
        sheet.paste(right, (left.width + GAP, 0))
        target = root / "tmp" / f"{ticket_id}-compare-{number}.png"
        sheet.save(target)
        written.append(target)
    return written


def require_compare(path, branch):
    """The ``wt done`` gate: a film ticket shows its reference beside its render.

    :param path: the worktree ``wt done`` runs in
    :param branch: its branch
    """
    root = film_root(branch)
    if root is None or not film_contract.changed_files(root):
        print(f"== compare: no cromwell_movie change for {branch}, no reference comparison needed")
        return
    references, reason, unresolved = all_references(branch, root)
    ticket_id = branch.upper()
    if reason is not None and not references:
        print(f"== compare: {ticket_id} has no reference: {reason}")
        return
    if not references:
        raise SystemExit(
            f"{ticket_id} lists no reference and no `references: none <reason>` line in its definition of "
            f"done; nothing marked. Save the picture it is built from under assets/refs/, name it "
            f'(`generate_board.py update {ticket_id} --append-definition-of-done "references: assets/refs/<file>"`), '
            f"then run `ixd compare {branch}`."
            + (f"\n  not images in the worktree: {', '.join(unresolved)}" if unresolved else "")
        )
    sheets = compare_images(root, ticket_id)
    found = asset_paths.part_folders(root)
    sources = [
        (asset_paths.part_dir(part, root, found) / "source.glb").stat().st_mtime
        for part in touched_parts(root)
        if (asset_paths.part_dir(part, root, found) / "source.glb").is_file()
    ]
    newest = max(sources, default=0)
    fresh = [sheet for sheet in sheets if sheet.stat().st_mtime >= newest]
    if not fresh:
        raise SystemExit(
            f"{ticket_id} has {len(references)} reference(s) but "
            + (
                f"its {len(sheets)} comparison image(s) in {root / 'tmp'} are older than source.glb"
                if sheets
                else f"no tmp/{ticket_id}-compare-<n>.png in {root}"
            )
            + f"; nothing marked. Run `ixd compare {branch}` after the last change to the mesh."
        )
    print(
        f"== compare: {len(fresh)} comparison image(s) newer than source.glb: {', '.join(sheet.name for sheet in fresh)}"
    )
