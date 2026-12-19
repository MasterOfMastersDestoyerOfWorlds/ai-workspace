"""Relocate registered worktrees in ticket groups, retaining old environment paths."""

from collections import defaultdict
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import subprocess
import uuid

from . import paths, snapshots

OLD, NEW = paths.WORKTREE_DIRS


def git(root, *args):
    result = subprocess.run(["git", "--no-optional-locks", "-C", str(root), *args], capture_output=True)
    if result.returncode:
        raise RuntimeError(f"{root}: {result.stderr.decode(errors='replace').strip() or args}")
    return result.stdout


def inventory(roots):
    groups = defaultdict(list)
    for root in roots:
        listing = git(root, "worktree", "list", "--porcelain", "-z")
        for record in listing.split(b"\0\0"):
            if not record:
                continue
            lines = record.decode("utf-8").split("\0")
            source = Path(lines[0].removeprefix("worktree "))
            if source.parent != root / OLD:
                continue
            problem = next((s for s in lines if s.startswith(("locked", "prunable"))), "")
            groups[source.name].append((root, problem))
    return groups


def preflight(root, name, problem):
    source, target = root / OLD / name, root / NEW / name
    if problem or not (source / ".git").is_file() or source.resolve() != source:
        raise RuntimeError(f"{source}: {problem or 'missing or redirected checkout'}")
    if target.resolve() != target or os.path.lexists(target):
        raise RuntimeError(f"{target}: destination occupied or redirected")
    if Path(git(source, "rev-parse", "--show-toplevel").decode().strip()) != source:
        raise RuntimeError(f"{source}: unexpected Git root")
    git(root, "check-ignore", "-q", f"{NEW.as_posix()}/{name}/probe")
    metadata = Path(git(source, "rev-parse", "--absolute-git-dir").decode().strip())
    if not metadata.resolve().is_relative_to((root / ".git/worktrees").resolve()):
        raise RuntimeError(f"{source}: unexpected Git metadata")
    for marker in (
        "index.lock",
        "rebase-apply",
        "rebase-merge",
        "MERGE_HEAD",
        "CHERRY_PICK_HEAD",
        "sequencer",
    ):
        if (metadata / marker).exists():
            raise RuntimeError(f"{source}: {marker} present")
    return source, target


def state(folder):
    """Hash the index, HEAD, status and raw bytes of changed files, including untracked files."""
    status = git(folder, "status", "--porcelain=v1", "-z", "-uall", "--no-renames")
    changes = hashlib.sha256(status)
    for record in status.split(b"\0"):
        if not record:
            continue
        path = folder / record[3:].decode("utf-8")
        if path.is_symlink():
            changes.update(os.fsencode(os.readlink(path)))
        elif path.is_file():
            with path.open("rb") as stream:
                changes.update(hashlib.file_digest(stream, "sha256").digest())
        elif path.exists():
            raise RuntimeError(f"Inspect nested checkout before moving: {path}")
    stat = folder.stat()
    return dict(
        identity=(stat.st_dev, stat.st_ino),
        branch=snapshots.branch_of(folder),
        head=git(folder, "rev-parse", "HEAD").decode().strip(),
        index=hashlib.sha256(git(folder, "ls-files", "--stage", "-z")).hexdigest(),
        changes=changes.hexdigest(),
        files=status.count(b"\0"),
    )


def link(source, target):
    if os.name == "nt":
        import _winapi

        temporary = source.with_name(f".ixd-link-{uuid.uuid4().hex}")
        try:
            _winapi.CreateJunction(str(target), str(temporary))
            temporary.rename(source)
        finally:
            if os.path.lexists(temporary):
                temporary.rmdir()
    else:
        source.symlink_to(target, target_is_directory=True)
    if source.resolve() != target:
        raise RuntimeError(f"Invalid compatibility link: {source}")


def unlink_alias(target):
    """Remove only a link pointing to the matching new slot, never a directory tree."""
    if target.parent.parts[-2:] != NEW.parts:
        return
    source = target.parents[2] / OLD / target.name
    if not os.path.lexists(source):
        return
    try:
        destination = Path(os.readlink(source).removeprefix("\\\\?\\"))
    except OSError:
        return
    if destination != target:
        return
    if source.is_symlink():
        source.unlink()
    elif os.name == "nt":
        source.rmdir()


def relocate(pairs, log):
    saved = {}
    for source, target in pairs:
        before = state(source)
        if before["branch"]:
            number = snapshots.save(source, "before ixd worktree migration")
            if number is None:
                raise RuntimeError(f"{source}: could not confirm recovery snapshot")
        elif before["files"]:
            raise RuntimeError(f"{source}: detached checkout has changes")
        else:
            number = None
        saved[source] = before
        log("prepared", source=str(source), target=str(target), snapshot=number, **before)
    moved = []
    try:
        for source, target in pairs:
            target.parent.mkdir(parents=True, exist_ok=True)
            if os.path.lexists(target) or state(source) != saved[source]:
                raise RuntimeError(f"{source}: path or contents changed after snapshot")
            git(source.parents[2], "worktree", "move", str(source), str(target))
            moved.append((source, target))
            link(source, target)
            if state(target) != saved[source]:
                raise RuntimeError(f"{target}: checkout changed during move")
            if Path(git(target, "rev-parse", "--show-toplevel").decode().strip()) != target:
                raise RuntimeError(f"{target}: Git root mismatch")
            log("verified", target=str(target))
    except BaseException:
        for source, target in reversed(moved):
            try:
                unlink_alias(target)
                if os.path.lexists(source):
                    raise RuntimeError(f"Original location now occupied: {source}")
                git(source.parents[2], "worktree", "move", str(target), str(source))
                if state(source) != saved[source]:
                    raise RuntimeError(f"Files changed during rollback: {source}")
                log("rolled back", source=str(source))
            except (RuntimeError, OSError) as error:
                log("recovery needed", target=str(target), error=str(error))
                print(f"Recovery needed: {target}: {error}")
        raise


def run(roots, ticket, dry_run, report_dir, exclude=()):
    groups = inventory(roots)
    if ticket and ticket not in groups:
        raise SystemExit(f"No registered legacy worktree for {ticket}")
    selected = [ticket] if ticket else sorted(groups.keys() - {name.lower() for name in exclude})
    report_dir.mkdir(parents=True, exist_ok=True)
    report = report_dir / (datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S.%fZ") + ".jsonl")
    print(f"Report: {report}", flush=True)
    count = failed = 0
    with report.open("x", encoding="utf-8") as stream:

        def log(event, **details):
            print(json.dumps(dict(event=event, **details)), file=stream, flush=True)

        for name in selected:
            try:
                pairs = [preflight(root, name, problem) for root, problem in groups[name]]
                if dry_run:
                    for source, target in pairs:
                        log("planned", source=str(source), target=str(target))
                else:
                    relocate(pairs, log)
                count += len(pairs)
                print(f"{'planned' if dry_run else 'verified'} {name}: {len(pairs)}", flush=True)
            except (OSError, RuntimeError) as error:
                log("blocked", ticket=name, error=str(error))
                print(f"blocked {name}: {error}", flush=True)
                failed += 1
                if not dry_run:
                    break
    print(f"{count} worktrees {'planned' if dry_run else 'verified'}, {failed} groups blocked")
    return int(bool(failed))
