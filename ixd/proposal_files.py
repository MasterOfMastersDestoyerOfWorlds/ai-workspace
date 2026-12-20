"""Files excluded from ticket proposals even if the ticket names them."""

import ast
import re
from pathlib import Path

from . import worktree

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


def forbidden_reason(root, name):
    """Classify by destination path and inspect arbitrary Python names for Blender imports."""
    if BLEND.search(name):
        return "Blender file or backup"
    if IMAGE.search(name):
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
        repo = worktree.main_checkout_of(root).name
        for name in proposed_paths(root):
            reason = forbidden_reason(root, name)
            if reason:
                failures.append(f"  {repo}/{name}: {reason}")
    if failures:
        raise SystemExit(
            "Forbidden proposal files. Nothing marked. Keep review images in ignored tmp/ and author geometry in DSL.\n"
            + "\n".join(failures)
        )
