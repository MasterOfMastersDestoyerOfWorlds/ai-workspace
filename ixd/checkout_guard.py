"""Files an agent left in a main checkout, which only ever holds the user's own work.

Agents work in linked worktrees under ``<repo>/.ixd/worktrees/``. A render, a screenshot or an
export that lands in the main checkout of Ixdar or cromwell_movie is a leak: the user finds
"random glb files in the master checkout" and cleans them by hand. The rule is deterministic:

* in each guarded main checkout, an untracked ``.glb``, ``.obj``, ``.blend``, ``.png`` or ``.mp4``,
  or anything under a ``screenshots/`` folder, is contamination;
* so is a tracked file of those extensions that is modified (a re-exported ``source.glb``); a
  modified tracked source file is listed by the scan but only reported by ``wt done``, because the
  user edits those too;
* but only when the file is newer than the oldest open worktree of that repository, so the user's
  own older edits are never blamed, only files that appeared while agents ran;
* ``tmp/``, ``.ixd/worktrees/`` and the worktrees themselves are never counted.

``leaks`` is the scan. ``hooks/main_checkout_guard.py`` runs it after tool calls and refuses writes
of those extensions into a main checkout; ``wt done`` runs it as a gate (``require_clean_checkouts``).
The module reads only the standard library, so the hook starts fast.
"""

import re
import subprocess
from dataclasses import dataclass
from pathlib import Path, PurePosixPath

from . import paths, worktree

GUARDED_REPOS = ("Ixdar", "cromwell_movie")
ARTIFACT_SUFFIXES = (".glb", ".obj", ".blend", ".png", ".mp4")
SCREENSHOT_FOLDER = "screenshots"
IGNORED_FOLDERS = ("tmp", ".claude")


@dataclass
class Leak:
    """One file in a main checkout that appeared while agents were working.

    :param repo: the repository name
    :param path: the file, absolute
    :param kind: ``untracked`` or ``modified``
    """

    repo: str
    path: Path
    kind: str

    def describe(self):
        """One line naming the file and why it counts."""
        return f"{self.kind:<9} {self.path}"


def oldest_worktree_time(main):
    """The creation time of the oldest open worktree of a repository, or None when it has none.

    :param main: the repository's main checkout
    :return: seconds since the epoch of the oldest worktree's ``.git`` file
    """
    stamps = [
        marker.stat().st_mtime
        for folder in paths.WORKTREE_DIRS
        for marker in (main / folder).glob("*/.git")
        if marker.is_file()
    ]
    return min(stamps) if stamps else None


def is_artifact(relative):
    """Whether an untracked path is a render, export or screenshot rather than source.

    :param relative: the path from the repository root, forward slashes
    :return: True for a guarded extension or a path under a ``screenshots/`` folder
    """
    parts = PurePosixPath(relative).parts
    return relative.lower().endswith(ARTIFACT_SUFFIXES) or SCREENSHOT_FOLDER in parts[:-1]


def status_entries(main):
    """The ``git status --porcelain`` entries of a checkout as (code, relative path) pairs.

    :param main: a checkout directory
    :return: pairs, empty when git fails
    """
    result = subprocess.run(
        ["git", "-C", str(main), "status", "--porcelain", "-z", "--untracked-files=all"],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
    )
    entries = []
    skip = False
    for entry in result.stdout.split("\0"):
        if skip:
            skip = False
            continue
        if len(entry) < 4:
            continue
        code, name = entry[:2], entry[3:].replace("\\", "/")
        skip = "R" in code or "C" in code
        entries.append((code, name))
    return entries


def leaks(repos=GUARDED_REPOS):
    """Every file in the guarded main checkouts that appeared after the oldest open worktree began.

    :param repos: repository names under the repo home
    :return: the Leaks, in repository and path order; none for a repository with no open worktree
    """
    found = []
    for repo in repos:
        main = paths.repo_path(repo)
        since = oldest_worktree_time(main) if main.is_dir() else None
        if since is None:
            continue
        for code, name in status_entries(main):
            if name.split("/")[0] in IGNORED_FOLDERS or name.startswith(".ixd/worktrees/"):
                continue
            untracked = code == "??"
            if untracked and not is_artifact(name):
                continue
            file = main / name
            if file.is_file() and file.stat().st_mtime > since and "D" not in code:
                found.append(Leak(repo, file, "untracked" if untracked else "modified"))
    return found


def split_leaks(found):
    """Separate the leaks that are renders and exports from the tracked source files edited meanwhile.

    :param found: the Leaks ``leaks`` returned
    :return: (artifacts, source edits)
    """
    edits = [leak for leak in found if leak.kind == "modified" and not is_artifact(leak.path.name)]
    return [leak for leak in found if leak not in edits], edits


def missing_gitignore_lines(repos=GUARDED_REPOS):
    """Report missing ignore rules for the legacy layout and active ixd worktrees.

    :param repos: repository names under the repo home
    :return: pairs of repository and missing ignore path
    """
    return [
        (repo, folder)
        for repo in repos
        for folder in paths.WORKTREE_DIRS
        if folder == paths.WORKTREE_DIRS[0] or (paths.repo_path(repo) / folder).is_dir()
        if subprocess.run(
            ["git", "-C", str(paths.repo_path(repo)), "check-ignore", "-q", f"{folder.as_posix()}/probe/file"]
        ).returncode
        != 0
    ]


def main_checkout_target(path):
    """The repository whose main checkout a path writes an artifact into, or None.

    :param path: a file path an agent is about to write
    :return: the repo name when the path is under a guarded main checkout, outside its ``tmp/``,
        ``.claude/`` and worktrees, and has a guarded extension or sits under ``screenshots/``
    """
    msys = re.match(r"^/([A-Za-z])/(.*)$", str(path).replace("\\", "/"))
    target = Path(f"{msys.group(1)}:/{msys.group(2)}") if msys else Path(path)
    if not target.is_absolute():
        return None
    resolved = target.resolve()
    for repo in GUARDED_REPOS:
        main = paths.repo_path(repo).resolve()
        if main != resolved and main in resolved.parents:
            relative = resolved.relative_to(main).as_posix()
            if relative.startswith(".ixd/worktrees/"):
                continue
            if relative.split("/")[0] not in IGNORED_FOLDERS and is_artifact(relative):
                return repo
    return None


def require_clean_checkouts(branch):
    """The ``wt done`` gate: nothing leaked into a main checkout, and worktrees are ignored by git.

    Only the repositories the ticket works in are held to it: the ones its ``repo`` field names and any
    guarded repository where it has a worktree. Refuses with the files named; the user's own older
    edits are not counted (see the module text).

    :param branch: the ticket's branch
    """
    named = worktree.ticket_repos(worktree.ticket_for(branch))
    repos = [
        repo
        for repo in GUARDED_REPOS
        if repo in named or (paths.worktree_slot(paths.repo_path(repo), branch) / ".git").exists()
    ]
    if not repos:
        print(f"== main checkouts: {branch} works in neither Ixdar nor cromwell_movie, nothing to guard")
        return
    found, edits = split_leaks(leaks(repos))
    missing = missing_gitignore_lines(repos)
    if edits:
        print(
            f"== main checkouts: {len(edits)} tracked source file(s) edited since the oldest worktree began "
            f"(reported, not refused: they may be the user's): "
            + ", ".join(leak.path.name for leak in edits[:8])
        )
    if not found and not missing:
        print(
            "== main checkouts: no render, export or screenshot appeared in Ixdar or cromwell_movie while worktrees were open"
        )
        return
    lines = [f"  {leak.describe()}" for leak in found[:30]]
    if len(found) > 30:
        lines.append(f"  ... and {len(found) - 30} more")
    lines += [f"  {repo}/.gitignore has no `{folder.as_posix()}` line" for repo, folder in missing]
    raise SystemExit(
        f"{len(found)} file(s) in a main checkout came from an agent run, so nothing is marked.\n"
        + "\n".join(lines)
        + "\nA main checkout holds only the user's own work. Move each file into the worktree's tmp/ "
        "(a render or screenshot goes under tmp/, an asset under the part's folder in the worktree), "
        "or tell the user if it is theirs; add the .gitignore line where it is missing."
    )
