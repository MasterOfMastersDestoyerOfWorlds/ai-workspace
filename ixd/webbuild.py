"""The web (TeaVM) build gate of ``ixd wt done``: refuse the errors a diff adds to the web bundle.

``ixdar-cli teavm-build`` packages the web bundle on a JDK 25. TeaVM reports a method it cannot
compile (a parallel stream, a ``ConcurrentLinkedQueue``) as an ``[ERROR]`` line followed by the
call path that reaches it, then writes a stub ``classes.js`` and lets Maven succeed, so a ticket
can pass the desktop build and break the web one without a word. This gate builds the bundle in
the worktree and refuses on the errors the diff adds.

When it runs. Only for a Maven worktree whose diff touches ``ixdar-app/src/main``; any other
change cannot alter what TeaVM reaches.

What counts. Master may itself fail the web build, so the gate compares the worktree's errors
with master's. An error is identified by its message and the first frame of its call path that is
our code (``ixdar.*``), by class and method without the line number, so lines that shift in an
edit do not look new. The two are compared as multisets: one more error at a place master already
has one is an addition too. Only the additions refuse; once master builds clean its set is empty
and any error refuses.

Master's side. A worktree that builds with no error cannot have added one, so master is left alone.
Otherwise it builds in the perf baseline checkout (``.ixd/worktrees/.perf-baseline``,
under its lock, moved to master's commit by ``perf.prepare_baseline``) once per master commit,
and its error set is cached in ``~/.cache/ixd/teavm-baseline/<master commit>.json``; a later
ticket on the same master only builds its own worktree. A master build that failed without
reporting any ``[ERROR]`` line is not cached.
"""

import json
import re
import subprocess
import time
from collections import Counter
from dataclasses import dataclass, field
from pathlib import Path

from . import offload, perf, worktree

APP_SOURCE = "ixdar-app/src/main"
CACHE_DIR = Path.home() / ".cache" / "ixd" / "teavm-baseline"
BUILD_LOG = Path("ixdar-app") / "target" / "teavm-build.log"
COMMAND = ["uv", "run", "ixdar-cli", "teavm-build"]
ERROR_MARKER = "[ERROR]"
FRAME = re.compile(r"^\s+at (\S+)\((.*)\)\s*$")
OUR_CODE = "ixdar."
# Maven's own closing lines after a failed goal, which name no TeaVM error.
MAVEN_NOISE = ("Failed to execute goal", "For more information", "Re-run Maven", "To see the full stack")
PATH_SHOWN = 8
TAIL = 3000


@dataclass
class WebError:
    """One TeaVM ``[ERROR]``: its message and the call path TeaVM printed under it."""

    message: str
    frames: list = field(default_factory=list)

    def first_ours(self):
        """The first frame of the call path that is our code, or None."""
        return next((frame for frame in self.frames if frame.startswith(OUR_CODE)), None)

    def key(self):
        """What identifies the error across builds: message and our first frame without its line."""
        ours = self.first_ours()
        return (self.message, ours.split("(")[0] if ours else "")

    def describe(self):
        """The error as the refusal prints it: the message, our first frame, the path to it."""
        ours = self.first_ours() or "no frame of ours in the call path"
        path = "".join(f"\n      at {frame}" for frame in self.frames[:PATH_SHOWN])
        more = len(self.frames) - PATH_SHOWN
        return f"{self.message}\n    first frame of ours: {ours}\n    call path:{path}" + (
            f"\n      ... {more} more" if more > 0 else ""
        )


def parse_errors(text):
    """The ``[ERROR]`` entries of a build log, each with the frames printed under it.

    :param text: the log of ``ixdar-cli teavm-build``
    :return: the :class:`WebError` list, Maven's closing lines left out
    """
    errors = []
    current = None
    for line in text.splitlines():
        if ERROR_MARKER in line:
            message = line.split(ERROR_MARKER, 1)[1].strip()
            current = None
            if message and not message.startswith("->") and not any(n in message for n in MAVEN_NOISE):
                current = WebError(message)
                errors.append(current)
            continue
        frame = FRAME.match(line)
        if frame and current is not None:
            current.frames.append(f"{frame.group(1)}({frame.group(2)})")
        elif current is not None and line.strip():
            current = None
    return errors


@dataclass
class Build:
    """One ``teavm-build`` run: the TeaVM errors it reported and whether Maven itself failed.

    ``teavm-build`` exits 1 on any ``[ERROR]`` line, so the exit code alone says nothing; a Maven
    failure (a compile or checkstyle error, ``BUILD FAILURE`` in the log) is a different refusal.
    """

    errors: list
    code: int
    maven_failed: bool
    tail: str

    def broken(self):
        """Whether the run failed for a reason other than TeaVM errors."""
        return self.maven_failed or (self.code != 0 and not self.errors)


def web_sources_changed(path, commit):
    """The files the worktree changes from ``commit`` under ``ixdar-app/src/main``.

    :param path: the worktree directory
    :param commit: master's commit
    :return: repository-relative paths
    """
    return [name for name in perf.main_sources_changed(path, commit) if name.startswith(APP_SOURCE)]


def build(directory, log, host="local"):
    """Run ``ixdar-cli teavm-build`` in a checkout and read its errors.

    :param directory: the checkout
    :param log: where the combined output is kept
    :return: the :class:`Build`
    """
    result = (
        offload.run(directory, host, "web", COMMAND)
        if host != "local"
        else subprocess.run(
            worktree.resolved(COMMAND),
            cwd=str(directory),
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
        )
    )
    output = result.stdout + result.stderr
    log.parent.mkdir(parents=True, exist_ok=True)
    log.write_text(output, encoding="utf-8")
    maven_log = directory / BUILD_LOG
    text = maven_log.read_text(encoding="utf-8", errors="replace") if maven_log.is_file() else output
    return Build(parse_errors(text), result.returncode, "BUILD FAILURE" in text, output.strip()[-TAIL:])


def master_errors(path, commit, host="local"):
    """Master's web errors, from the cache or built once in the baseline checkout.

    :param path: the worktree, which names the repository
    :param commit: master's current commit
    :return: (the errors, "cached" or "built", seconds spent)
    """
    cache_dir = CACHE_DIR if host == "local" else CACHE_DIR / host
    cache = cache_dir / f"{commit}.json"
    try:
        entries = json.loads(cache.read_text(encoding="utf-8"))
        return [WebError(**entry) for entry in entries], "cached", 0.0
    except (OSError, ValueError, TypeError):
        pass
    started = time.monotonic()
    slot = perf.baseline_path(path)
    with perf.BaselineLock(slot):
        perf.prepare_baseline(path, commit)
        print(f"== web build: building master {commit[:8]} once for its error set")
        built = build(slot, slot / "tmp" / "teavm-build-master.log", host)
    seconds = time.monotonic() - started
    if built.broken():
        raise SystemExit(
            f"web build: master {commit[:8]} fails teavm-build in Maven with no TeaVM error set to "
            f"compare against (exit {built.code}); nothing marked.\n{built.tail}"
        )
    errors = built.errors
    cache_dir.mkdir(parents=True, exist_ok=True)
    cache.write_text(
        json.dumps([{"message": e.message, "frames": e.frames} for e in errors], indent=1) + "\n",
        encoding="utf-8",
    )
    return errors, "built", seconds


def added_errors(current, master):
    """The errors the worktree has that master does not, counted per identity.

    :param current: the worktree's errors
    :param master: master's errors
    :return: the surplus errors, in the worktree's order
    """
    allowance = Counter(error.key() for error in master)
    added = []
    for error in current:
        if allowance[error.key()] > 0:
            allowance[error.key()] -= 1
        else:
            added.append(error)
    return added


def require_web_build(path, branch, host="local"):
    """Refuse a diff that adds a web (TeaVM) build error; skip one that cannot affect the bundle.

    :param path: the worktree directory
    :param branch: its branch
    """
    if not (path / "pom.xml").exists():
        print("== web build: no pom.xml here (not a Maven project), skipped")
        return
    commit = worktree.git(path, "rev-parse", worktree.main_branch_of(path))
    touched = web_sources_changed(path, commit)
    if not touched:
        print(f"== web build: the diff changes nothing under {APP_SOURCE}, skipped")
        return
    started = time.monotonic()
    print(f"== web build: {len(touched)} file(s) under {APP_SOURCE} changed; building the web bundle")
    built = build(path, path / "tmp" / f"{branch}-teavm-build.log", host)
    own = time.monotonic() - started
    if built.broken():
        raise SystemExit(
            f"web build failed in Maven (exit {built.code}), which is not a TeaVM error; nothing "
            f"marked. Full log: tmp/{branch}-teavm-build.log\n{built.tail}"
        )
    errors = built.errors
    if not errors:
        print(f"== web build: 0 error(s), so master is not built to compare; the gate added {own:.0f}s")
        return
    master, source, master_seconds = master_errors(path, commit, host)
    added = added_errors(errors, master)
    total = time.monotonic() - started
    timing = (
        f"the gate added {total:.0f}s (worktree build {own:.0f}s, master's error set {source}"
        + (f", {master_seconds:.0f}s" if source == "built" else "")
        + ")"
    )
    if added:
        listing = "\n".join(f"  {error.describe()}" for error in added)
        raise SystemExit(
            f"web build: the diff adds {len(added)} TeaVM error(s) master {commit[:8]} "
            f"({len(master)} error(s)) does not have; nothing marked. {timing}\n{listing}\n"
            f"The web bundle cannot compile that method; use what TeaVM's class library has "
            f"(a sequential stream, ArrayList, ...). Full log: tmp/{branch}-teavm-build.log"
        )
    print(f"== web build: {len(errors)} error(s), none added to master's {len(master)}; {timing}")
