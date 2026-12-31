"""The reuse gates `ixd wt done` runs before the build: no new node or public class without a
record of the search for an existing one, and no block of code the module already has.

Agents duplicated code because a brief named a node to write, a search depended on guessing the
name, and the edit-time DuplicateBlock report was a message an agent could read past. A ticket's
``reuse-checks`` (``generate_board.py update ID --add-reuse-check``) carry one entry per node id
or public class the change adds, ``<name>: searched <...>; closest <...>; <why none fits>``, and
the block clones on lines the diff adds are found by the same index the checkstyle edit hook
uses (``hooks/method_index.py``).
"""

import re
import subprocess
import sys
from pathlib import Path

from .worktree import proposal_start

REUSE_CHECKS = "reuse-checks"
MAIN_SOURCES = "*/src/main/java/*.java"
NODE_ID = re.compile(r'@MeshNodeAnnotation\(\s*id\s*=\s*"(?P<id>[^"]+)"')
HEAD_NODE_ID = r'@MeshNodeAnnotation\([[:space:]]*id[[:space:]]*=[[:space:]]*"[^"]+"'
PUBLIC_TYPE = (
    r"^public\s+(?:(?:final|abstract|sealed|non-sealed|static)\s+)*(?:class|record|interface|enum)\s+{}\b"
)
SEARCHED = re.compile(r"^(?P<name>[^:]+):\s*searched (?P<searched>.+?); closest ", re.DOTALL)
HOOKS = Path(__file__).resolve().parents[1] / "hooks"


def git(path, *arguments):
    """The stdout lines of one git command run in the worktree."""
    result = subprocess.run(
        ["git", "-C", str(path), *arguments],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
    )
    return result.stdout.splitlines()


def added_names(path):
    """The node ids and public class names the worktree has and its base does not.

    Compared as sets, so a class moved to another package or a node file renamed is not new.

    :param path: the worktree directory
    :return: ``{name: kind}``, kind ``node`` or ``class``; a new class that declares a new node
        is listed by its node id only
    """
    start = proposal_start(path)
    changed = set(git(path, "diff", "--name-only", start, "--", MAIN_SOURCES))
    changed |= set(git(path, "ls-files", "--others", "--exclude-standard", "--", MAIN_SOURCES))
    base_stems = {Path(relative).stem for relative in git(path, "ls-tree", "-r", "--name-only", start)}
    base_ids = {
        match.group("id")
        for line in git(path, "grep", "-h", "-o", "-E", HEAD_NODE_ID, start, "--", MAIN_SOURCES)
        for match in [NODE_ID.search(line)]
        if match
    }
    names = {}
    for relative in sorted(changed):
        if not (path / relative).is_file():
            continue
        text = (path / relative).read_text(encoding="utf-8", errors="replace")
        ids = [match.group("id") for match in NODE_ID.finditer(text) if match.group("id") not in base_ids]
        names.update({node: "node" for node in ids})
        stem = Path(relative).stem
        if (
            not ids
            and stem not in base_stems
            and re.search(PUBLIC_TYPE.format(re.escape(stem)), text, re.MULTILINE)
        ):
            names[stem] = "class"
    return names


def checked_names(ticket):
    """The names the ticket's reuse-checks entries cover, from the text before each first colon."""
    return {entry.split(":", 1)[0].strip() for entry in ticket.get(REUSE_CHECKS) or []}


def unchecked(path, ticket):
    """The new node ids and public classes no reuse-checks entry names, sorted, with their kind."""
    covered = checked_names(ticket)
    return sorted((name, kind) for name, kind in added_names(path).items() if name not in covered)


def repeated_searches(ticket):
    """The reuse-checks entries whose search repeats another entry's, as groups of names.

    One search pasted onto every class records nothing about any one of them: each class does
    its own job, and the code that may already do that job is found by searching for it.

    :param ticket: the ticket JSON
    :return: sorted lists of two or more names that share one search text
    """
    by_search = {}
    for entry in ticket.get(REUSE_CHECKS) or []:
        match = SEARCHED.match(entry.strip())
        if match:
            searched = " ".join(match.group("searched").lower().split())
            by_search.setdefault(searched, []).append(match.group("name").strip())
    return sorted(sorted(names) for names in by_search.values() if len(names) > 1)


def changed_dsl_files(path):
    """The ``.dsl`` files the worktree's diff adds or modifies, as paths.

    :param path: the worktree directory
    :return: existing files, tracked changes and untracked ones
    """
    names = set(git(path, "diff", "--name-only", proposal_start(path), "--", "*.dsl"))
    names |= set(git(path, "ls-files", "--others", "--exclude-standard", "--", "*.dsl"))
    return sorted(path / name for name in names if (path / name).is_file())


def unused_nodes(path, others=()):
    """The node ids the diff adds that no ``.dsl`` file in the change calls.

    A node nobody's DSL uses is a node nobody has shown working on a subject; the change that adds
    it carries a DSL (a fixture, a library group, a model) that calls it. A call is ``<id>(`` on a
    line that is not a comment. The DSL may sit in the ticket's worktree of another repository
    (an Ixdar node used by a cromwell_movie model).

    :param path: the worktree directory
    :param others: the ticket's worktrees in its other repositories
    :return: sorted node ids with no calling DSL
    """
    nodes = [name for name, kind in added_names(path).items() if kind == "node"]
    if not nodes:
        return []
    code = []
    for where in (path, *others):
        for dsl in changed_dsl_files(where):
            lines = dsl.read_text(encoding="utf-8", errors="replace").splitlines()
            code.extend(line.split("#", 1)[0] for line in lines)
    text = "\n".join(code)
    return sorted(node for node in nodes if not re.search(rf"\b{re.escape(node)}\s*\(", text))


def java_reports(path):
    """Check all added Java lines, including untracked sources, independent of the editing client."""
    if str(HOOKS) not in sys.path:
        sys.path.insert(0, str(HOOKS))
    import checkstyle_edit
    import method_index
    import java_reuse

    indexes = {}
    start = proposal_start(path)
    changes = method_index.changed_sources(str(path), start)
    reports = method_index.diff_reports(str(path), indexes, start, changes)
    changed = sorted(changes)
    for suggestion in java_reuse.suggestions(changed, indexes=indexes):
        print(f"  advisory: {suggestion}")
    classpaths = {}
    batches = {}
    roots = {}
    for source in changed:
        if not Path(source).is_file():
            continue
        root, pom = checkstyle_edit.find_ixdar_root(source)
        if not root:
            continue
        if root not in classpaths:
            classpaths[root] = checkstyle_edit.resolve_classpath(pom)
        roots[source] = root
        batches.setdefault(classpaths[root], []).append(source)
    methods = {}
    for classpath, sources in batches.items():
        methods.update(checkstyle_edit.batch_method_violations(classpath, sources, start, changes))
    # Preserve the sorted source order even when classpaths interleave.
    for source, root in roots.items():
        reports.extend(methods[source])
        reports.extend(checkstyle_edit.public_single_caller_violations(root, source, start, changes))
        reports.extend(checkstyle_edit.comment_violations(source, start, changes))
    return reports
