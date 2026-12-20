"""Move every repository's working state to another machine: the engine of ``ixd wt export`` and ``import``.

``git push`` does not cover a move. Ticket work is uncommitted, main branches run ahead of their
remotes, and meshes, renders and scans are git-ignored or live outside the repositories. An export is
one folder holding all of it:

* ``bundles/<repo>.bundle``: the git side. Each checkout's files, uncommitted and new ones included,
  are written as a *state commit* whose parent is the checkout's HEAD. It is built through a temporary
  index, as the snapshots are, so the source's files, index and branches are not touched. Local
  branches without a worktree and the archive tags go along. Commits the remote has are left out.
* ``objects/<sha256>``: the ignored files and the folders outside the repositories, stored once per
  content, which is what makes a second export copy only what is new.
* ``manifest.json``: what belongs where. It is written last, so a folder without one is incomplete.
* ``skipped.txt``: every ignored path left behind, and why.

State commits are deterministic: the same HEAD and files give the same id on any machine. Each
repository keeps a ledger of the state ids a checkout has been transferred at, and an export carries
it. An import replaces a checkout only when its present state is in the incoming ledger, so the
incoming work grew out of it, or when it is clean and behind. Anything else changed here and is
refused. ``transfer.json`` configures what is skipped and which outside folders are carried.
"""

import concurrent.futures
import datetime
import fnmatch
import hashlib
import json
import os
import platform
import re
import shutil
import subprocess
from pathlib import Path, PurePosixPath

from . import snapshots, worktree
from .machine import load_manifest, remote_url
from .paths import REPO_HOME_VARIABLE, WORKSPACE_ROOT, repo_home

CONFIG = WORKSPACE_ROOT / "transfer.json"
WORKSPACE_REPO = "ai-workspace"
FORMAT = 1
MANIFEST_NAME = "manifest.json"
SKIPPED_NAME = "skipped.txt"
LEDGER_NAME = "ixd-transfer.json"
# States remembered per checkout, so a machine several exports behind is still recognised.
LEDGER_LENGTH = 100
OUT = "refs/transfer/out"
IN = "refs/transfer/in"
TMP_ALL, TMP_EVIDENCE, TMP_NONE = TMP_CHOICES = ("all", "evidence", "none")
# What tells a reader how a ticket went; meshes, videos and caches under tmp/ are the bulk.
EVIDENCE = {
    *(".md", ".txt", ".log", ".json", ".csv", ".html", ".patch", ".diff"),
    *(".png", ".jpg", ".jpeg", ".svg"),
}
VARIABLE = re.compile(r"\$\{(\w+)\}")
CHUNK = 1 << 20
WORKERS = 8
# Free space left on a disk after a copy.
HEADROOM = 2 << 30


class Refused(Exception):
    """One checkout or repository that cannot be transferred; the others go on."""


def git(cwd, *args, env=None):
    """Run git, raising Refused with its message on failure, and return its stripped output.

    :param cwd: the checkout
    :param args: the git arguments
    :param env: the environment, when not this process's
    """
    result = subprocess.run(
        ["git", "-c", "core.longpaths=true", "-C", str(cwd), *args],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        env=env,
    )
    if result.returncode != 0:
        raise Refused(f"git {' '.join(args[:3])}: {result.stderr.strip()[-600:]}")
    return result.stdout.strip()


def commit_of(cwd, name):
    """The commit a ref or id names, or "" when the repository has no such commit."""
    return worktree.git(cwd, "rev-parse", "--verify", "--quiet", f"{name}^{{commit}}", check=False)


def is_ancestor(cwd, older, newer):
    """Whether ``older`` is ``newer`` or one of its ancestors."""
    probe = subprocess.run(
        ["git", "-C", str(cwd), "merge-base", "--is-ancestor", older, newer], capture_output=True
    )
    return probe.returncode == 0


def size_text(count):
    """A byte count as MB, or GB from one GB up."""
    return f"{count / (1 << 30):.1f} GB" if count >= 1 << 30 else f"{count / (1 << 20):.1f} MB"


def read_json(path, default=None):
    """The decoded file, or ``default`` when it does not exist."""
    return json.loads(path.read_text(encoding="utf-8")) if path.is_file() else default


def write_json(path, value):
    """Write JSON beside the target and move it into place, so a reader never sees half a file."""
    partial = path.with_name(path.name + ".part")
    partial.write_text(json.dumps(value, indent=1) + "\n", encoding="utf-8")
    os.replace(partial, path)


def outside_folders(config):
    """The configured folders outside the repositories, name to this machine's path.

    :param config: the decoded ``transfer.json``
    """

    def value(match):
        name = match.group(1)
        if name == REPO_HOME_VARIABLE:
            return str(repo_home())
        return os.environ.get(name, "").strip() or expand(config["defaults"][name])

    def expand(text):
        return os.path.expanduser(VARIABLE.sub(value, text))

    return {name: Path(expand(text)) for name, text in config["folders"].items()}


def ledger_path(repository):
    """Where a repository keeps the states its checkouts were transferred at: its shared .git."""
    return repository / ".git" / LEDGER_NAME


def state_commit(root):
    """The checkout's present files as a commit on top of its HEAD, and that HEAD.

    The identity and dates are fixed, so equal work has an equal id on every machine.

    :param root: a main checkout or a linked worktree
    :return: the state commit's id and HEAD's id
    """
    head = git(root, "rev-parse", "HEAD")
    tree = snapshots.tree_of(root)
    if not tree:
        raise Refused("its files could not be read into a git tree")
    when = git(root, "show", "-s", "--format=%ct", head) + " +0000"
    who = {}
    for role in ("AUTHOR", "COMMITTER"):
        who |= {f"GIT_{role}_NAME": "ixd", f"GIT_{role}_EMAIL": "ixd@localhost", f"GIT_{role}_DATE": when}
    return git(root, "commit-tree", tree, "-p", head, "-m", "ixd transfer", env={**os.environ, **who}), head


def linked_worktrees(repository):
    """The repository's linked worktrees, as (path, branch or "" when detached)."""
    found = []
    for block in git(repository, "worktree", "list", "--porcelain").split("\n\n")[1:]:
        fields = dict(line.partition(" ")[::2] for line in block.splitlines())
        path = Path(fields["worktree"])
        if path.is_dir():
            found.append((path, fields.get("branch", "").removeprefix("refs/heads/")))
    return found


# ---- which ignored files go along


def skip_reason(relative, patterns, tmp):
    """Why an ignored path stays behind, or "" when it is carried.

    :param relative: the path below its checkout, forward slashes
    :param patterns: names matched at any depth, or paths below the checkout when they hold a slash
    :param tmp: which files under a ``tmp`` folder go along, one of TMP_CHOICES
    """
    parts = PurePosixPath(relative).parts
    for pattern in patterns:
        if "/" in pattern:
            if relative == pattern or relative.startswith(pattern + "/"):
                return pattern
        elif any(fnmatch.fnmatch(part, pattern) for part in parts):
            return pattern
    if "tmp" in parts[:-1]:
        if tmp == TMP_NONE:
            return "--tmp none"
        if tmp == TMP_EVIDENCE and PurePosixPath(relative).suffix.lower() not in EVIDENCE:
            return "--tmp evidence"
    return ""


def walk(root, relative, patterns, tmp, skipped):
    """Every carried file at or below one path, as (relative path, size, mtime).

    :param root: the checkout or outside folder
    :param relative: the path to walk, below root, "" for root itself
    :param patterns: what to skip, as in skip_reason
    :param tmp: one of TMP_CHOICES
    :param skipped: receives (relative path, reason, size or None) for what stays behind
    """
    path = root / relative
    reason = skip_reason(relative, patterns, tmp) if relative else ""
    if not reason and path.is_symlink():
        reason = "symbolic link"
    if not reason and path.is_dir():
        if (path / "pyvenv.cfg").is_file():
            reason = "virtualenv"
        elif relative and (path / ".git").exists():
            reason = "a git checkout of its own"
        else:
            for name in sorted(os.listdir(path)):
                yield from walk(root, f"{relative}/{name}" if relative else name, patterns, tmp, skipped)
            return
    if reason:
        skipped.append((relative, reason, path.stat().st_size if path.is_file() else None))
        return
    stat = path.stat()
    yield relative, stat.st_size, stat.st_mtime


def ignored_files(root, patterns, tmp, skipped):
    """The git-ignored files of a checkout that go along, as walk gives them."""
    listing = subprocess.run(
        ["git", "-C", str(root), "ls-files", "-z", "-o", "-i", "--exclude-standard", "--directory"],
        capture_output=True,
        check=True,
    ).stdout.decode("utf-8", errors="surrogateescape")
    found = []
    walked = set()
    # A rule such as tmp/** makes git list a folder and also what is in it.
    for entry in sorted(one.rstrip("/") for one in listing.split("\0") if one):
        if walked.isdisjoint([entry, *(str(parent) for parent in PurePosixPath(entry).parents)]):
            walked.add(entry)
            found.extend(walk(root, entry, patterns, tmp, skipped))
    return found


# ---- the object store


def object_path(folder, digest):
    """Where the store keeps the content with this sha256."""
    return folder / "objects" / digest[:2] / digest


def digest_of(path):
    """The sha256 of a file."""
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def copy_checked(source, target):
    """Copy a file through a partial name and return the sha256 of the bytes written."""
    target.parent.mkdir(parents=True, exist_ok=True)
    partial = target.with_name(f"{target.name}.{os.urandom(4).hex()}.part")
    running = hashlib.sha256()
    try:
        with source.open("rb") as reader, partial.open("wb") as writer:
            while chunk := reader.read(CHUNK):
                running.update(chunk)
                writer.write(chunk)
        os.replace(partial, target)
    finally:
        partial.unlink(missing_ok=True)
    return running.hexdigest()


def store(folder, digest, source):
    """Put a file with this sha256 in the store unless it is there; return the bytes copied."""
    target = object_path(folder, digest)
    if target.is_file():
        return 0
    if copy_checked(source, target) != digest:
        target.unlink()
        raise Refused(f"{source} changed while it was copied; stop what writes it and export again")
    return target.stat().st_size


def store_files(folder, root, files):
    """Store a list walk produced; return its manifest entries and the bytes copied."""
    with concurrent.futures.ThreadPoolExecutor(WORKERS) as pool:
        digests = list(pool.map(lambda one: digest_of(root / one[0]), files))
        # One copy per content: two threads storing equal files would collide on the same name.
        sources = {digest: root / one[0] for one, digest in zip(files, digests)}
        copied = sum(pool.map(lambda one: store(folder, *one), sources.items()))
    entries = [
        {"path": path, "size": (root / path).stat().st_size, "mtime": mtime, "sha256": digest}
        for (path, _, mtime), digest in zip(files, digests)
    ]
    return entries, copied


def size_stored_once(paths):
    """The bytes a list of (path, size) takes when equal content is kept once.

    Only files that share a size are read, since no others can be equal.
    """
    by_size = {}
    for path, size in paths:
        by_size.setdefault(size, []).append(path)
    shared = [(path, size) for size, same in by_size.items() if len(same) > 1 for path in same]
    with concurrent.futures.ThreadPoolExecutor(WORKERS) as pool:
        contents = set(zip(pool.map(lambda one: digest_of(one[0]), shared), (size for _, size in shared)))
    return sum(size for size, same in by_size.items() if len(same) == 1) + sum(size for _, size in contents)


def require_space(folder, needed, what):
    """Refuse a copy the disk cannot hold.

    :param folder: where it goes; its nearest existing parent is measured
    :param needed: bytes about to be written
    :param what: named in the message
    """
    while not folder.exists():
        folder = folder.parent
    free = shutil.disk_usage(folder).free
    if needed + HEADROOM > free:
        raise SystemExit(f"{what} needs up to {size_text(needed)} and {folder} has {size_text(free)} free")


# ---- export


def wanted_branch(branch, tickets):
    """Whether a worktree's branch is one of the asked-for tickets, or all are wanted."""
    return not tickets or branch.lower() in tickets


def checkouts_of(repository, tickets, excluded, problems):
    """The checkouts of a repository an export carries, as manifest items with their root.

    :param repository: the main checkout
    :param tickets: lower-case worktree names, empty for everything
    :param excluded: lower-case worktree names to leave here
    :param problems: receives a line for each checkout with work that cannot be carried
    """
    main = git(repository, "symbolic-ref", "--short", "HEAD")
    items = [] if tickets else [{"key": f"main/{main}", "slot": "", "branch": main, "root": repository}]
    for path, branch in linked_worktrees(repository):
        if (branch or path.name).lower() in excluded:
            print(f"{repository.name}: {branch or path.name} stays here, as asked")
            continue
        if not branch:
            # A rebase detaches HEAD too. Caches such as .perf-baseline are detached by design.
            if not path.name.startswith(".") and wanted_branch(path.name, tickets):
                if worktree.changed_files(path) or worktree.rebase_in_progress(path):
                    problems.append(f"{path}: detached or mid-rebase with changes, not carried")
            continue
        if not wanted_branch(branch, tickets):
            continue
        if not path.is_relative_to(repository):
            problems.append(f"{path}: {branch} is checked out outside {repository}, not carried")
            continue
        slot = path.relative_to(repository).as_posix()
        items.append({"key": f"wt/{branch}", "slot": slot, "branch": branch, "root": path})
    return main, items


def export_git(repository, main, items, whole, excluded, full, folder, problems):
    """Write one repository's bundle and complete its items with their states.

    :param repository: the main checkout
    :param main: its main branch
    :param items: the items of checkouts_of, completed in place; a failed one is dropped
    :param whole: also carry the branches without a worktree and the archive tags
    :param excluded: lower-case branches to leave here
    :param full: include the commits the remote has
    :param folder: the export folder
    :param problems: receives a line for each checkout that failed
    :return: the repository's manifest entry, without its items
    """
    ledger = read_json(ledger_path(repository), {})
    for item in list(items):
        try:
            item["state"], item["head"] = state_commit(item["root"])
        except Refused as reason:
            problems.append(f"{item['root']}: {reason}")
            items.remove(item)
            continue
        history = [one for one in ledger.get(item["key"], []) if one != item["state"]]
        item["history"] = history[-LEDGER_LENGTH:]
        for key in (worktree.BASE_KEY, worktree.FORK_KEY):
            setting = f"branch.{item['branch']}.{key}"
            item[key] = worktree.git(repository, "config", "--get", setting, check=False)
    refs = {f"{OUT}/{item['key']}": item["state"] for item in items}
    main_head = git(repository, "rev-parse", f"refs/heads/{main}")
    carried = {item["branch"] for item in items}
    branches = {main: main_head}
    if whole:
        listing = git(repository, "for-each-ref", "--format=%(refname:lstrip=2) %(objectname)", "refs/heads")
        heads = dict(line.rsplit(" ", 1) for line in listing.splitlines())
        branches |= {
            name: head for name, head in heads.items() if not {name, name.lower()} & (carried | excluded)
        }
    refs |= {f"{OUT}/branch/{name}": head for name, head in branches.items()}
    stale = git(repository, "for-each-ref", "--format=%(refname)", OUT).splitlines()
    for ref in set(stale) - set(refs):
        git(repository, "update-ref", "-d", ref)
    for ref, commit in refs.items():
        git(repository, "update-ref", ref, commit)
    tags = git(repository, "for-each-ref", "--format=%(refname)", "refs/tags/archive") if whole else ""
    url = remote_url(repository)
    remote_main = f"refs/remotes/origin/{main}"
    thin = bool(url) and not full and bool(commit_of(repository, remote_main))
    bundle = folder / "bundles" / f"{repository.name}.bundle"
    bundle.parent.mkdir(parents=True, exist_ok=True)
    revisions = [*refs, *tags.splitlines(), *([f"^{remote_main}"] if thin else [])]
    # A ref the exclusion covers is left out of a bundle; the manifest's ids still name it.
    git(repository, "bundle", "create", "--quiet", str(bundle), *revisions)
    for item in items:
        ledger[item["key"]] = [*item["history"], item["state"]]
    write_json(ledger_path(repository), ledger)
    return {
        "url": url,
        "main": main,
        "branches": branches,
        "thin": thin,
        "bundle": f"bundles/{bundle.name}",
        "sha256": digest_of(bundle),
        "size": bundle.stat().st_size,
    }


def export(out, tickets=(), repos=(), tmp=TMP_ALL, skip=(), full=False, dry_run=False, exclude=()):
    """Write the export folder; see the module docstring.

    :param out: the export folder, new or a previous export
    :param tickets: carry only these worktrees, and nothing outside the repositories
    :param repos: carry only these repositories, and nothing outside them
    :param tmp: one of TMP_CHOICES
    :param skip: more patterns to leave behind
    :param full: make the bundles self-contained
    :param dry_run: print what would go and write nothing
    :param exclude: worktrees that stay here, such as one whose agent is still running
    :return: the exit code, 1 when some checkout could not be carried
    """
    config = read_json(CONFIG)
    home = repo_home()
    folder = Path(out).expanduser().resolve()
    names = list(dict.fromkeys([*load_manifest(), WORKSPACE_REPO]))
    unknown = set(repos) - set(names)
    if unknown:
        raise SystemExit(f"not in repos.json: {', '.join(sorted(unknown))}")
    for name in names:
        if folder.is_relative_to(home / name):
            raise SystemExit(f"{folder} is inside {name}; export to a folder outside the repositories")
    tickets = {ticket.strip().lower() for ticket in tickets}
    excluded = {ticket.strip().lower() for ticket in exclude}
    if excluded & tickets:
        raise SystemExit(f"asked for and excluded: {', '.join(sorted(excluded & tickets))}")
    checkouts = [home / name for name in names if (home / name / ".git").is_dir()]
    known = {(branch or path.name).lower() for one in checkouts for path, branch in linked_worktrees(one)}
    if excluded - known:
        raise SystemExit(f"no worktree for {', '.join(sorted(excluded - known))}; nothing was written")
    problems, skipped, plans = [], [], []
    for name in repos or names:
        repository = home / name
        if not (repository / ".git").is_dir():
            print(f"{name}: no checkout at {repository}, left out")
            continue
        try:
            main, items = checkouts_of(repository, tickets, excluded, problems)
        except Refused as reason:
            problems.append(f"{name}: {reason}")
            continue
        patterns = [*config["skip"], *config["repositories"].get(name, []), *skip]
        for item in items:
            left = []
            item["found"] = ignored_files(item["root"], patterns, tmp, left)
            skipped += [(name, item["slot"] or "main checkout", *one) for one in left]
        if items:
            plans.append((name, repository, main, items))
    missing = tickets - {item["branch"].lower() for plan in plans for item in plan[3]}
    if missing:
        raise SystemExit(f"no worktree for {', '.join(sorted(missing))}; nothing was written")
    outside = {}
    if not tickets and not repos:
        for name, path in outside_folders(config).items():
            if path.is_dir():
                left = []
                outside[name] = (path, list(walk(path, "", [*config["skip"], *skip], TMP_ALL, left)))
                skipped += [("outside", name, *one) for one in left]
            else:
                print(f"{name}: no folder at {path}, left out")
    total = print_plan(plans, outside, skipped)
    every = [(item["root"] / one[0], one[1]) for plan in plans for item in plan[3] for one in item["found"]]
    every += [(path / one[0], one[1]) for path, files in outside.values() for one in files]
    once = size_stored_once(every)
    print(f"size in the export, repeats stored once: {size_text(once)}, plus the git bundles")
    if dry_run:
        for line in problems:
            print(f"PROBLEM  {line}")
        print("dry run: nothing was written")
        return 1 if problems else 0
    stored = sum(one.stat().st_size for one in (folder / "objects").rglob("*") if one.is_file())
    require_space(folder, max(0, once - stored), "the export")
    folder.mkdir(parents=True, exist_ok=True)
    (folder / MANIFEST_NAME).unlink(missing_ok=True)
    manifest = {
        "format": FORMAT,
        "machine": platform.node(),
        "created": datetime.datetime.now(datetime.timezone.utc).isoformat(timespec="seconds"),
        "partial": bool(tickets or repos),
        "repositories": {},
        "folders": {},
    }
    copied = 0
    for name, repository, main, items in plans:
        try:
            entry = export_git(repository, main, items, not tickets, excluded, full, folder, problems)
            for item in items:
                item["files"], fresh = store_files(folder, item["root"], item["found"])
                copied += fresh
        except (Refused, OSError) as reason:
            problems.append(f"{name}: not exported: {reason}")
            continue
        hidden = ("root", "found")
        entry["checkouts"] = [{k: v for k, v in item.items() if k not in hidden} for item in items]
        manifest["repositories"][name] = entry
        print(f"{name}: bundle {size_text(entry['size'])}, {len(items)} checkout(s)")
    for name, (path, files) in outside.items():
        try:
            manifest["folders"][name], fresh = store_files(folder, path, files)
            copied += fresh
        except (Refused, OSError) as reason:
            problems.append(f"{name}: not exported: {reason}")
    lines = [f"{repo}\t{where}\t{path}\t{reason}" for repo, where, path, reason, _ in skipped]
    (folder / SKIPPED_NAME).write_text("\n".join(lines) + "\n", encoding="utf-8")
    write_json(folder / MANIFEST_NAME, manifest)
    print(f"files: {size_text(copied)} copied, {size_text(total - copied)} already stored or repeated")
    for line in problems:
        print(f"PROBLEM  {line}")
    print(f"wrote {folder}; take the whole folder across, then there: ixd wt import <folder>")
    return 1 if problems else 0


def print_plan(plans, outside, skipped):
    """Print what each checkout and folder carries; return the total bytes of ignored files."""
    total = 0
    for name, _, _, items in plans:
        print(f"== {name}")
        for item in items:
            size = sum(one[1] for one in item["found"])
            in_tmp = sum(one[1] for one in item["found"] if "tmp" in PurePosixPath(one[0]).parts[:-1])
            total += size
            print(
                f"  {item['slot'] or 'main checkout':<32} ignored files {size_text(size):>9}"
                f"   of which tmp/ {size_text(in_tmp):>9}"
            )
    for name, (path, files) in outside.items():
        size = sum(one[1] for one in files)
        total += size
        print(f"== {name}: {path}  {size_text(size)}")
    print(f"total ignored and outside files: {size_text(total)} before repeats are stored once")
    print(f"left behind: {len(skipped)} path(s), listed in {SKIPPED_NAME}")
    return total


# ---- import


def open_export(folder):
    """The manifest of an export folder, after checking its format, paths and bundles."""
    manifest = read_json(folder / MANIFEST_NAME)
    if manifest is None:
        raise SystemExit(f"{folder} has no {MANIFEST_NAME}: not an export, or one that did not finish")
    if manifest["format"] != FORMAT:
        raise SystemExit(f"{folder} is format {manifest['format']}, this ixd reads {FORMAT}; update ixd")
    lists = list(manifest["folders"].values())
    for name, entry in manifest["repositories"].items():
        inside(name)
        lists += [item["files"] for item in entry["checkouts"]]
        for item in entry["checkouts"]:
            inside(item["slot"])
        bundle = folder / entry["bundle"]
        if not bundle.is_file() or digest_of(bundle) != entry["sha256"]:
            raise SystemExit(f"{bundle} is missing or damaged; copy the export again")
    for files in lists:
        for one in files:
            inside(one["path"])
            stored = object_path(folder, one["sha256"])
            if not stored.is_file() or stored.stat().st_size != one["size"]:
                raise SystemExit(f"the stored copy of {one['path']} is missing or cut short; copy it again")
    return manifest


def inside(relative):
    """Refuse a manifest path that would leave its folder."""
    path = PurePosixPath(relative)
    if path.is_absolute() or ".." in path.parts or ":" in relative or "\\" in relative:
        raise SystemExit(f"the export names an unsafe path: {relative!r}")


def receive(repository, entry, folder):
    """Make sure the repository exists and holds the bundle's commits.

    A missing repository is cloned from its remote, or made from a self-contained bundle.

    :param repository: the main checkout's path
    :param entry: the repository's manifest entry
    :param folder: the export folder
    """
    bundle = folder / entry["bundle"]
    main = entry["main"]
    fresh = not (repository / ".git").exists()
    if fresh and repository.exists() and any(repository.iterdir()):
        raise Refused(f"{repository} exists and is not a git repository")
    if fresh and entry["thin"]:
        print(f"  cloning {entry['url']}")
        repository.parent.mkdir(parents=True, exist_ok=True)
        git(repository.parent, "clone", "--quiet", "--branch", main, entry["url"], str(repository))
    elif fresh:
        repository.mkdir(parents=True, exist_ok=True)
        git(repository, "init", "--quiet", "-b", main)
        if entry["url"]:
            git(repository, "remote", "add", "origin", entry["url"])
    fetch = ["fetch", "--quiet", "--no-tags", str(bundle), f"+{OUT}/*:{IN}/*", "refs/tags/*:refs/tags/*"]
    try:
        git(repository, *fetch)
    except Refused:
        if not entry["thin"]:
            raise
        # The bundle leaves out what the remote has, and this clone may be behind the remote.
        git(repository, "fetch", "--quiet", "origin")
        git(repository, *fetch)
    if fresh and not entry["thin"]:
        git(repository, "update-ref", f"refs/heads/{main}", entry["branches"][main])
        git(repository, "reset", "--quiet", "--hard")


def tree_id(cwd, commit):
    """The id of a commit's tree."""
    return git(cwd, "rev-parse", f"{commit}^{{tree}}")


def decide(repository, item, ledger, asked, overwrite):
    """What an import does with one checkout: ("make" | "replace" | "keep" | "refuse", why).

    :param repository: the main checkout
    :param item: the checkout's manifest item
    :param ledger: this repository's ledger
    :param asked: the checkout was named with --ticket
    :param overwrite: take the incoming state over changed work
    """
    root = repository / item["slot"]
    known = ledger.get(item["key"], [])
    if not (root / ".git").exists():
        if root.exists() and any(root.iterdir()):
            return "refuse", f"{root} is in the way and is not a worktree"
        branch = commit_of(repository, f"refs/heads/{item['branch']}")
        if not branch:
            if known and not asked:
                return "keep", "landed or archived here since the last transfer; --ticket brings it back"
            return "make", "new here"
        if is_ancestor(repository, branch, item["head"]):
            return "make", "its branch is here without a worktree"
        return "refuse", f"branch {item['branch']} has commits here that the export does not"
    if snapshots.branch_of(root) != item["branch"]:
        return "refuse", f"{root} is not on branch {item['branch']}"
    here, head = state_commit(root)
    if here == item["state"]:
        return "keep", "already the same"
    clean = tree_id(root, here) == tree_id(root, head)
    if tree_id(root, item["state"]) == tree_id(root, item["head"]) and is_ancestor(root, item["head"], head):
        return "keep", "nothing in the export that is not here"
    if here in item["history"]:
        return "replace", "unchanged here since a transfer"
    if item["state"] in known:
        return "keep", "the export is older than what is here"
    if clean and is_ancestor(root, head, item["head"]):
        return "replace", "clean here and behind"
    if overwrite:
        return "replace", "changed here, overwritten as asked"
    return "refuse", "changed on both machines; --overwrite takes the export's version"


def make_worktree(repository, item):
    """Add the linked worktree of an item, on its branch at the incoming HEAD."""
    path = repository / item["slot"]
    path.parent.mkdir(parents=True, exist_ok=True)
    git(repository, "worktree", "prune")
    branch = item["branch"]
    if commit_of(repository, f"refs/heads/{branch}"):
        git(repository, "update-ref", f"refs/heads/{branch}", item["head"])
        git(repository, "worktree", "add", "--quiet", str(path), branch)
    else:
        git(repository, "worktree", "add", "--quiet", "--no-track", "-b", branch, str(path), item["head"])


def put_state(root, item):
    """Give a checkout the incoming files as uncommitted changes on the incoming HEAD, and check them.

    :param root: the checkout, whose present files are saved or worthless
    :param item: the checkout's manifest item
    """
    present = snapshots.tree_of(root)
    if not present:
        raise Refused("its files could not be read")
    # Through an index of every present file, so files the incoming state lacks are removed.
    git(root, "read-tree", present)
    git(root, "read-tree", "--reset", "-u", item["state"])
    git(root, "update-ref", f"refs/heads/{item['branch']}", item["head"])
    git(root, "read-tree", item["head"])
    subprocess.run(["git", "-C", str(root), "update-index", "-q", "--refresh"], capture_output=True)
    if state_commit(root)[0] != item["state"]:
        raise Refused("the files written differ from the exported ones; compare with refs/transfer/in")


def put_files(folder, root, files, aside):
    """Write stored files below a folder; the newer of two versions stays, the other is set aside.

    :param folder: the export folder
    :param root: where the files go
    :param files: their manifest entries
    :param aside: where a replaced file is moved
    :return: counts of (written, replaced, kept because newer here)
    """

    def put(one):
        target = root / one["path"]
        outcome = "written"
        if target.is_file():
            if target.stat().st_size == one["size"] and digest_of(target) == one["sha256"]:
                return "same"
            if target.stat().st_mtime > one["mtime"]:
                return "newer"
            saved = aside / one["path"]
            saved.parent.mkdir(parents=True, exist_ok=True)
            shutil.move(target, saved)
            outcome = "replaced"
        if copy_checked(object_path(folder, one["sha256"]), target) != one["sha256"]:
            raise Refused(f"the stored copy of {one['path']} is damaged; copy the export again")
        os.utime(target, (one["mtime"], one["mtime"]))
        return outcome

    with concurrent.futures.ThreadPoolExecutor(WORKERS) as pool:
        outcomes = list(pool.map(put, files))
    return tuple(outcomes.count(kind) for kind in ("written", "replaced", "newer"))


def describe_files(counts, aside):
    """The outcome of put_files in words."""
    written, replaced, newer = counts
    text = f"{written} file(s) written"
    if replaced:
        text += f", {replaced} replaced (old versions in {aside})"
    if newer:
        text += f", {newer} kept because newer here"
    return text


def import_branches(repository, entry):
    """Create the branches that came without a worktree; report one that differs here."""
    for name, head in entry["branches"].items():
        here = commit_of(repository, f"refs/heads/{name}")
        if not here:
            git(repository, "update-ref", f"refs/heads/{name}", head)
            print(f"  branch {name}: created")
        elif name != entry["main"] and not is_ancestor(repository, head, here):
            print(f"  branch {name}: differs here, left alone; the incoming one is {IN}/branch/{name}")


def import_repository(repository, entry, folder, aside, tickets, overwrite, seed):
    """Bring one repository's checkouts over; return the lines of what was refused."""
    receive(repository, entry, folder)
    ledger = read_json(ledger_path(repository), {})
    refused = []
    for item in entry["checkouts"]:
        if not wanted_branch(item["branch"], tickets) or (tickets and not item["slot"]):
            continue
        root = repository / item["slot"]
        label = item["slot"] or "main checkout"
        try:
            action, why = decide(repository, item, ledger, bool(tickets), overwrite)
            if action == "refuse":
                raise Refused(why)
            if action == "make":
                make_worktree(repository, item)
            elif action == "replace":
                number = snapshots.save(root, "before ixd wt import")
                if number is None:
                    raise Refused("its present state could not be saved first")
                why += f"; before it: snapshot #{number}"
            if action != "keep":
                put_state(root, item)
                for key in (worktree.BASE_KEY, worktree.FORK_KEY):
                    if item[key] and item["slot"]:
                        git(repository, "config", f"branch.{item['branch']}.{key}", item[key])
            files = ""
            if root.exists():
                counts = put_files(folder, root, item["files"], aside / repository.name / item["slot"])
                files = "; " + describe_files(counts, aside)
            if action != "keep" or why == "already the same":
                ledger[item["key"]] = [*item["history"], item["state"]]
                write_json(ledger_path(repository), ledger)
            print(f"  {label}: {action}: {why}{files}")
            if action == "make" and seed:
                worktree.seed_environment(root)
        except (Refused, OSError, SystemExit) as reason:
            refused.append(f"{repository.name} {label}: {reason}")
            print(f"  {label}: REFUSED: {reason}")
    if not tickets:
        import_branches(repository, entry)
    return refused


def report_gone(repository, entry):
    """Name the worktrees here that were transferred before and are not in this export."""
    incoming = {item["key"] for item in entry["checkouts"]}
    ledger = read_json(ledger_path(repository), {})
    for path, branch in linked_worktrees(repository):
        key = f"wt/{branch}"
        if key in ledger and key not in incoming:
            print(f"  {path.name}: still here, not on the other machine any more (landed or archived there?)")


def plan_import(home, manifest, tickets, overwrite):
    """Print what an import would do, as far as it can be told without fetching."""
    for name, entry in manifest["repositories"].items():
        repository = home / name
        there = (repository / ".git").exists()
        print(
            f"== {name}"
            + ("" if there else ": not here, would be " + ("cloned" if entry["thin"] else "made"))
        )
        ledger = read_json(ledger_path(repository), {}) if there else {}
        for item in entry["checkouts"]:
            if not wanted_branch(item["branch"], tickets) or (tickets and not item["slot"]):
                continue
            action, why = "make", "new here"
            if there:
                known = commit_of(repository, item["state"]) and commit_of(repository, item["head"])
                if known or not (repository / item["slot"] / ".git").exists():
                    action, why = decide(repository, item, ledger, bool(tickets), overwrite)
                elif state_commit(repository / item["slot"])[0] in item["history"]:
                    action, why = "replace", "unchanged here since a transfer"
                else:
                    action, why = "undecided", "depends on commits only the bundle has"
            print(f"  {item['slot'] or 'main checkout'}: {action}: {why}")


def import_export(source, tickets=(), overwrite=False, seed=True, dry_run=False):
    """Recreate an export's state on this machine; see the module docstring.

    :param source: the export folder
    :param tickets: bring only these worktrees
    :param overwrite: take the export's version of work changed on both machines
    :param seed: create the environment of each new worktree, as wt new does
    :param dry_run: print the decisions and change nothing
    :return: the exit code, 1 when something was refused
    """
    folder = Path(source).expanduser().resolve()
    manifest = open_export(folder)
    home = repo_home()
    tickets = {ticket.strip().lower() for ticket in tickets}
    present = {one["branch"].lower() for e in manifest["repositories"].values() for one in e["checkouts"]}
    if tickets - present:
        raise SystemExit(f"not in this export: {', '.join(sorted(tickets - present))}")
    print(f"export of {manifest['machine']}, {manifest['created']}, into {home}")
    if dry_run:
        plan_import(home, manifest, tickets, overwrite)
        print("dry run: nothing was changed")
        return 0
    stamp = datetime.datetime.now().strftime("%Y%m%d-%H%M%S")
    aside = home / ".ixd-replaced" / stamp
    needed = sum(
        one["size"]
        for entry in manifest["repositories"].values()
        for item in entry["checkouts"]
        if wanted_branch(item["branch"], tickets)
        for one in item["files"]
    )
    needed += sum(one["size"] for files in manifest["folders"].values() for one in files)
    require_space(home, needed, "the import")
    refused = []
    for name, entry in manifest["repositories"].items():
        print(f"== {name}")
        try:
            refused += import_repository(home / name, entry, folder, aside, tickets, overwrite, seed)
            if not manifest["partial"] and not tickets:
                report_gone(home / name, entry)
        except (Refused, OSError) as reason:
            refused.append(f"{name}: {reason}")
            print(f"  REFUSED: {reason}")
    if not tickets:
        places = outside_folders(read_json(CONFIG))
        for name, files in manifest["folders"].items():
            if name not in places:
                refused.append(f"{name}: not in this machine's transfer.json")
                continue
            try:
                counts = put_files(folder, places[name], files, aside / name)
                print(f"== {name}: {places[name]}: {describe_files(counts, aside)}")
            except (Refused, OSError) as reason:
                refused.append(f"{name}: {reason}")
    for line in refused:
        print(f"REFUSED  {line}")
    print("import finished" + (f", {len(refused)} refused" if refused else ", every state and file checked"))
    return 1 if refused else 0
