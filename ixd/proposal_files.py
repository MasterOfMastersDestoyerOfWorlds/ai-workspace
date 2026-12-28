"""Files excluded from ticket proposals even if the ticket names them."""

import ast
import json
import re
from pathlib import Path

from PIL import Image

from . import paths, worktree

KEY_ATLAS = "ixdar-app/src/main/resources/res/keyglyphs.png"
KEY_METADATA = KEY_ATLAS.removesuffix(".png") + ".json"

IMAGE = re.compile(
    r"\.(?:png|apng|jpe?g|jfif|webp|svgz?|tiff?|exr|bmp|gif|hdr|avif|tga|heif|heic|ico|psd|dds|jxl|ppm|pgm|pnm|jp2)$",
    re.I,
)
BLEND = re.compile(r"\.blend(?:\d+|@|~)?$", re.I)
BLENDER_MODULES = {"bpy", "bpy_extras", "bmesh", "mathutils", "bgl", "gpu_extras", "addon_utils"}


def uses_blender(file):
    """Recognize imports inside functions and aliases without matching examples in strings."""
    try:
        tree = ast.parse(file.read_bytes())
    except (SyntaxError, ValueError):
        return False
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom) and (node.module or "").split(".")[0] in BLENDER_MODULES:
            return True
        if isinstance(node, ast.Import) and any(
            alias.name.split(".")[0] in BLENDER_MODULES for alias in node.names
        ):
            return True
    return False


def proposed_paths(root):
    """Changes from the fork to disk, including renamed destinations and new non-ignored files."""
    _, _, base = worktree.resolve_worktree(str(root))
    fork = worktree.change_start(root, base)
    tracked = worktree.git(
        root, "diff", "--name-only", "-z", "--no-renames", "--diff-filter=ACMT", fork, "--"
    )
    # stage_all excludes scratch files under tmp/ even in repositories without a tmp/ ignore.
    new = worktree.git(root, "ls-files", "--others", "--exclude-standard", "-z", "--", ".", ":(exclude)tmp")
    return sorted(set((tracked + new).split("\0")) - {""})


def valid_key_atlas(root):
    """Check the generated MTSDF texture against its glyph layout without running proposed code."""
    image = root / KEY_ATLAS
    metadata = root / KEY_METADATA
    try:
        if any(not file.is_file() or file.resolve() != file for file in (image, metadata)):
            return False
        layout = json.loads(metadata.read_bytes())
        atlas = layout["atlas"]
        if atlas["type"] != "mtsdf" or atlas["yOrigin"] != "bottom":
            return False
        with Image.open(image, formats=["PNG"]) as texture:
            if texture.mode != "RGBA" or texture.is_animated:
                return False
            if texture.size != (atlas["width"], atlas["height"]):
                return False
            alpha = texture.getchannel("A")
        codes = set()
        for glyph in layout["glyphs"]:
            code = glyph["unicode"]
            if type(code) is not int or not 0xE100 <= code < 0xE400 or code in codes:
                return False
            codes.add(code)
            box = glyph["atlasBounds"]
            left, bottom, right, top = (box[key] for key in ("left", "bottom", "right", "top"))
            if not (0 <= left < right <= alpha.width and 0 <= bottom < top <= alpha.height):
                return False
            # MTSDF stores a signed distance in alpha. Each glyph crosses the outline at 0.5.
            low, high = alpha.crop((left, alpha.height - top, right, alpha.height - bottom)).getextrema()
            if not low < 128 <= high:
                return False
        # The generator gives every printable non-lowercase ASCII character a keycap.
        return all(0xE200 + c in codes for c in range(33, 127) if not chr(c).islower())
    except (OSError, ValueError, KeyError, TypeError, SyntaxError, Image.DecompressionBombError):
        return False


def forbidden_reason(root, name, proposed, repo):
    """Classify by destination path and inspect arbitrary Python names for Blender imports."""
    if BLEND.search(name):
        return "Blender file or backup"
    if IMAGE.search(name):
        if name == KEY_ATLAS and repo == paths.repo_home() / "Ixdar":
            if KEY_METADATA in proposed and valid_key_atlas(root):
                return None
            return "regenerate the key glyph atlas and include its matching keyglyphs.json"
        return "image"
    relative = Path(name)
    if relative.suffix.lower() not in {".py", ".pyw", ".pyi", ".pyc"}:
        return None
    if relative.parts[0].lower() in {"assets", "dsl", "blender"}:
        return "Python in an asset or geometry directory"
    file = root / name
    if not file.is_symlink() and uses_blender(file):
        return "Blender Python script"
    return None


def require_clean_proposal(path, branch):
    """Reject all offenders together without changing any checkout."""
    failures = []
    for root in dict.fromkeys([path, *worktree.ticket_worktrees(branch)]):
        repo = worktree.main_checkout_of(root)
        proposed = proposed_paths(root)
        for name in proposed:
            reason = forbidden_reason(root, name, proposed, repo)
            if reason:
                failures.append(f"  {repo.name}/{name}: {reason}")
    if failures:
        raise SystemExit(
            "Forbidden proposal files. Nothing marked. Keep review images in ignored tmp/ and author geometry in DSL.\n"
            + "\n".join(failures)
        )
