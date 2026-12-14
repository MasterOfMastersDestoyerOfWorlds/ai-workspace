"""Where a film part's files are under a cromwell_movie checkout's ``assets/``.

Ported once from cromwell_movie's ``tools/asset_paths.py`` (the same repository's own code, no
third-party source), which is the lookup the Blender scripts use: since DSL-152 a part folder lives
anywhere under ``assets/`` (``assets/westminster/abbey/arch_abbey_north/``), found by its id, and
the old flat ``assets/parts/<part>/`` still resolves for what has not moved. Every gate that needs a
part folder goes through here instead of spelling out ``assets/parts``.
"""

from pathlib import Path

# assets/ folders that hold pictures, never parts or objects
NOT_PARTS = {"refs", "renders", "cutouts", "comps", "concepts", "models"}
PART_FILES = ("part.json", "part.blend", "source.glb", "preview.png", "concept.png")
# a DSL part with several materials exports source_<material>.glb, and may have no other file yet
PART_GLOB = "source_*.glb"
FLAT_PARTS = ("assets", "parts")


def folders(root):
    """Every folder under ``root/assets`` that could hold parts, the picture folders left out.

    :param root: a cromwell_movie checkout or worktree
    :return: the folders, depth first, sorted
    """
    assets = Path(root) / "assets"
    if not assets.is_dir():
        return
    for top in sorted(assets.iterdir()):
        if top.is_dir() and top.name not in NOT_PARTS:
            yield top
            yield from (folder for folder in sorted(top.rglob("*")) if folder.is_dir())


def part_folders(root):
    """Every part folder under ``root/assets``, as ``{part id: folder}``.

    A part folder holds any of ``PART_FILES`` or a ``PART_GLOB`` file; its name is the part's id. Two
    folders with one id are an error, because a part is modelled once.

    :param root: a cromwell_movie checkout or worktree
    :return: the part folders by id
    """
    found = {}
    for folder in folders(root):
        if any((folder / name).exists() for name in PART_FILES) or any(folder.glob(PART_GLOB)):
            if folder.name in found:
                raise SystemExit(f"part {folder.name!r} is in two places: {found[folder.name]} and {folder}")
            found[folder.name] = folder
    return found


def part_dir(part, root, found=None):
    """The folder of the part with this id, or ``assets/parts/<part>`` when it is nowhere yet.

    :param part: the part id
    :param root: a cromwell_movie checkout or worktree
    :param found: the result of ``part_folders(root)``, when the caller already has it
    :return: the folder
    """
    found = part_folders(root) if found is None else found
    return found.get(part, Path(root).joinpath(*FLAT_PARTS, part))


def part_of(root, relative, found=None):
    """The id of the part a changed file belongs to.

    :param root: a cromwell_movie checkout or worktree
    :param relative: the file's path relative to ``root``, forward slashes
    :param found: the result of ``part_folders(root)``, when the caller already has it
    :return: the part id, or None when the file is inside no part folder
    """
    found = part_folders(root) if found is None else found
    for parent in Path(relative).parents:
        if found.get(parent.name) == Path(root) / parent:
            return parent.name
    return None


def relative_dir(part, root, found=None):
    """The part's folder relative to ``root``, forward slashes, for messages.

    :param part: the part id
    :param root: a cromwell_movie checkout or worktree
    :param found: the result of ``part_folders(root)``, when the caller already has it
    :return: such as ``assets/westminster/abbey/arch_abbey_north``
    """
    return part_dir(part, root, found).relative_to(root).as_posix()
