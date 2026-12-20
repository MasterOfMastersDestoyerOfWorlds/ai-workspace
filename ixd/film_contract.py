"""The film part contract: what a cromwell_movie ticket must leave for the user to review.

cromwell_movie has no ``pom.xml``, so ``wt done`` used to gate its tickets on a non-empty ``tmp/`` and
watertightness. PARTS.md says what a part is; this module enforces it, from the ticket's worktree of
cromwell_movie (the ticket's own, whichever repository ``wt done`` was started in).

For every part folder the change adds or touches (found by its id anywhere under ``assets/``, as
``ixd/asset_paths.py`` does, e.g. ``assets/westminster/abbey/<part>/``):

* ``source.glb`` and ``part.json`` exist, and ``labels.json`` when
  ``part.json`` lists labels;
* ``part.json`` has ``id``, ``source``, ``dsl`` and ``used_by``, and the ``dsl`` file exists;
* ``tmp/<part>/preview.png`` is newer than ``source.glb`` and shows three views (width at least 2.5 times the
  height), else three ``preview*.png`` files sit beside it;
* a ``trellis`` part keeps its concept with the preview and its prompt beside the mesh;
* every reference the change adds under a ``refs/`` or ``reference/`` folder has a ``SOURCES.md`` row
  (file, a URL, author, year, licence) in that folder or the ``assets/`` folder above it.

A ticket that edits a DSL and no part is exempt from those, but every ticket that changes film files
needs a launch entry named ``<ID>: ...`` in some worktree of its repositories whose
``-Dixdar.model`` (or ``args``) names a ``.dsl`` file that exists.
"""

import json
import re
import struct
from pathlib import Path

from . import asset_paths, checkout_guard, worktree

FILM_REPO = "cromwell_movie"
PARTS_FOLDER = ("assets", "parts")
REQUIRED_FILES = ("source.glb", "part.json")
REQUIRED_FIELDS = ("id", "source", "dsl", "used_by")
REFERENCE_FOLDERS = ("refs", "reference")
SOURCES_FILE = "SOURCES.md"
MIN_SOURCES_CELLS = 5
THREE_VIEWS_RATIO = 2.5
PNG_SIGNATURE = b"\x89PNG\r\n\x1a\n"
MODEL_PROPERTY = re.compile(r"-Dixdar\.model=(\S+)")
WORKSPACE_VARIABLE = "${workspaceFolder}"


def film_worktrees(branch):
    """The ticket's cromwell_movie worktrees: the one named for the branch, when it exists.

    :param branch: the worktree and branch name, such as ``dsl-70``
    :return: worktree directories
    """
    candidate = worktree.worktree_slot(worktree.CODE_ROOT / FILM_REPO, branch)
    return [candidate] if (candidate / ".git").exists() else []


def changed_files(root):
    """The files a worktree adds or edits, relative to it, forward slashes.

    :param root: a worktree directory
    :return: (relative path, added) pairs, where added is True for an untracked or newly added file
    """
    return [
        (name, code == "??" or "A" in code)
        for code, name in checkout_guard.status_entries(root)
        if "D" not in code and (root / name).is_file()
    ]


def png_size(path):
    """The (width, height) of a PNG file read from its header, or None when it is not a PNG.

    :param path: the file
    :return: the size in pixels
    """
    with open(path, "rb") as stream:
        head = stream.read(24)
    if not head.startswith(PNG_SIGNATURE) or len(head) < 24:
        return None
    return struct.unpack(">II", head[16:24])


def touched_parts(root):
    """The ids of the part folders the change adds or edits a file in, sorted.

    :param root: the film worktree
    :return: part ids, found anywhere under ``assets/`` as ``asset_paths`` finds them
    """
    found = asset_paths.part_folders(root)
    return sorted(
        {part for name, _ in changed_files(root) if (part := asset_paths.part_of(root, name, found))}
    )


def part_problems(root, name):
    """Every rule the part folder of the part with id ``name`` breaks.

    :param root: the film worktree
    :param name: the part's id, the part folder's name
    :return: sentences each naming the file and the rule; empty for a sound part
    """
    folder = asset_paths.part_dir(name, root)
    shown = folder.relative_to(root).as_posix()
    problems = [f"{shown}/{file} is missing" for file in REQUIRED_FILES if not (folder / file).is_file()]
    info = {}
    if (folder / "part.json").is_file():
        try:
            info = json.loads((folder / "part.json").read_text(encoding="utf-8"))
        except ValueError as error:
            problems.append(f"{shown}/part.json is not JSON: {error}")
    for field in REQUIRED_FIELDS:
        if info and field not in info:
            problems.append(f"{shown}/part.json has no `{field}` (PARTS.md layout)")
    if info.get("dsl") and not (root / info["dsl"]).is_file():
        problems.append(f"{shown}/part.json names dsl {info['dsl']}, which does not exist in the worktree")
    if info.get("labels") and not (folder / "labels.json").is_file():
        problems.append(f"{shown}/labels.json is missing, and part.json lists {len(info['labels'])} label(s)")
    evidence = root / "tmp" / name
    preview, source = evidence / "preview.png", folder / "source.glb"
    if not preview.is_file():
        problems.append(f"tmp/{name}/preview.png is missing: render three views under ignored tmp/")
    if preview.is_file() and source.is_file() and preview.stat().st_mtime < source.stat().st_mtime:
        problems.append(f"tmp/{name}/preview.png is older than source.glb: render it again from the new mesh")
    if preview.is_file():
        size = png_size(preview)
        siblings = (
            [
                p
                for p in evidence.glob("preview*.png")
                if png_size(p) and p.stat().st_mtime >= source.stat().st_mtime
            ]
            if source.is_file()
            else []
        )
        if not size:
            problems.append(f"tmp/{name}/preview.png has no valid PNG header")
        elif size[0] < THREE_VIEWS_RATIO * size[1] and len(siblings) < 3:
            problems.append(
                f"tmp/{name}/preview.png is {size[0]}x{size[1]}: it must show three views side by side "
                f"(width at least {THREE_VIEWS_RATIO} times the height), or be three preview*.png files"
            )
    if info.get("source") == "trellis":
        if not (folder / "prompt.txt").is_file():
            problems.append(f"{shown}/prompt.txt is missing")
        if not (evidence / "concept.png").is_file():
            problems.append(f"tmp/{name}/concept.png is missing")
    return problems


def source_rows(folder, stop):
    """The SOURCES.md rows of a folder and the folders above it, up to ``stop``.

    :param folder: where a reference file sits
    :param stop: the folder the search ends at, such as ``assets/``
    :return: the table rows, each a list of non-empty cells
    """
    rows = []
    current = folder
    while True:
        sheet = current / SOURCES_FILE
        if sheet.is_file():
            for line in sheet.read_text(encoding="utf-8", errors="replace").splitlines():
                if line.count("|") >= MIN_SOURCES_CELLS:
                    rows.append((line, [cell.strip() for cell in line.strip().strip("|").split("|")]))
        if current == stop or current == current.parent:
            return rows
        current = current.parent


def reference_problems(root, added):
    """Every reference file the change adds that has no sourced row in a ``SOURCES.md``.

    :param root: the film worktree
    :param added: relative paths of the files the change adds
    :return: sentences naming each file and what its row lacks
    """
    problems = []
    for name in added:
        parts = name.split("/")
        if parts[-1] == SOURCES_FILE or not any(folder in parts[:-1] for folder in REFERENCE_FOLDERS):
            continue
        rows = source_rows((root / name).parent, root / PARTS_FOLDER[0])
        mine = [line for line, cells in rows if parts[-1] in line and all(cells[:MIN_SOURCES_CELLS])]
        if not any("http" in line for line in mine):
            problems.append(
                f"{name} has no {SOURCES_FILE} row with its file name, URL, author, year and licence "
                f"(in its folder or above it under assets/)"
            )
    return problems


def model_file(entry, base):
    """The ``.dsl`` file a launch entry opens, from ``-Dixdar.model`` or ``args``.

    :param entry: a launch.json configuration
    :param base: the worktree the launch.json sits in
    :return: the path, or None when the entry names no ``.dsl``
    """
    found = MODEL_PROPERTY.search(str(entry.get("vmArgs", "")))
    text = found.group(1) if found else str(entry.get("args", ""))
    if not text.lower().endswith(".dsl"):
        return None
    candidate = Path(text.replace(WORKSPACE_VARIABLE, str(base)))
    if candidate.is_absolute():
        return candidate
    working = str(entry.get("cwd", "")).replace(WORKSPACE_VARIABLE, str(base))
    return Path(working or base) / candidate


def launch_problems(branch, places):
    """What is wrong with the ticket's launch entry across every worktree it has.

    :param branch: the ticket's branch, whose upper-cased name starts the entry
    :param places: every worktree of the ticket
    :return: sentences; empty when some worktree has an ``<ID>: ...`` entry opening a ``.dsl`` that exists
    """
    seen = []
    for place in places:
        try:
            entries = worktree.launch_entries(place)
        except SystemExit:
            continue
        entry = worktree.entry_for_ticket(place, branch)
        if entry is None:
            continue
        opened = model_file(entry, place)
        if opened is not None and opened.is_file():
            return []
        seen.append(f"{entry.get('name')} in {place} opens {opened or 'no .dsl file'}")
    wanted = f"{branch.upper()}: <scene>"
    if seen:
        return [f"the launch entry does not open a .dsl that exists: {'; '.join(seen)}"]
    return [
        f"no .vscode/launch.json entry named `{wanted}` in any worktree of {branch} ("
        f"{', '.join(str(place) for place in places) or 'none found'}); add one with "
        f"`ixd wt launch-add {branch} --scene <id> --property ixdar.model=<the .dsl>` so the user can press F5"
    ]


def contract_problems(branch, ixdar_places):
    """Every contract break of a ticket's cromwell_movie work.

    :param branch: the ticket's branch
    :param ixdar_places: the ticket's other worktrees (the Ixdar one, where launch entries usually live)
    :return: (the film worktree or None, the problems)
    """
    roots = film_worktrees(branch)
    if not roots:
        return None, []
    root = roots[0]
    changed = changed_files(root)
    if not changed:
        return root, []
    parts = touched_parts(root)
    problems = [problem for part in parts for problem in part_problems(root, part)]
    problems += reference_problems(root, [name for name, added in changed if added])
    problems += launch_problems(branch, list(dict.fromkeys([root, *ixdar_places])))
    return root, problems


def require_film_contract(path, branch):
    """The ``wt done`` gate: the ticket's cromwell_movie work meets the part contract.

    :param path: the worktree ``wt done`` runs in
    :param branch: its branch
    """
    others = [other for other in worktree.ticket_worktrees(branch) if other != path]
    ixdar = worktree.worktree_slot(worktree.CODE_ROOT / "Ixdar", branch)
    if (ixdar / ".git").exists() and ixdar not in others:
        others.append(ixdar)
    root, problems = contract_problems(branch, [path, *others])
    if root is None:
        print(f"== film contract: no {FILM_REPO} worktree for {branch}, nothing to check")
        return
    if not problems:
        print(
            f"== film contract: {root.name} meets the part contract (files, part.json, preview, refs, launch entry)"
        )
        return
    raise SystemExit(
        f"{len(problems)} film part contract break(s) in {root}; nothing marked (PARTS.md).\n"
        + "\n".join(f"  {problem}" for problem in problems)
    )
