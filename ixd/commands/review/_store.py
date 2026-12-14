"""The stored results the review page reads, written by the steps that produce them.

Everything on a review page that comes from a check (the diff's boundaries, the repeated-edit
clusters, the files to read first, the worktree's distance from its base and last agent note, the
stack, a film ticket's reference comparison, whether the film site answers the page's links, and
the REVIEW list's integrity) costs seconds of git and transcript reading. It is computed when its
inputs are written, by ``ixd wt done`` and ``ixd review --refresh``, and kept in the page cache:

* ``<ID>.record.json`` beside ``<ID>.html``: one ticket's sections, as rendered HTML, with a
  stamp of each of its worktrees as they stood when it was written;
* ``review-list.json``: the REVIEW list's problems (``review_integrity.problems``) and the
  tickets that were in REVIEW, so a ticket marked, landed or archived since shows it stale.

``ixd review`` only reads these and renders. A stamp is read from the filesystem alone, never
from git: the worktree's HEAD commit (from its ``.git`` files), the newest snapshot the snapshot
hook took of its branch, and the modification time and size of every file the change held and of
the folders holding them. When any of those differs from the stored stamp the page shows the stored
result marked stale, with the command that recomputes it; it never recomputes on a read. Files the
measurements, launch verdict and screenshots come from are read directly: they are stored results
already, written by the agent, ``wt launch-check`` and ``wt done``.
"""

import json
import os
import re
import time
from pathlib import Path

from ... import worktree as wt

RECORD_VERSION = 1
RECORD_SUFFIX = ".record.json"
LIST_FILE = "review-list.json"
PORCELAIN_PATH = re.compile(r"^.. (?:.* -> )?(.+)$")
SNAPSHOT_ROOT = "refs/snapshots"
IGNORED_PREFIX = "tmp/"
STALE_FILES_SHOWN = 5


def cache_dir():
    """The page cache: ``$XDG_CACHE_HOME/ixd/review``."""
    return Path(os.environ.get("XDG_CACHE_HOME") or Path.home() / ".cache") / "ixd" / "review"


def record_path(ticket_id):
    """Where one ticket's stored results live."""
    return cache_dir() / f"{ticket_id.upper()}{RECORD_SUFFIX}"


def git_dirs(path):
    """(the worktree's own git directory, the repository's common one), read from ``.git`` files.

    :param path: a linked worktree
    :return: two Paths, or None when ``.git`` is not a linked worktree's pointer file
    """
    pointer = path / ".git"
    if not pointer.is_file():
        return None
    text = pointer.read_text(encoding="utf-8").strip()
    if not text.startswith("gitdir:"):
        return None
    own = Path(text.removeprefix("gitdir:").strip())
    own = own if own.is_absolute() else (path / own)
    common_file = own / "commondir"
    common = own
    if common_file.is_file():
        relative = Path(common_file.read_text(encoding="utf-8").strip())
        common = relative if relative.is_absolute() else own / relative
    return own.resolve(), common.resolve()


def packed_refs(common, prefix):
    """{ref: commit} of the packed refs under a prefix."""
    found = {}
    packed = common / "packed-refs"
    if not packed.is_file():
        return found
    for line in packed.read_text(encoding="utf-8", errors="replace").splitlines():
        commit, _, ref = line.partition(" ")
        if ref.startswith(prefix):
            found[ref] = commit
    return found


def head_commit(own, common):
    """The commit HEAD names, read from the ref files; the symbolic ref itself when it is unborn."""
    head = (own / "HEAD").read_text(encoding="utf-8").strip()
    if not head.startswith("ref:"):
        return head
    ref = head.removeprefix("ref:").strip()
    loose = common / ref
    if loose.is_file():
        return loose.read_text(encoding="utf-8").strip()
    return packed_refs(common, ref).get(ref, ref)


def newest_snapshot(common, branch):
    """The highest snapshot number the snapshot hook gave this branch, or 0."""
    numbers = [0]
    loose = common / SNAPSHOT_ROOT / branch
    if loose.is_dir():
        numbers += [int(entry.name) for entry in os.scandir(loose) if entry.name.isdigit()]
    prefix = f"{SNAPSHOT_ROOT}/{branch}/"
    numbers += [
        int(ref.rsplit("/", 1)[-1]) for ref in packed_refs(common, prefix) if ref.rsplit("/", 1)[-1].isdigit()
    ]
    return max(numbers)


def file_state(file):
    """[modification time in ns, size] of a file or folder, or None when it is gone."""
    try:
        status = file.stat()
    except OSError:
        return None
    return [status.st_mtime_ns, status.st_size if file.is_file() else 0]


def changed_paths(path):
    """The files a worktree's change holds now, relative and forward-slashed, ``tmp/`` left out.

    Run by the writer only: it is one ``git status``, which a read never runs.
    """
    listing = wt.git(path, "status", "--porcelain", "-uall", check=False)
    found = []
    for line in listing.splitlines():
        match = PORCELAIN_PATH.match(line)
        if match:
            name = match.group(1).strip().strip('"')
            if not name.startswith(IGNORED_PREFIX):
                found.append(name)
    return sorted(set(found))


def stamp(path, files):
    """What a worktree looks like now, read from the filesystem alone.

    :param path: the worktree
    :param files: the change's files, relative to it
    :return: a JSON-able dict; two equal stamps mean nothing the page reads changed
    """
    dirs = git_dirs(path)
    branch = path.name
    head, snapshot = None, 0
    if dirs is not None:
        own, common = dirs
        try:
            head = head_commit(own, common)
        except OSError:
            head = None
        snapshot = newest_snapshot(common, branch)
    folders = sorted({str(Path(name).parent).replace("\\", "/") for name in files})
    return {
        "head": head,
        "snapshot": snapshot,
        "files": {name: file_state(path / name) for name in files},
        "folders": {name: file_state(path / name) for name in folders},
    }


def stale_reasons(stored):
    """Why a stored stamp no longer matches its worktree, as short sentences; empty when it does.

    :param stored: {"path": worktree, "stamp": stamp()} as the record keeps it
    """
    path = Path(stored["path"])
    if not path.is_dir():
        return [f"{path.name}'s worktree is gone"]
    old = stored["stamp"]
    now = stamp(path, list(old.get("files", {})))
    reasons = []
    if now["head"] != old.get("head"):
        reasons.append(f"{path.name}: HEAD moved")
    if now["snapshot"] != old.get("snapshot"):
        reasons.append(f"{path.name}: edited since (snapshot {old.get('snapshot')} -> {now['snapshot']})")
    changed = [name for name, state in now["files"].items() if state != old["files"].get(name)]
    if changed:
        shown = ", ".join(changed[:STALE_FILES_SHOWN]) + (" ..." if len(changed) > STALE_FILES_SHOWN else "")
        reasons.append(f"{path.name}: {len(changed)} changed file(s) touched since ({shown})")
    folders = [name for name, state in old.get("folders", {}).items() if file_state(path / name) != state]
    if folders and not changed:
        reasons.append(f"{path.name}: files added or removed in {', '.join(folders[:STALE_FILES_SHOWN])}")
    return reasons


def write_json(file, document):
    """Write a JSON document atomically, so a reader never sees half of it."""
    file.parent.mkdir(parents=True, exist_ok=True)
    scratch = file.with_suffix(file.suffix + ".tmp")
    scratch.write_text(json.dumps(document, indent=1), encoding="utf-8")
    os.replace(scratch, file)


def read_json(file):
    """A stored JSON document, or None when it is missing or does not read."""
    try:
        return json.loads(file.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def read_record(ticket_id):
    """One ticket's stored results, with ``stale`` (a list of reasons) filled in, or None.

    A record written by another version of this module counts as missing.
    """
    record = read_json(record_path(ticket_id))
    if not isinstance(record, dict) or record.get("version") != RECORD_VERSION:
        return None
    record["stale"] = [reason for stored in record.get("worktrees", []) for reason in stale_reasons(stored)]
    return record


def age(seconds_since_epoch):
    """A stored time as the page and the console say it: local time and how long ago."""
    ago = max(0, time.time() - (seconds_since_epoch or 0))
    span = f"{int(ago)} s" if ago < 120 else f"{int(ago // 60)} min" if ago < 7200 else f"{ago / 3600:.1f} h"
    stamp_text = time.strftime("%Y-%m-%d %H:%M", time.localtime(seconds_since_epoch or 0))
    return f"{stamp_text}, {span} ago"


def stamps(places):
    """A stamp of each worktree as it stands now, the change's files read with one ``git status``.

    :param places: the worktrees the results are read from
    :return: [{"path", "stamp"}], as the record keeps them
    """
    return [{"path": str(place), "stamp": stamp(place, changed_paths(place))} for place in places]


def write_record(ticket_id, by, document, worktrees):
    """Store one ticket's results with the stamps taken before they were computed.

    :param ticket_id: the ticket
    :param by: the step writing it, which the page names
    :param document: the results, rendered
    :param worktrees: ``stamps()`` of the worktrees the results were read from
    """
    write_json(
        record_path(ticket_id),
        {
            "version": RECORD_VERSION,
            "ticket": ticket_id.upper(),
            "written": time.time(),
            "by": by,
            "worktrees": worktrees,
            **document,
        },
    )


def write_list(by, problems, review_ids):
    """Store the REVIEW list's integrity problems and the tickets that were in REVIEW then."""
    write_json(
        cache_dir() / LIST_FILE,
        {"written": time.time(), "by": by, "problems": problems, "review": sorted(review_ids)},
    )


def ticket_files_since(moment):
    """The store's ticket files modified after a time: a directory scan, reading none of them."""
    found = []
    for folder in ("content", "done"):
        root = wt.TICKET_REPO / folder
        if not root.is_dir():
            continue
        for epic in os.scandir(root):
            if epic.is_dir():
                found += [
                    Path(entry.path)
                    for entry in os.scandir(epic.path)
                    if entry.name.endswith(".json") and entry.stat().st_mtime > moment
                ]
    return found


def moved_in_or_out(files, review_ids):
    """The ids among these ticket files that entered or left REVIEW against the stored list."""
    moved = []
    for file in files:
        ticket = read_json(file)
        if not isinstance(ticket, dict):
            continue
        ticket_id = str(ticket.get("id", file.stem)).upper()
        if (str(ticket.get("status", "")).upper() == "REVIEW") != (ticket_id in review_ids):
            moved.append(ticket_id)
    return moved


def read_list():
    """(problems, written time, writer, tickets that entered or left REVIEW since) of the stored
    REVIEW list check, or None when it was never written.

    Only the ticket files modified since it was written are read, to see whether one was marked,
    landed or archived since; a worktree removed without its ticket changing is not noticed.
    """
    stored = read_json(cache_dir() / LIST_FILE)
    if not isinstance(stored, dict):
        return None
    written = stored.get("written") or 0
    moved = moved_in_or_out(ticket_files_since(written), set(stored.get("review") or []))
    return stored.get("problems") or [], written, stored.get("by", "?"), sorted(moved)
