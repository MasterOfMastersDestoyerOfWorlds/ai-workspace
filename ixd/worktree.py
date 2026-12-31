"""Git actions that are safe inside a linked worktree, and nothing else.

This is what the `ixd wt` subcommands are built from. The Claude permission deny list blocks
`git add`, `git commit`, `git merge` and friends everywhere so agents can never touch the main
branch, and these functions are the one allow-listed door. They act only on a *linked* worktree,
never the main checkout, whose HEAD is a branch other than the main branch, and they only ever move
that branch.

The proposal includes local commits and working tree edits since the fork. `sync` rebases
local commits and temporarily parks loose edits in a separate commit. A conflicted replay leaves the rebase in
progress with the conflicting files listed, for `continue` or `abort`. Nothing here checks out,
pushes, or writes to the main branch, and tmp/ is never staged or committed.

Works on Linux, macOS and Windows.
"""

import datetime
import json
import os
import re
import shutil
import subprocess
import tempfile
import uuid
from pathlib import Path

from . import machine
from .paths import WORKTREE_DIRS, repo_home, worktree_slot

PARK_MESSAGE = "ixd wt: parked working tree (temporary)"
# git config keys under branch.<name> recording a stacked worktree's base branch and fork commit.
BASE_KEY = "ixdbase"
FORK_KEY = "ixdfork"
CODE_ROOT = repo_home()
TICKET_REPO = CODE_ROOT / "ixdar-tickets"
# Repositories that other repositories build on, in the order a ticket spanning them lands: the
# film repository's models call the Ixdar nodes, so Ixdar's main branch moves first.
LAND_ORDER = ("Ixdar", "cromwell_movie")
TRANSCRIPT_ROOT = Path.home() / ".claude" / "projects"
WORKTREE_NAME = re.compile(r"^[a-z0-9][a-z0-9._-]*$")
TICKET_ENTRY_NAME = re.compile(r"^\s*([A-Za-z]+)-\d+\b")
# The same vmArgs the hand-written entries in Ixdar's launch.json carry, so an agent's entry runs
# exactly like the user's own. No profiler agent: the app profiles itself (TOOL-61), because a
# -agentpath to a missing library stops the JVM, and async-profiler has no Windows build.
LAUNCH_VM_ARGS = (
    "-XX:ErrorFile=target/hs_err_pid%p.log -enableassertions "
    "-XX:+IgnoreUnrecognizedVMOptions -XstartOnFirstThread "
    "-Dsun.awt.noerasebackground=true -Dorg.lwjgl.util.DebugLoader=true"
)
LAUNCH_MAIN_CLASS = "ixdar.platform.gl.lwjgl.IxdarWindow"
# What marks the module a scene launches from and the one it runs in, for either Ixdar layout.
LAUNCH_MAIN_SOURCE = "src/main/java/ixdar/platform/gl/lwjgl/IxdarWindow.java"
SCENE_RESOURCES = "src/main/resources/glsl"
LEGACY_APP_MODULE = "ixdar-app"
# Ixdar's own script that points .profiler/libasyncProfiler at the installed async-profiler.
PROFILER_LINK_SCRIPT = "tools/link-profiler.sh"
SCREENSHOT_SUFFIXES = (".png", ".jpg", ".jpeg")
MIN_TRANSCRIPT_AGE = 120
# Fewer tool calls into a worktree than this is incidental: one `wt status` reaches that far.
MIN_WORKTREE_CALLS = 5
SUBAGENT_DIR = "subagents"
# The model name Claude Code puts on its own interruption notices, which are not the agent talking.
SYNTHETIC_MODEL = "<synthetic>"
# The tool a subagent delivers its report through; its ``message`` argument is the report.
HANDBACK_TOOL = "SubagentHandback"
# Tools that change a file. Writing into a worktree is what only the agent working there does.
WRITING_TOOLS = frozenset({"Edit", "Write", "MultiEdit", "NotebookEdit"})
NOTE_LINES = 8
NOTE_WIDTH = 160
# The whole reactor, never `-pl`: a module left out is resolved from ~/.m2, which every worktree
# shares at one version, so it would be whichever branch last installed it.
BUILD_COMMAND = ["mvn", "-q", "compile"]


def git(cwd, *args, check=True):
    # UTF-8 whatever the locale: a cp1252 decoder dies on a diff's UTF-8 bytes and leaves stdout None.
    result = subprocess.run(
        ["git", "-C", str(cwd), *args], capture_output=True, text=True, encoding="utf-8", errors="replace"
    )
    if check and result.returncode != 0:
        raise SystemExit(f"git {' '.join(args)} failed in {cwd}:\n{result.stderr.strip()}")
    return result.stdout.strip()


def current_checkout():
    """(toplevel, main checkout) of the repository containing the current directory, or None.

    Inside a linked worktree the main checkout is the directory holding the shared .git; in the
    main checkout the two are the same."""
    toplevel = subprocess.run(["git", "rev-parse", "--show-toplevel"], capture_output=True, text=True)
    common = subprocess.run(["git", "rev-parse", "--git-common-dir"], capture_output=True, text=True)
    if toplevel.returncode != 0 or common.returncode != 0:
        return None
    top = Path(toplevel.stdout.strip()).resolve()
    common_dir = Path(common.stdout.strip())
    common_dir = (Path.cwd() / common_dir).resolve() if not common_dir.is_absolute() else common_dir.resolve()
    return top, common_dir.parent


def ticket_repos(ticket):
    """The repositories a ticket's work happens in: its ``repo`` field, a name or a list of names.

    :param ticket: the ticket JSON, or None
    :return: the names in order, empty when the ticket names none
    """
    value = (ticket or {}).get("repo")
    names = [value] if isinstance(value, str) else list(value or [])
    return [name.strip() for name in names if isinstance(name, str) and name.strip()]


def search_roots(name, checkout):
    """The checkouts whose ``.ixd/worktrees`` may hold a bare worktree name, best first.

    A name that is a ticket's id looks in the repositories that ticket names, so the ticket decides
    where its worktree is; then the repository holding the current directory, then Ixdar.

    :param name: a bare worktree name such as ``craw-27``
    :param checkout: ``current_checkout()``'s result, or None
    :return: main checkout directories, without repeats
    """
    roots = [CODE_ROOT / repo for repo in ticket_repos(ticket_for(name))]
    if checkout:
        roots.append(checkout[1])
    roots.append(CODE_ROOT / "Ixdar")
    return list(dict.fromkeys(roots))


def ticket_worktrees(name, exclude=None):
    """Every live worktree named ``name`` in the repositories its ticket names.

    A ticket naming several repositories has one worktree in each, all on a branch of its name.

    :param name: the worktree and branch name, such as ``dsl-62``
    :param exclude: a worktree to leave out of the answer, such as the one just removed
    :return: worktree directories that hold a ``.git`` entry
    """
    found = []
    for repo in ticket_repos(ticket_for(name)):
        candidate = worktree_slot(CODE_ROOT / repo, name)
        if (candidate / ".git").exists() and candidate != exclude:
            found.append(candidate)
    return found


def ticket_group(path, branch):
    """The worktrees one land or archive of a ticket takes together, the repository others need first.

    A ticket naming several repositories has a worktree in each; the one given and every sibling
    still alive. A worktree whose ticket names no other live worktree is a group of one.

    :param path: the worktree the command was pointed at
    :param branch: its branch, which is the ticket's name
    :return: worktree directories ordered by ``LAND_ORDER`` (Ixdar before cromwell_movie), ``[path]`` alone
    """
    members = ticket_worktrees(branch)
    if path not in members or len(members) == 1:
        return [path]
    rank = {name: index for index, name in enumerate(LAND_ORDER)}
    return sorted(members, key=lambda one: rank.get(one.parent.parent.parent.name, len(rank)))


def shell_directory():
    """The directory the command was started in, even when it has since been deleted.

    A shell left inside a worktree that ``land`` removed has a current directory that no longer
    exists, so ``os.getcwd`` fails; the shell's own ``PWD`` still names it.

    :return: the directory, possibly one that no longer exists
    """
    try:
        return Path.cwd()
    except OSError:
        return Path(os.environ.get("PWD", "/"))


def enclosing_worktree_slot(directory):
    """The ``<repo>/.ixd/worktrees/<name>`` directory holding ``directory``, or None.

    :param directory: any path, existing or not
    :return: the slot directory, which may no longer be a worktree
    """
    parts = directory.absolute().parts
    for index in range(len(parts) - 2, 0, -1):
        if Path(*parts[index - 1 : index + 1]) in WORKTREE_DIRS:
            return Path(*parts[: index + 2])
    return None


def leftover_directory(name_or_path):
    """The worktree slot the command refers to when git no longer has a worktree there, or None.

    That is the state ``land`` or ``git worktree remove`` leaves when an editor keeps writing
    into the folder: a plain directory (or none at all) under ``.ixd/worktrees``, no ``.git``
    entry, and no line in ``git worktree list``.

    :param name_or_path: what the user passed, or "" for the current directory
    :return: (slot directory, main checkout), or None when it is a live worktree or no slot at all
    """
    if not name_or_path:
        slot = enclosing_worktree_slot(shell_directory())
    elif Path(name_or_path).is_absolute() or "/" in name_or_path:
        slot = enclosing_worktree_slot(Path(name_or_path))
    else:
        checkout = current_checkout()
        roots = search_roots(name_or_path, checkout)
        slots = [worktree_slot(root, name_or_path) for root in roots]
        slot = next((candidate for candidate in slots if candidate.is_dir()), None)
    if slot is None or (slot / ".git").exists():
        return None
    main_checkout = slot.parent.parent.parent
    if not (main_checkout / ".git").exists():
        return None
    listing = git(main_checkout, "worktree", "list", "--porcelain", check=False)
    if f"worktree {slot}" in listing.splitlines():
        return None
    return slot, main_checkout


def locate_worktree(name_or_path):
    """A bare name like ``craw-27`` resolves to ``<repo>/.ixd/worktrees/<name>`` of the first
    repository the ticket of that name names (its ``repo`` field), then of the repository containing
    the current directory (its main checkout, even when the current directory is inside another
    worktree), then REPO_HOME/Ixdar; a ticket naming several repositories is reached in the later
    ones by their worktree path, or by running from inside that worktree; a path is used as is; no
    argument means the worktree containing the current directory."""
    leftover = leftover_directory(name_or_path)
    if leftover is not None:
        slot, main_checkout = leftover
        raise SystemExit(
            f"{slot.name} is not a worktree any more: git has no worktree at {slot}, so it was "
            f"landed or removed and what is left is editor output. `ixd land {slot.name}` switches "
            f"VS Code back to {main_checkout} and deletes the folder."
        )
    checkout = current_checkout()
    if not name_or_path:
        if checkout is None:
            raise SystemExit("not inside a git worktree; name the worktree or run from inside it")
        return checkout[0]
    given = Path(name_or_path)
    if given.is_dir():
        return given.resolve()
    if checkout is not None:
        toplevel, main_checkout = checkout
        if toplevel.name == name_or_path and toplevel != main_checkout:
            return toplevel
    roots = search_roots(name_or_path, checkout)
    for root in roots:
        candidate = worktree_slot(root, name_or_path)
        if candidate.is_dir():
            return candidate.resolve()
    raise SystemExit(
        f"no worktree named {name_or_path!r} under "
        + " or ".join(str(r / folder) for r in roots for folder in WORKTREE_DIRS)
    )


def resolve_worktree(path, allow_rebase=False):
    """Return (worktree_path, branch, main_branch) or exit with a reason."""
    worktree = locate_worktree(path)
    if not worktree.is_dir():
        raise SystemExit(f"{worktree} is not a directory")
    inside = git(worktree, "rev-parse", "--is-inside-work-tree", check=False)
    if inside != "true":
        raise SystemExit(f"{worktree} is not inside a git work tree")
    toplevel = Path(git(worktree, "rev-parse", "--show-toplevel")).resolve()
    if toplevel != worktree:
        if not (worktree / ".git").exists():
            raise SystemExit(
                f"{worktree} is a leftover directory, not a worktree: git no longer knows it, so it "
                f"was landed or removed and the editor recreated its output. Delete it."
            )
        raise SystemExit(f"{worktree} is not a worktree root (root is {toplevel})")
    git_dir = Path(git(worktree, "rev-parse", "--absolute-git-dir")).resolve()
    common_dir = Path(git(worktree, "rev-parse", "--git-common-dir"))
    common_dir = (worktree / common_dir).resolve() if not common_dir.is_absolute() else common_dir.resolve()
    if git_dir == common_dir:
        raise SystemExit(
            f"{worktree} is the main checkout, refusing; this tool only acts on linked worktrees"
        )
    rebasing = (git_dir / "rebase-merge").exists() or (git_dir / "rebase-apply").exists()
    if rebasing:
        if not allow_rebase:
            raise SystemExit(f"{worktree} has a sync in progress; run `continue` or `abort` first")
        head_name = None
        for state_dir in ("rebase-merge", "rebase-apply"):
            candidate = git_dir / state_dir / "head-name"
            if candidate.exists():
                head_name = candidate.read_text(encoding="utf-8").strip()
        if not head_name:
            raise SystemExit(f"{worktree}: cannot read the branch of the sync in progress")
        branch = head_name.removeprefix("refs/heads/")
    else:
        branch = git(worktree, "symbolic-ref", "--quiet", "--short", "HEAD", check=False)
        if not branch:
            raise SystemExit(f"{worktree} has a detached HEAD, refusing")
    main_branch = main_branch_of(worktree)
    if branch == main_branch:
        raise SystemExit(f"{worktree} has the main branch {main_branch!r} checked out, refusing")
    return worktree, branch, base_branch_of(worktree, branch) or main_branch


def base_branch_of(worktree, branch):
    """The branch a stacked worktree sits on, while that branch still exists.

    ``wt new --base`` records it; once the base has landed and its branch is gone, the change
    replays onto the main branch like any other.

    :param worktree: any checkout of the repository
    :param branch: the stacked worktree's branch
    :return: the base branch name, or None for a worktree on the main branch
    """
    base = git(worktree, "config", "--get", f"branch.{branch}.{BASE_KEY}", check=False)
    if base and git(worktree, "rev-parse", "--verify", "--quiet", f"refs/heads/{base}", check=False):
        return base
    return None


def stack_fork_of(worktree, branch):
    """The commit a stacked worktree's own change starts from, or None when it is not stacked.

    It is the base's tip at the last sync, so a replay moves exactly this worktree's commits, even
    after the base was re-committed or squash-landed under a different hash.
    """
    return git(worktree, "config", "--get", f"branch.{branch}.{FORK_KEY}", check=False) or None


def main_branch_of(worktree):
    """The branch checked out in the main (first) worktree of this repository."""
    listing = git(worktree, "worktree", "list", "--porcelain")
    for line in listing.splitlines():
        if line.startswith("branch "):
            return line[len("branch ") :].removeprefix("refs/heads/")
        if line == "":
            break
    raise SystemExit("cannot determine the main branch: the main worktree has a detached HEAD")


def changed_files(worktree):
    status = git(worktree, "status", "--porcelain")
    return [line for line in status.splitlines() if line.strip()]


def stage_all(worktree):
    # tmp/ stays out through Ixdar's .gitignore, and git refuses an add whose pathspec names an
    # ignored path, even as an exclusion. Only a repository that does not ignore tmp/ gets it.
    ignored = subprocess.run(["git", "-C", str(worktree), "check-ignore", "-q", "tmp/"]).returncode == 0
    git(worktree, "add", "-A", "--", ".", *([] if ignored else [":(exclude)tmp"]))
    return bool(git(worktree, "diff", "--cached", "--name-only"))


def ahead_behind(worktree, branch, main_branch):
    ahead = int(git(worktree, "rev-list", "--count", f"{main_branch}..{branch}"))
    behind = int(git(worktree, "rev-list", "--count", f"{branch}..{main_branch}"))
    return ahead, behind


def handoff_folder(worktree):
    """Client-independent records scoped to a single linked checkout."""
    return worktree / "tmp" / "ixd-handoffs"


def latest_handoff(worktree):
    return max(handoff_folder(worktree).glob("*.md"), default=None)


def print_resume_note(worktree):
    """The last thing an agent said about this worktree, so a relaunch does not rebuild it by hand."""
    handoff = latest_handoff(worktree)
    if handoff:
        print(f"resume:   explicit handoff ({handoff.name})")
        print(handoff.read_text(encoding="utf-8"))
        return
    note = last_agent_note(worktree)
    if not note:
        print("resume:   no finished agent transcript mentions this worktree yet")
        return
    path, when, text = note
    print(f"resume:   last agent note ({when}, {path.name}):")
    lines = [line for line in text.strip().splitlines() if line.strip()]
    for line in lines[:NOTE_LINES]:
        print(f"  | {line[:NOTE_WIDTH]}" + (" ..." if len(line) > NOTE_WIDTH else ""))
    if len(lines) > NOTE_LINES:
        print(f"  | ... {len(lines) - NOTE_LINES} more lines in {path}")


def last_agent_note(worktree, file_limit=200, min_age_seconds=MIN_TRANSCRIPT_AGE):
    """(transcript path, local timestamp, text) of the newest finished transcript of an agent that
    worked in this worktree.

    Claude Code writes one JSONL per session under ~/.claude/projects/, and subagent transcripts
    below it. Naming the worktree is not enough: one `git worktree list` prints every worktree path
    and a tool-review agent quotes them hundreds of times, which used to give every worktree the
    same note. Only tool calls aimed at the worktree count, and the agent that wrote files there
    outranks one that merely ran commands against it (copying a fix out of another worktree, say).
    A subagent's transcript, which is an agent's own note, outranks a session transcript, which is
    the user's. A transcript still being written is the caller's own session, whose half-formed
    last line is not a resume note, so anything touched in the last couple of minutes gives no
    note. It still counts as a writer, though: when the only agent that wrote here is the one still
    running, an agent that merely read from the worktree is not its history, so there is no note."""
    if not TRANSCRIPT_ROOT.is_dir():
        return None
    now = datetime.datetime.now().timestamp()
    transcripts = [path for path in TRANSCRIPT_ROOT.rglob("*.jsonl") if path.is_file()]
    transcripts.sort(key=lambda path: (is_subagent_transcript(path), path.stat().st_mtime), reverse=True)
    fallback = None
    written_here = False
    legacy = None
    if worktree.parent.parts[-2:] == WORKTREE_DIRS[1].parts:
        candidate = worktree.parents[2] / WORKTREE_DIRS[0] / worktree.name
        if candidate.resolve() == worktree:
            legacy = candidate
    for path in transcripts[:file_limit]:
        writes, calls = worktree_activity(path, worktree)
        if legacy and not writes:
            prior_writes, prior_calls = worktree_activity(path, legacy)
            writes += prior_writes
            calls += prior_calls
        written_here = written_here or bool(writes)
        if now - path.stat().st_mtime < min_age_seconds:
            continue
        if not writes and (calls < MIN_WORKTREE_CALLS or fallback is not None):
            continue
        note = dated_note(path)
        if note is None:
            continue
        if writes:
            return note
        fallback = note
    return None if written_here else fallback


def dated_note(path):
    """(path, local timestamp, closing prose) of a transcript, or None when it says nothing."""
    text = last_assistant_text(path)
    if not text:
        return None
    when = datetime.datetime.fromtimestamp(path.stat().st_mtime).strftime("%Y-%m-%d %H:%M")
    return path, when, text


def is_subagent_transcript(path):
    """Whether a transcript is a subagent's own, rather than a session the user drove."""
    return SUBAGENT_DIR in path.parts


def worktree_activity(path, worktree, minimum=MIN_WORKTREE_CALLS):
    """(writes, calls) this transcript aimed at the worktree, counted no further than it takes.

    A write is an Edit or a Write of a file under the worktree, which only its own agent does. A
    call is any tool call that names it, including a shell command. Prose and tool output never
    count: quoting a path is not working in it. The name must end at a boundary, so ``craw-2`` does
    not match ``craw-22``.
    """
    encoded = json.dumps(str(worktree), ensure_ascii=False)[1:-1].encode("utf-8")
    if not file_contains(path, encoded):
        return 0, 0
    inside = re.compile(re.escape(str(worktree)) + r"(?![A-Za-z0-9._-])")
    writes = calls = 0
    try:
        with open(path, encoding="utf-8", errors="replace") as handle:
            for line in handle:
                if '"tool_use"' not in line:
                    continue
                try:
                    event = json.loads(line)
                except ValueError:
                    continue
                found, written = calls_into(event, worktree, inside)
                calls += found
                writes += written
                if writes:
                    return writes, max(calls, minimum)
    except OSError:
        return 0, 0
    return writes, calls


def calls_into(event, worktree, inside):
    """(tool calls, of them writes) that one transcript event aimed at this worktree."""
    content = (event.get("message") or {}).get("content")
    if not isinstance(content, list):
        return 0, 0
    found = 0
    written = 0
    for block in content:
        if not isinstance(block, dict) or block.get("type") != "tool_use":
            continue
        arguments = block.get("input")
        if not isinstance(arguments, dict):
            continue
        target = str(arguments.get("file_path") or arguments.get("notebook_path") or "")
        if (
            target == str(worktree)
            or target.startswith(str(worktree) + os.sep)
            or target.startswith(str(worktree) + "/")
        ):
            found += 1
            written += block.get("name") in WRITING_TOOLS
        elif inside.search(str(arguments.get("command") or "")):
            found += 1
    return found, written


def file_contains(path, needle, chunk_size=1 << 20):
    """Whether the file holds the byte string, read in chunks so a huge transcript stays cheap."""
    try:
        with open(path, "rb") as handle:
            carry = b""
            while True:
                chunk = handle.read(chunk_size)
                if not chunk:
                    return False
                if needle in carry + chunk:
                    return True
                carry = chunk[-len(needle) :]
    except OSError:
        return False


def last_assistant_text(path):
    """The agent's closing note in a transcript: its handed-back report, else its final prose.

    A subagent delivers its report as the ``message`` of a ``SubagentHandback`` tool call and then
    usually says one more line ("I've sent my report to the caller"), which is not the report, so
    the last handback wins over any prose after it. A transcript without a handback (a session the
    user drove, or an agent from before handbacks) closes with its last prose, tool calls skipped.

    The harness writes its own interruptions ("You've hit your session limit") as assistant events
    marked synthetic. Those are not the agent talking and say nothing about the work, so a killed
    agent's last real words are the note.
    """
    latest = None
    handback = None
    try:
        with open(path, encoding="utf-8", errors="replace") as handle:
            for line in handle:
                if '"assistant"' not in line:
                    continue
                try:
                    event = json.loads(line)
                except ValueError:
                    continue
                message = event.get("message") or {}
                if message.get("role") != "assistant":
                    continue
                if event.get("isApiErrorMessage") or message.get("model") == SYNTHETIC_MODEL:
                    continue
                content = message.get("content")
                if not isinstance(content, list):
                    continue
                for block in content:
                    if isinstance(block, dict) and block.get("type") == "tool_use":
                        arguments = block.get("input")
                        report = arguments.get("message") if isinstance(arguments, dict) else None
                        if block.get("name") == HANDBACK_TOOL and isinstance(report, str) and report.strip():
                            handback = report.strip()
                text = " ".join(
                    block.get("text", "")
                    for block in content
                    if isinstance(block, dict) and block.get("type") == "text"
                ).strip()
                if text:
                    latest = text
    except OSError:
        return None
    return handback or latest


def ticket_for(branch):
    """The ticket JSON whose id matches the branch name (``craw-27`` -> CRAW-27), or None."""
    path = ticket_path_for(branch)
    if not path:
        return None
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def ticket_command(*arguments, after):
    """Run one ticket-store command, warning rather than failing when it does not go through.

    Used after an irreversible git step (a merge, a tag and removal), where stopping would leave a
    worse state than an unmarked ticket.

    :param arguments: the ``generate_board.py`` arguments, such as ``mark done PATCH-1``
    :param after: what has already happened, named in the warning
    :return: whether the command succeeded
    """
    result = subprocess.run(
        ["uv", "run", "python", "generate_board.py", *arguments],
        cwd=str(TICKET_REPO),
        capture_output=True,
        text=True,
    )
    if result.returncode != 0:
        print(
            f"== ticket: `{' '.join(arguments[:2])}` failed ({after}):\n"
            + (result.stderr or result.stdout).strip()[-1000:]
        )
        return False
    print(result.stdout.strip())
    return True


def main_checkout_of(worktree):
    """The repository's main checkout, read from the worktree listing.

    :param worktree: any worktree of the repository
    :return: the directory holding the shared .git
    """
    listing = git(worktree, "worktree", "list", "--porcelain")
    first = listing.splitlines()[0]
    if not first.startswith("worktree "):
        raise SystemExit("cannot read the main checkout from git worktree list")
    return Path(first[len("worktree ") :]).resolve()


def remove_leftovers(worktree):
    """Delete what git left behind when the worktree directory survived its removal.

    The VS Code Java extension keeps writing into an open worktree (``bin/``, ``target-ide/``,
    ``.project``), so ``git worktree remove`` deletes the tracked files and the directory stays.
    Anything still holding a ``.git`` entry is a live worktree and is left alone.

    :param worktree: the worktree directory git was asked to remove
    """
    if not worktree.is_dir():
        return
    if (worktree / ".git").exists():
        print(f"== {worktree} still has a .git entry; left in place")
        return
    leftovers = sorted(entry.name for entry in worktree.iterdir())
    shutil.rmtree(worktree, ignore_errors=True)
    if worktree.is_dir():
        print(f"== could not remove {worktree}; close the editor holding it and delete it by hand")
        return
    print(f"== removed the leftover directory ({', '.join(leftovers)})")


def remove_worktree_record(main_checkout, path):
    """Remove the worktree from git, tolerating a folder an editor keeps writing into.

    An editor showing the worktree (the VS Code Java extension writing ``target-ide/``) makes git
    remove the tracked files and its own record, then fail on the final directory removal with
    "Directory not empty". The caller clears that folder at its end; the branch deletion and the
    ticket mark must not be skipped over it. Only a worktree git still lists is a failure.

    The worktree's scenes are stopped first (:func:`stop_scenes`), on this machine and the scene
    host, so landing or archiving it leaves no JVM, tunnel or host folder behind.

    :param main_checkout: the repository's main checkout
    :param path: the worktree directory
    """
    from .migration import unlink_alias

    path = Path(path).resolve()
    stop_scenes(path)
    removal = subprocess.run(
        ["git", "-C", str(main_checkout), "worktree", "remove", "--force", str(path)],
        capture_output=True,
        text=True,
    )
    if removal.returncode == 0:
        unlink_alias(path)
        return
    git(main_checkout, "worktree", "prune")
    listing = git(main_checkout, "worktree", "list", "--porcelain").splitlines()
    if any(Path(line[9:]) == path for line in listing if line.startswith("worktree ")):
        raise SystemExit(f"git worktree remove failed and git still lists {path}:\n{removal.stderr.strip()}")
    unlink_alias(path)
    print("== git dropped the worktree but not its folder (an editor is writing into it); cleared at the end")


def ticket_path_for(branch):
    """Path of the ticket JSON named like the branch, under the live ticket store, or None."""
    ticket_id = branch.upper()
    if not TICKET_REPO.is_dir():
        return None
    for folder in ("content", "done"):
        for path in (TICKET_REPO / folder).glob(f"*/{ticket_id}.json"):
            return path
    return None


def strip_jsonc(text):
    """The text with comments and trailing commas blanked to spaces so ``json.loads`` reads it.

    Blanking rather than deleting keeps every offset identical to the original, which is what
    lets an edit splice into the real text and leave its comments alone."""
    out = list(text)
    index, length, in_string = 0, len(text), False
    while index < length:
        character = text[index]
        if in_string:
            if character == "\\":
                index += 2
                continue
            if character == '"':
                in_string = False
            index += 1
            continue
        if character == '"':
            in_string = True
            index += 1
            continue
        if character == "/" and index + 1 < length and text[index + 1] in "/*":
            if text[index + 1] == "/":
                end = text.find("\n", index)
                end = length if end < 0 else end
            else:
                end = text.find("*/", index + 2)
                end = length if end < 0 else end + 2
            for position in range(index, end):
                if out[position] != "\n":
                    out[position] = " "
            index = end
            continue
        if character in "}]":
            previous = index - 1
            while previous >= 0 and out[previous].isspace():
                previous -= 1
            if previous >= 0 and out[previous] == ",":
                out[previous] = " "
        index += 1
    return "".join(out)


def parse_jsonc(text):
    """The object a JSONC file describes, reading comments and trailing commas as VS Code does."""
    return json.loads(strip_jsonc(text))


def configurations_close(text):
    """Offset of the ``]`` closing the ``configurations`` array, or -1 when there is no such array."""
    stripped = strip_jsonc(text)
    key = stripped.find('"configurations"')
    if key < 0:
        return -1
    start = stripped.find("[", key)
    if start < 0:
        return -1
    depth, index, in_string = 0, start, False
    while index < len(stripped):
        character = stripped[index]
        if in_string:
            if character == "\\":
                index += 2
                continue
            if character == '"':
                in_string = False
        elif character == '"':
            in_string = True
        elif character in "[{":
            depth += 1
        elif character in "]}":
            depth -= 1
            if depth == 0:
                return index
        index += 1
    return -1


def insert_launch_entry(text, entry):
    """The launch.json text with one entry appended to ``configurations``, comments untouched.

    The entry is spliced in as text rather than re-serialised from a parse, because a parse
    would drop the file's comments and VS Code's own header lines."""
    close = configurations_close(text)
    if close < 0:
        raise SystemExit("launch.json has no configurations array that this tool can read")
    line_start = text.rfind("\n", 0, close) + 1
    closing_indent = text[line_start:close] if text[line_start:close].isspace() else "  "
    entry_indent = closing_indent + "  "
    block = "\n".join(entry_indent + line for line in json.dumps(entry, indent=2).splitlines())
    last = close
    while last > 0 and text[last - 1].isspace():
        last -= 1
    before, trailing = text[:last], text[last:close] or "\n" + closing_indent
    separator = "" if before.endswith("[") or before.endswith(",") else ","
    return before + separator + "\n" + block + trailing + text[close:]


def configuration_spans(text):
    """(start, end) of each object in ``configurations``, end exclusive, plus the array's bounds.

    Offsets index the original text; strings, comments and trailing commas are read the way
    :func:`strip_jsonc` reads them.

    :param text: the launch.json text
    :return: (open bracket offset, close bracket offset, [(start, end), ...]), or None without the array
    """
    stripped = strip_jsonc(text)
    close = configurations_close(text)
    if close < 0:
        return None
    open_bracket = stripped.find("[", stripped.find('"configurations"'))
    spans, depth, start, index, in_string = [], 0, -1, open_bracket + 1, False
    while index < close:
        character = stripped[index]
        if in_string:
            if character == "\\":
                index += 2
                continue
            if character == '"':
                in_string = False
        elif character == '"':
            in_string = True
        elif character in "[{":
            if depth == 0:
                start = index
            depth += 1
        elif character in "]}":
            depth -= 1
            if depth == 0:
                spans.append((start, index + 1))
        index += 1
    return open_bracket, close, spans


def remove_launch_entries(text, drop):
    """The launch.json text without the configurations ``drop`` selects, comments kept.

    Each kept entry keeps the comments and blank lines that sat before it; a dropped entry takes
    its own with it.

    :param text: the launch.json text
    :param drop: predicate on a parsed configuration; True removes it
    :return: (new text, names of the removed entries)
    """
    found = configuration_spans(text)
    if found is None:
        return text, []
    open_bracket, close, spans = found
    stripped = strip_jsonc(text)
    segments, removed = [], []
    segment_start = open_bracket + 1
    for index, (start, end) in enumerate(spans):
        entry = json.loads(stripped[start:end])
        if drop(entry):
            removed.append(str(entry.get("name", "?")))
        else:
            segments.append(text[segment_start:end])
        if index + 1 < len(spans):
            segment_start = stripped.find(",", end, spans[index + 1][0]) + 1
    if not removed:
        return text, []
    tail = text[spans[-1][1] : close]
    return text[: open_bracket + 1] + ",".join(segments) + tail + text[close:], removed


def ticket_prefixes():
    """The epic prefixes of the ticket store (PATCH, TOOL, CRAW...), upper-cased."""
    try:
        epics = json.loads((TICKET_REPO / "content" / "epics.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return set()
    return {str(epic.get("prefix", "")).upper() for epic in epics.get("epics", [])} - {""}


def names_a_ticket(entry, prefixes):
    """Whether a launch entry is a ticket's verification aid: its name starts with a ticket id.

    ``wt launch-add`` names entries ``<TICKET-ID>: <scene>``, so ``PATCH-117: quad-layout`` matches
    and ``Quad Layout`` does not.

    :param entry: a parsed launch configuration
    :param prefixes: the epic prefixes from :func:`ticket_prefixes`
    :return: True for an entry named after a ticket
    """
    match = TICKET_ENTRY_NAME.match(str(entry.get("name", "")))
    return bool(match) and match.group(1).upper() in prefixes


def strip_ticket_launch_entries(worktree):
    """Remove every ticket-named entry from the worktree's launch.json, leaving other changes alone.

    A launch entry a ticket adds on purpose (a new scene's) keeps a plain name and lands; the
    ``<TICKET-ID>: ...`` entries ``wt launch-add`` wrote for F5 verification do not, including any
    that reached the main branch earlier.

    :param worktree: the worktree directory
    :return: names of the removed entries
    """
    path = worktree / ".vscode" / "launch.json"
    if not path.exists():
        return []
    prefixes = ticket_prefixes()
    text = path.read_text(encoding="utf-8")
    new_text, removed = remove_launch_entries(text, lambda entry: names_a_ticket(entry, prefixes))
    if removed:
        path.write_text(new_text, encoding="utf-8")
    return removed


def module_holding(worktree, relative):
    """The name of the worktree's Maven module directory that holds ``relative``, or None.

    Ixdar's layout changed under ENG-30 from one ``ixdar-app`` module to several, and every worktree
    and the main checkout run this same code, so launch entries find their modules by content.

    :param worktree: the worktree directory
    :param relative: a path inside a module, such as ``src/main/java/ixdar/platform/gl/lwjgl/IxdarWindow.java``
    :return: the module directory's name, or None when no module holds it
    """
    for pom in sorted(worktree.glob("*/pom.xml")):
        if (pom.parent / relative).exists():
            return pom.parent.name
    return None


def model_property(worktree, working, prop):
    """An ``ixdar.model=<path>`` property whose path the scene will find, or the property unchanged.

    The scene runs in the ``working`` module, so a path written relative to the checkout root
    (``ixdar-app/src/...``) would be read as ``ixdar-app/ixdar-app/src/...``; such a path is
    anchored at ``${workspaceFolder}``. A relative path found from neither place is refused.
    """
    key, _, value = prop.partition("=")
    if key != "ixdar.model" or not value or "${" in value or Path(value).is_absolute():
        return prop
    if (worktree / working / value).exists():
        return prop
    if (worktree / value).exists():
        return f"{key}=${{workspaceFolder}}/{value}"
    raise SystemExit(
        f"--property {prop!r}: {value} exists neither under {worktree / working} nor under {worktree}"
    )


def launch_entry(worktree, name, scene, properties, heap=""):
    """A java launch configuration running one scene id, with each ``k=v`` property as ``-Dk=v``.

    The project is the module holding IxdarWindow (``ixdar-desktop``, formerly ``ixdar-app``) and
    the working directory the module holding the shaders the scenes hot-reload by relative path
    (``ixdar-engine``, formerly ``ixdar-app``). A ``heap`` such as ``14g`` becomes ``-Xmx14g``.
    """
    vm_args = LAUNCH_VM_ARGS
    if heap:
        if not re.fullmatch(r"\d+[kKmMgG]?", heap):
            raise SystemExit(f"--heap {heap!r} is not a JVM size such as 14g")
        vm_args += f" -Xmx{heap}"
    project = module_holding(worktree, LAUNCH_MAIN_SOURCE) or LEGACY_APP_MODULE
    working = module_holding(worktree, SCENE_RESOURCES) or LEGACY_APP_MODULE
    for prop in properties:
        if "=" not in prop:
            raise SystemExit(f"--property {prop!r} is not key=value")
        vm_args += f" -D{model_property(worktree, working, prop)}"
    return {
        "type": "java",
        "name": name,
        "request": "launch",
        "mainClass": LAUNCH_MAIN_CLASS,
        "projectName": project,
        "args": scene,
        "vmArgs": vm_args,
        "cwd": "${workspaceFolder}/" + working,
    }


def launch_entries(worktree):
    """Every configuration in the worktree's .vscode/launch.json, or exit saying what is wrong."""
    path = worktree / ".vscode" / "launch.json"
    if not path.exists():
        raise SystemExit(f"{path} does not exist; run `launch add` first")
    try:
        document = parse_jsonc(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as error:
        raise SystemExit(f"{path} does not parse as JSONC: {error}")
    entries = document.get("configurations")
    if not isinstance(entries, list):
        raise SystemExit(f"{path} has no configurations array")
    return entries


def entry_for_ticket(worktree, branch):
    """The launch entry this ticket added, the first named ``<ID>: ...``, or None.

    The film site's "open in Ixdar" (cromwell_movie ``tools/film_models.py``) picks the same one,
    so the button on the review page runs the entry ``wt done`` checked.
    """
    prefix = branch.upper() + ":"
    for entry in launch_entries(worktree):
        if str(entry.get("name", "")).upper().startswith(prefix):
            return entry
    return None


SCENE_HOST_FILE = Path("tmp") / "scene-host.json"
SCENE_RECORDS = Path("tmp") / "automation"
SCENE_HOST_MODULE = Path("ixdar_automation_cli") / "scene_host.py"
SCENE_HOST_PARENT = "ixd-scenes"


def write_scene_host(worktree):
    """Name this machine's scene host in an Ixdar worktree, so ixdar-cli runs its scenes there.

    The setting is ``ixd setup --scene-host``'s, per machine; the worktree gets it as the untracked
    ``tmp/scene-host.json`` with its own folder under ``~/ixd-scenes`` on the host. A checkout
    whose CLI cannot run remote scenes, or a machine with none recorded, gets nothing.

    :param worktree: the worktree directory
    """
    host = machine.configured_scene_host()
    if not host or not (worktree / SCENE_HOST_MODULE).is_file():
        return
    path = worktree / SCENE_HOST_FILE
    path.parent.mkdir(parents=True, exist_ok=True)
    directory = f"{SCENE_HOST_PARENT}/{worktree.name}"
    path.write_text(json.dumps({"host": host, "directory": directory}, indent=2) + "\n", encoding="utf-8")
    print(f"seed:     scenes run on {host} (~/{directory}); {SCENE_HOST_FILE.as_posix()} says so")


def stop_scenes(worktree):
    """Stop the worktree's scenes, local or remote, and delete its folder on the scene host.

    Run before the worktree goes, so nothing it started is left running on either machine:
    ``ixdar-cli stop-scene --all`` when the worktree has scene records, then one ssh that removes
    ``~/ixd-scenes/<name>`` on the host ``tmp/scene-host.json`` names. An unreachable host is
    reported and does not stop the removal.

    :param worktree: the worktree directory
    """
    records = worktree / SCENE_RECORDS
    if records.is_dir() and any(records.glob("*.json")):
        result = subprocess.run(
            resolved(["uv", "run", "ixdar-cli", "stop-scene", "--all"]),
            cwd=str(worktree),
            capture_output=True,
            text=True,
            timeout=300,
        )
        outcome = "stopped" if result.returncode == 0 else f"shutdown failed: {result.stderr.strip()[-500:]}"
        print(f"== scenes: {outcome}")
    setting = worktree / SCENE_HOST_FILE
    if not setting.is_file():
        return
    try:
        host_setting = json.loads(setting.read_text(encoding="utf-8"))
        host, directory = host_setting["host"], host_setting["directory"]
    except (ValueError, KeyError) as unreadable:
        print(f"== scene host: {setting} unreadable ({unreadable}); its folder there is left")
        return
    parts = directory.split("/")
    if len(parts) != 2 or parts[0] != SCENE_HOST_PARENT or parts[1] in ("", ".", "..", "m2"):
        print(f"== scene host: {directory} is not a worktree folder under ~/{SCENE_HOST_PARENT}; left")
        return
    removal = subprocess.run(
        ["ssh", *machine.SSH_OPTIONS, host, f'rm -rf "$HOME/{directory}"'],
        capture_output=True,
        text=True,
        timeout=120,
    )
    if removal.returncode == 0:
        print(f"== scene host: removed {host}:~/{directory}")
    else:
        print(f"== scene host: could not remove {host}:~/{directory} ({removal.stderr.strip()})")


def seed_environment(worktree):
    """Create the worktree's Python virtualenv and link the profiler, so the first ixdar-cli call is
    not a cold install and a launch entry carrying the profiler agent can start; name the
    machine's scene host when it has one."""
    link_profiler(worktree)
    configure_difftool(worktree)
    write_scene_host(worktree)
    if not (worktree / "pyproject.toml").exists():
        return
    if not shutil.which("uv"):
        print("seed:     uv is not on PATH; skipped the environment seed")
        return
    started = datetime.datetime.now()
    result = subprocess.run(["uv", "sync"], cwd=str(worktree), capture_output=True, text=True)
    seconds = (datetime.datetime.now() - started).total_seconds()
    if result.returncode != 0:
        reason = (result.stderr.strip().splitlines() or ["no output"])[-1]
        print(f"seed:     uv sync failed ({reason}); run it yourself before the first ixdar-cli call")
    else:
        print(f"seed:     uv sync done in {seconds:.0f}s")


DIFFTASTIC = "difft"
DIFFTOOL_CONFIG = {
    "diff.tool": "difftastic",
    "difftool.prompt": "false",
    "difftool.difftastic.cmd": 'difft "$LOCAL" "$REMOTE"',
}


def configure_difftool(worktree):
    """Make difftastic the repository's ``git difftool`` when it is installed.

    difftastic compares syntax trees, so ``git difftool`` shows a reformatted or rewrapped line as
    unchanged and only the structural edits stand out. The setting goes in the repository's own
    config, which every worktree of it shares; ``git diff`` itself is left alone. Without ``difft``
    on PATH nothing is written (``ixd setup`` installs it).

    :param worktree: the worktree directory
    """
    if not shutil.which(DIFFTASTIC):
        print(
            "seed:     difftastic (difft) is not installed; git difftool left as it was (`ixd setup` installs it)"
        )
        return
    for key, value in DIFFTOOL_CONFIG.items():
        if git(worktree, "config", "--get", key, check=False) != value:
            git(worktree, "config", "--local", key, value)
    print("seed:     git difftool is difftastic (`git difftool` shows structural changes only)")


def link_profiler(worktree):
    """Run the repository's profiler link script, when it has one.

    Ixdar's launch entries load async-profiler from the gitignored ``.profiler/libasyncProfiler``
    symlink, and ``-agentpath`` is fatal when that file is missing, so a fresh worktree cannot start
    most scenes until the link exists. The script is the repository's own definition of where the
    library lives on each platform, so it is run rather than duplicated here.

    A checkout whose CLI has a ``link-profiler`` command (the Python port of the script) runs that.

    :param worktree: the worktree directory
    """
    script = worktree / PROFILER_LINK_SCRIPT
    if cli_has_command(worktree, "link-profiler"):
        command = ["uv", "run", "ixdar-cli", "link-profiler"]
    elif script.exists():
        command = [str(script)]
    else:
        return
    result = subprocess.run(resolved(command), cwd=str(worktree), capture_output=True, text=True)
    if result.returncode != 0:
        reason = (result.stderr.strip().splitlines() or ["no output"])[-1]
        print(f"seed:     profiler link failed ({reason}); launch entries with the profiler will not start")
    else:
        print(f"seed:     {result.stdout.strip() or 'profiler linked'}")


def brief_text(worktree, branch, main_branch):
    """The orientation an agent starting in this worktree needs: paths, ticket, and the verbs.

    :param worktree: the worktree directory
    :param branch: its branch, which is also the ticket id lower-cased
    :param main_branch: the branch it was created from
    :return: the brief, ready to print
    """
    ticket_id = branch.upper()
    ticket_path = ticket_path_for(branch)
    ticket_line = str(ticket_path) if ticket_path else f"no ticket {ticket_id} in {TICKET_REPO}"
    main_checkout = worktree.parents[2]
    lines = [
        "== worktree ready",
        f"repo:     {main_checkout.name}",
        f"worktree: {worktree}",
        f"edit:     only files under {worktree}; never {main_checkout} itself, the main checkout other work shares",
    ]
    others = [other for other in ticket_worktrees(branch) if other != worktree]
    if others:
        lines.append(
            "also:     this ticket names more repositories; its other worktree(s): "
            + ", ".join(str(other) for other in others)
        )
    lines += [
        f"branch:   {branch}, created from {main_branch}",
        "model:    the proposal includes local commits and loose edits; leave your edits uncommitted",
        f"ticket:   {ticket_id}  {ticket_line}",
        "git:      add, commit, merge, branch, checkout, reset and stash are denied; ixd wt is the one door",
        f"  ixd wt status {branch}      branch, distance from {main_branch}, refs, changed files, diagnostics, last agent note",
        f'  ixd wt handoff {branch} --note "..."   save progress, checks and remaining work before switching clients',
        f"  ixd wt sync {branch}        replay your diff onto the current {main_branch} (run it first, and for newer {main_branch})",
        f"  ixd wt launch-add {branch} --scene <id> [--property k=v]   the .vscode/launch.json entry for the user's F5",
        f"  ixd wt perf {branch}        time the ticket's perf-benchmarks against {main_branch}; refuses a regression",
        f"  ixd wt done {branch}        sync, refuse a missing summary or an unshown incident fix, leftover diagnostics, unchecked or unused new nodes and duplicate blocks, a production mesh that is not watertight, an output wound inward or folded, build, run Ixdar's default unit suite and extra verify-tests, time selected benchmarks, run that entry, check tmp/ screenshots, mark REVIEW",
        'reuse:    before writing a node or class, search by need: uv run ixdar-cli nodes --like "<what it must do>"; extend',
        "          the closest one. Each new node id or public class needs generate_board.py update ID --add-reuse-check",
        '          "<name>: searched <queries>; closest <existing>; <why none fits>" (the create-node skill)',
        "duplicates: a block repeating existing code (the edit hook's DuplicateBlock) refuses `wt done`; call or extract",
        "watertight: every output of a cromwell_movie .dsl under assets/ or dsl/ that you add or edit must be a closed solid",
        "          (`ixd wt watertight` counts it with mesh-topology); a sheet that is open by design is marked on its",
        "          output's line, `# open: <reason>`, and a marker with no reason refuses `wt done`",
        "winding: no output of a .dsl you add or edit (film part or Ixdar bundled) may have a shell wound or shaded inward or a face folded through its own shell;",
        "          `wt done` names the first node that did it: fix that node, never the DSL (no mirror or negative scale undoing it)",
        "film:    a film part keeps PARTS.md's files, an `expect:` sheet (DoD or dsl/plans), a reference beside its render",
        "          (`ixd compare`), a launch entry `<ID>: ...`, and nothing in a main checkout; `ixd wt gates` shows what `wt done` will say",
        "perf:    a diff touching src/main needs perf-benchmarks: generate_board.py update ID --add-perf-benchmark <Selector>",
        "diagnostics: log lines, public counters, describe/dump methods, SAMPLE_LIMITs and *Probe.java do not land",
        "          unless the ticket's definition of done names them; `wt status` lists the ones in your diff",
        "long runs: foreground, output redirected to tmp/<name>.log, then read that file; never the harness tasks/ directory",
        "timeouts: every model load in a script under `timeout`, 10s per model; kill the JVM on overrun and move on",
    ]
    if (worktree / "pom.xml").exists():
        lines += [
            f"build:    cd {worktree} && mvn -q compile   (tests: mvn test; never -pl, it resolves modules from ~/.m2)",
            f"scene:    cd {worktree} && uv run ixdar-cli run-scene --scene <id> --screenshot tmp/{branch}.png",
            "          Add --keep-alive for a persistent viewer. The CLI handles the configured host and transfers.",
            "          After DSL or shader edits, use screenshot or multiview to refresh. Leave viewers open for",
            "          ixd wt done, which verifies in a separate session. Report host errors without a local fallback.",
            "          Use stop-scene for the sole CLI viewer, stop-scene <PID> to select one, or stop-scene --all",
            "          only when you intend to stop every CLI viewer in the checkout.",
        ]
    lines += [
        f'tickets:  cd {TICKET_REPO} && uv run python generate_board.py update {ticket_id} --add-changes "..."',
        "summary:  before `wt done`, write what changed (one sentence, the class a reader knows) and why it is",
        "          needed (one sentence), at most 50 words, no method lists, counts, measurements or decisions, to",
        f"          tmp/{branch}-summary.txt and set it: generate_board.py update {ticket_id} --review-summary",
        f"          @{worktree}/tmp/{branch}-summary.txt (it refuses a longer one); `ixd review` shows it first;",
        "          `wt done` refuses a ticket without one",
        "bug:      a ticket of kind bug names its incident (what went wrong, where, its capture). Fix the cause,",
        "          then re-run that same case (the model or DSL that showed it, its workaround removed), capture",
        f'          it under tmp/ and set generate_board.py update {ticket_id} --incident-check "<what was re-run>;',
        '          <what it shows now>; tmp/<capture>.png"; `wt done` refuses a bug without it',
        f"measure:  every before/after number you record goes in tmp/{branch}-measurements.json, which `ixd review`",
        '          renders: {"measurements": [{"suite", "item", "metric", "unit", "before", "after",',
        '          "lower_is_better": true|false|null, "note"}], "tests": {"command", "run", "failed"},',
        '          "tolerance_percent": 0, "notes"}; before/after are numbers, or strings compared for equality',
        "never:    ixd land (the user alone merges), raw git writes, editing files through the shell",
    ]
    return "\n".join(lines)


def cli_has_command(worktree, name):
    """Whether this checkout's ixdar-cli offers the named command (TOOL-1's `launch` may not exist yet)."""
    if not shutil.which("uv") or not (worktree / "pyproject.toml").exists():
        return False
    result = subprocess.run(
        ["uv", "run", "ixdar-cli", name, "--help"], cwd=str(worktree), capture_output=True, text=True
    )
    return result.returncode == 0 and "invalid choice" not in result.stderr


IDE_OUTPUT = "target-ide"
MAVEN_OUTPUT = "target"
CLASS_DIRS = ("classes", "test-classes")


def refresh_ide_classes(worktree):
    """Mirror each module's Maven build output into the IDE's, so F5 runs what was just verified.

    VS Code's Java extension compiles into ``target-ide/`` (the output path in each module's
    ``.classpath``), not the ``target/`` Maven fills, and it may not have rebuilt after an agent's
    edits: its build can lag, or fail and be launched over anyway. Every module that has an
    ``target-ide`` gets its ``classes`` and ``test-classes`` replaced by Maven's, class for
    class. Modules the IDE never opened have no ``target-ide`` and are left alone.

    :param worktree: the worktree directory
    :return: the module directories refreshed
    """
    refreshed = []
    for ide_dir in sorted(worktree.glob(f"*/{IDE_OUTPUT}")):
        module = ide_dir.parent
        for name in CLASS_DIRS:
            built = module / MAVEN_OUTPUT / name
            if not built.is_dir():
                continue
            target = ide_dir / name
            # The IDE's language server may write into target-ide between the two calls, so the
            # remove can leave files behind; copy over whatever is there instead of failing.
            shutil.rmtree(target, ignore_errors=True)
            shutil.copytree(built, target, dirs_exist_ok=True)
        refreshed.append(module)
    return refreshed


def build_command(worktree):
    """The worktree's compile command: the project's own ``ixdar-cli build`` when it has one,
    raw Maven when there is a pom.xml, otherwise None."""
    if cli_has_command(worktree, "build"):
        return ["uv", "run", "ixdar-cli", "build"]
    if (worktree / "pom.xml").exists():
        return BUILD_COMMAND
    return None


def rebuild_for_ide(worktree, build_host=""):
    """Compile a freshly synced worktree and mirror the result into the IDE's output.

    VS Code never runs the annotation processors (apt is off in each module's ``.settings``): it
    compiles Maven's ``target/generated-sources/annotations`` as a plain source folder. A sync that
    brings in a new annotated mesh node, scene or command therefore leaves those generated
    registries stale until Maven compiles again, and F5 runs a registry missing the new entries
    ("Unknown node type"). Building here regenerates them and refreshes ``target-ide/``.

    :param worktree: the worktree directory
    :return: False when the build failed (``target-ide/`` is then left as it was), else True
    """
    from . import offload

    host = (
        offload.destination("build-host", build_host)
        if (worktree / "ixdar-app/pom.xml").exists()
        else "local"
    )
    if host != "local":
        offload.run(worktree, host, "build", BUILD_COMMAND)
        refresh_ide_classes(worktree)
        return True
    command = build_command(worktree)
    if command is None:
        print("== build: no pom.xml here, skipped")
        return True
    print(f"== build: {' '.join(command)}")
    result = subprocess.run(resolved(command), cwd=str(worktree), capture_output=True, text=True)
    if result.returncode != 0:
        output = (result.stderr or result.stdout).strip()
        print(
            f"build failed on the synced tree; target-ide/ left as it was, so F5 runs stale "
            f"classes until it compiles.\n{output[-3000:]}"
        )
        return False
    refreshed = refresh_ide_classes(worktree)
    if refreshed:
        print(
            f"== IDE classes: {', '.join(module.name for module in refreshed)} target-ide/ now hold the build"
        )
    return True


def resolved(command):
    """The command with its program looked up on PATH, so Windows finds ``mvn.cmd`` and other
    batch launchers that ``subprocess.run`` without a shell only finds as ``.exe``.

    :param command: argv whose first entry is a program name or path
    :return: the same argv, its first entry replaced by the full path when PATH has it
    """
    found = shutil.which(command[0])
    return [found, *command[1:]] if found else list(command)


def run_step(label, command, cwd):
    """Run one step of `done`, echoing it, and exit with its output when it fails."""
    print(f"== {label}: {' '.join(command)}")
    result = subprocess.run(resolved(command), cwd=str(cwd), capture_output=True, text=True)
    if result.returncode != 0:
        output = (result.stderr or result.stdout).strip()
        raise SystemExit(f"{label} failed; nothing marked.\n{output[-3000:]}")
    return result.stdout


def screenshots_under(worktree):
    """Every image below the worktree's gitignored tmp/, oldest first: the verification evidence."""
    tmp = worktree / "tmp"
    if not tmp.is_dir():
        return []
    images = [path for path in tmp.rglob("*") if path.suffix.lower() in SCREENSHOT_SUFFIXES]
    return sorted(images, key=lambda path: path.stat().st_mtime)


def sync(worktree, branch, main_branch):
    """Rebase local commits and restore loose edits.

    :param worktree: the worktree directory
    :param branch: its branch
    :param main_branch: the branch to replay onto
    :return: True when the tree moved onto newer commits, False when it was already on top
    """
    _, behind = ahead_behind(worktree, branch, main_branch)
    fork = stack_fork_of(worktree, branch)
    if fork and base_branch_of(worktree, branch):
        tip = git(worktree, "rev-parse", main_branch)
        rewound = subprocess.run(["git", "-C", str(worktree), "merge-base", "--is-ancestor", tip, fork])
        if tip != git(worktree, "rev-parse", fork) and rewound.returncode == 0:
            raise SystemExit(
                f"{branch}: its base {main_branch} is uncommitted (`stage-moves` or a sync left its change in "
                f"the working tree), so replaying onto it would drop that change; commit or land "
                f"{main_branch} first"
            )
    if behind == 0 and (not fork or fork == git(worktree, "rev-parse", main_branch)):
        print(
            f"{branch}: already on top of {main_branch}; {len(changed_files(worktree))} file(s) uncommitted"
        )
        return False
    if stage_all(worktree):
        message = f"{PARK_MESSAGE} {uuid.uuid4().hex}"
        park_record(worktree).write_text(message, encoding="utf-8")
        git(worktree, "commit", "--quiet", "--no-verify", "-m", message)
    # A stacked change replays only its own commits: the base's commits before the fork may have
    # been re-committed or squash-landed under other hashes, and must not be replayed again.
    if replay(worktree, branch, main_branch, fork):
        unpack(worktree, branch, main_branch)
    return True


def replay(worktree, branch, main_branch, upstream=None):
    """Rebase the parked change onto the main branch, stopping on conflicts like `sync`.

    :param worktree: the worktree directory
    :param branch: its branch
    :param main_branch: the branch to replay onto
    :param upstream: the commit the change sits on when only its own commits replay (a stack fork or
        the commit an earlier rebase went onto); None replays everything the branch has over main
    :return: True when the rebase finished and the caller must unpack, False when it was already
        finished here (a rerere resolution continued through `continue_rebase`)
    """
    onto = ["--onto", main_branch, upstream] if upstream else [main_branch]
    result = subprocess.run(
        ["git", "-C", str(worktree), "rebase", "--quiet", *onto], capture_output=True, text=True
    )
    if result.returncode == 0:
        return True
    conflicts = git(worktree, "diff", "--name-only", "--diff-filter=U", check=False)
    if not rebase_in_progress(worktree):
        unpark(worktree)
        raise SystemExit(f"{branch}: rebase failed: {result.stderr.strip()}")
    if not conflicts and not conflict_markers(worktree):
        # git rerere replayed a resolution recorded by an earlier sync and stopped for review.
        print(f"{branch}: conflict resolved from an earlier sync (git rerere); continuing")
        continue_rebase(worktree, branch, main_branch)
        return False
    raise SystemExit(
        f"{branch}: replaying onto {main_branch} stopped on conflicts. The rebase is left in "
        f"progress: fix the conflict markers in the files below, then run `continue`; or run "
        f"`abort` to put everything back as it was.\n"
        f"conflicting files:\n" + "\n".join(f"  {c}" for c in conflicts.splitlines())
    )


def rebase_onto(worktree):
    """The commit the rebase in progress replays onto, or None when git records none."""
    path = Path(git(worktree, "rev-parse", "--absolute-git-dir")) / "rebase-merge" / "onto"
    return path.read_text().strip() if path.is_file() else None


def park_record(worktree):
    """Keep the parking identity across continue and abort in this worktree alone."""
    return Path(git(worktree, "rev-parse", "--absolute-git-dir")) / "ixd-park"


def unpark(worktree):
    record = park_record(worktree)
    if record.exists():
        # Git may drop the parked patch if the new base already contains it.
        if git(worktree, "log", "-1", "--format=%s") == record.read_text(encoding="utf-8"):
            git(worktree, "reset", "--quiet", "--mixed", "HEAD~1")
        record.unlink()


def unpack(worktree, branch, main_branch):
    """Restore loose edits above the rebased commits and advance the stack fork."""
    unpark(worktree)
    if stack_fork_of(worktree, branch):
        git(worktree, "config", f"branch.{branch}.{FORK_KEY}", git(worktree, "rev-parse", main_branch))
    changed = changed_files(worktree)
    print(
        f"{branch}: now on {main_branch} ({git(worktree, 'rev-parse', '--short', main_branch)}) "
        f"with {len(changed)} file(s) uncommitted"
    )


def rebase_in_progress(worktree):
    git_dir = Path(git(worktree, "rev-parse", "--absolute-git-dir"))
    return (git_dir / "rebase-merge").exists() or (git_dir / "rebase-apply").exists()


def conflict_markers(worktree):
    """The tracked files (outside tmp/) that still hold conflict markers, as git grep lists them."""
    markers = subprocess.run(
        [
            "git",
            "-C",
            str(worktree),
            "grep",
            "-l",
            "-E",
            "^(<<<<<<<|=======|>>>>>>>)( |$)",
        ],
        capture_output=True,
        text=True,
    )
    return markers.stdout.strip()


def require_sync_in_progress(worktree, branch):
    """Refuse when no rebase is waiting, so `continue` and `abort` cannot act on a clean worktree.

    :param worktree: the worktree directory
    :param branch: its branch, named in the refusal
    """
    if not rebase_in_progress(worktree):
        raise SystemExit(f"{branch}: no sync in progress")


def continue_rebase(worktree, branch, main_branch):
    """Finish an interrupted sync once every conflict is resolved, then restore loose edits."""
    unresolved = git(worktree, "diff", "--name-only", "--diff-filter=U", check=False).splitlines()
    markers = conflict_markers(worktree)
    if markers:
        raise SystemExit(f"{branch}: conflict markers remain in:\n" + markers)
    deleted_on_one_side = {
        line[3:]
        for line in git(worktree, "status", "--porcelain", check=False).splitlines()
        if line[:2] in ("DU", "UD")
    }
    for path in unresolved:
        if not (worktree / path).exists() and path not in deleted_on_one_side:
            raise SystemExit(
                f"{branch}: {path} is unresolved and missing from the working tree; "
                f"recreate it or run `abort`"
            )
    git(worktree, "add", "-A")
    onto = rebase_onto(worktree)
    step = subprocess.run(
        ["git", "-C", str(worktree), "-c", "core.editor=true", "rebase", "--continue"],
        capture_output=True,
        text=True,
    )
    if step.returncode != 0:
        conflicts = git(worktree, "diff", "--name-only", "--diff-filter=U", check=False)
        raise SystemExit(
            f"{branch}: next commit conflicted; fix and run `continue` again.\n"
            f"conflicting files:\n" + "\n".join(f"  {c}" for c in conflicts.splitlines())
        )
    if onto and onto != git(worktree, "rev-parse", main_branch):
        # The main branch moved while the sync sat stopped: the finished rebase is a commit on the
        # old tip, and unpacking it onto the new tip would revert what landed in between. Replay it
        # onto the new tip first (conflicts stop here the same way), and unpack only when done.
        print(f"{branch}: {main_branch} moved while the sync was stopped; replaying onto it again")
        if not replay(worktree, branch, main_branch, onto):
            return
    unpack(worktree, branch, main_branch)


def abort(worktree, branch):
    """Abandon an interrupted sync and unpark the change it was replaying.

    :param worktree: the worktree directory
    :param branch: its branch
    """
    git(worktree, "rebase", "--abort")
    unpark(worktree)
    print(f"{branch}: sync aborted; the working tree is back to its pre-sync state")


def commit(worktree, branch, main_branch, message):
    """Squash the whole diff into one commit sitting directly on the main branch.

    :param worktree: the worktree directory
    :param branch: its branch
    :param main_branch: the branch the commit must sit on
    :param message: the commit message
    """
    if not message.strip():
        raise SystemExit("commit message must not be empty")
    ahead, behind = ahead_behind(worktree, branch, main_branch)
    if behind:
        raise SystemExit(
            f"{branch} is {ahead} ahead / {behind} behind {main_branch}; run `sync` first so the "
            f"result is one commit directly on top of {main_branch}"
        )
    base = git(worktree, "rev-parse", main_branch)
    if change_start(worktree, main_branch) != base:
        raise SystemExit(f"{branch}: run `sync` first to update its stack fork")
    stage_all(worktree)
    if not git(worktree, "diff", "--cached", "--name-only", base):
        if ahead:
            raise SystemExit(f"{branch}: the combined change is empty; keeping the existing commits")
        print(f"{branch}: nothing to commit outside tmp/")
        return
    original = git(worktree, "rev-parse", "HEAD")
    if ahead:
        git(worktree, "reset", "--quiet", "--soft", base)
    try:
        git(worktree, "commit", "--quiet", "-m", message)
    except SystemExit:
        if ahead:
            git(worktree, "reset", "--quiet", "--soft", original)
        raise
    print(
        f"{branch}: one commit {git(worktree, 'rev-parse', '--short', 'HEAD')} on top of {main_branch}; "
        f"fast-forwardable"
    )


HUNK_HEADER = re.compile(r"^@@ -(\d+)(?:,(\d+))? \+(\d+)(?:,(\d+))? @@")
DIFF_HEADER = re.compile(r"^diff --git a/(.+?) b/(.+)$")


def proposal_start(worktree):
    """Compare review checks against the same fork as the full proposal diff."""
    return change_start(worktree, main_branch_of(worktree))


def change_start(worktree, base):
    """The commit a worktree's change starts from: its stack fork, or the merge base with its base.

    :param worktree: the worktree directory
    :param base: its base branch (the stacked-on branch, or the main branch)
    """
    branch = git(worktree, "symbolic-ref", "--quiet", "--short", "HEAD", check=False)
    return (stack_fork_of(worktree, branch) if branch else None) or git(worktree, "merge-base", "HEAD", base)


def change_diff(worktree, base):
    """(start commit, ``-M -U0`` diff from it to the working tree, untracked files included).

    The diff is built in a scratch index, so the worktree's own index is never touched.

    :param worktree: the worktree directory
    :param base: its base branch (the stacked-on branch, or the main branch)
    """
    start = change_start(worktree, base)
    with tempfile.TemporaryDirectory() as scratch:
        env = {**os.environ, "GIT_INDEX_FILE": str(Path(scratch) / "index")}
        # As in stage_all: git refuses an exclusion naming a path .gitignore already ignores (Ixdar's tmp/).
        ignored = subprocess.run(["git", "-C", str(worktree), "check-ignore", "-q", "tmp/"]).returncode == 0
        steps = (
            ["read-tree", "HEAD"],
            ["add", "-A", "--", ".", *([] if ignored else [":(exclude)tmp"])],
            # Fixed prefixes: a user's diff.mnemonicPrefix would print c/ and i/ instead.
            ["diff", "--cached", "-M", "-U0", "--no-color", "--src-prefix=a/", "--dst-prefix=b/", start],
        )
        for step in steps:
            result = subprocess.run(
                ["git", "-C", str(worktree), *step],
                env=env,
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
            )
            if result.returncode != 0:
                raise SystemExit(f"git {' '.join(step)} failed in {worktree}:\n{result.stderr.strip()}")
    return start, result.stdout


def sections_of(diff):
    """Each file's part of a diff, as (header lines, [hunk lines, ...])."""
    found = []
    for section in re.split(r"(?m)^(?=diff --git )", diff):
        if not section.startswith("diff --git "):
            continue
        lines = section.splitlines()
        first_hunk = next((i for i, line in enumerate(lines) if line.startswith("@@")), len(lines))
        hunks = []
        for line in lines[first_hunk:]:
            if line.startswith("@@"):
                hunks.append([line])
            elif hunks:
                hunks[-1].append(line)
        found.append((lines[:first_hunk], hunks))
    return found


def renumbered(patch_text):
    """A ``-U0`` patch with each hunk's new-side start recomputed from the hunks it holds.

    With no context lines ``git apply --unidiff-zero`` places a hunk at its new-side line number,
    which the full diff computed assuming every earlier hunk of the file applies too. A patch that
    keeps only some hunks must shift the rest by what the dropped ones would have added or removed.

    :param patch_text: a patch whose hunks carry their old-side positions from the full diff
    :return: the same patch, new-side starts consistent with exactly its own hunks
    """
    out, delta = [], 0
    for line in patch_text.split("\n"):
        if line.startswith("diff --git "):
            delta = 0
        match = HUNK_HEADER.match(line)
        if match:
            old_start = int(match.group(1))
            old_count = 1 if match.group(2) is None else int(match.group(2))
            new_count = 1 if match.group(4) is None else int(match.group(4))
            new_start = old_start + delta + (old_count == 0) - (new_count == 0)
            old_part = f"-{old_start}" + ("" if match.group(2) is None else f",{old_count}")
            new_part = f"+{new_start}" + ("" if match.group(4) is None else f",{new_count}")
            line = f"@@ {old_part} {new_part} @@" + line[match.end() :]
            delta += new_count - old_count
        out.append(line)
    return "\n".join(out)


def uncommit_to_start(worktree, branch, main_branch):
    """Put a committed change back in the working tree, never below the change's own start.

    :param worktree: the worktree directory
    :param branch: its branch
    :param main_branch: the branch the change sits on (the base for a stacked worktree)
    :return: the start commit, which HEAD now points at
    """
    if rebase_in_progress(worktree):
        raise SystemExit(f"{branch} has a sync in progress; run `continue` or `abort` first")
    start = stack_fork_of(worktree, branch) or git(worktree, "merge-base", "HEAD", main_branch)
    ancestor = subprocess.run(["git", "-C", str(worktree), "merge-base", "--is-ancestor", start, "HEAD"])
    if ancestor.returncode != 0:
        raise SystemExit(f"{branch}: its start commit {start[:8]} is not below HEAD; run `sync` first")
    if git(worktree, "rev-parse", "HEAD") != start:
        git(worktree, "reset", "--quiet", "--mixed", start)
    return start


def stage_patch(worktree, branch, patch_text, what):
    """Replace the worktree's index with HEAD plus one ``-U0`` patch, through ``git apply --cached``.

    :param worktree: the worktree directory
    :param branch: its branch, named in a refusal
    :param patch_text: the patch, hunk headers numbered for exactly the hunks it holds
    :param what: what is being staged, named in a refusal
    """
    git(worktree, "read-tree", "HEAD")
    if not patch_text:
        return
    with tempfile.TemporaryDirectory() as scratch:
        patch = Path(scratch) / "stage.patch"
        patch.write_text(renumbered(patch_text), encoding="utf-8")
        applied = subprocess.run(
            ["git", "-C", str(worktree), "apply", "--cached", "--unidiff-zero", str(patch)],
            capture_output=True,
            text=True,
        )
    if applied.returncode != 0:
        git(worktree, "read-tree", "HEAD")
        raise SystemExit(f"{branch}: staging {what} failed, nothing staged:\n{applied.stderr.strip()}")


def stage_moves(worktree, branch, main_branch):
    """Uncommit the change and stage only its mechanical part: renames, move imports, comment-only files.

    :param worktree: the worktree directory
    :param branch: its branch
    :param main_branch: the branch the change sits on (the base for a stacked worktree)
    """
    uncommit_to_start(worktree, branch, main_branch)
    _, full = change_diff(worktree, main_branch)
    moves, renamed, hunks, comment_files = move_patch(full)
    stage_patch(worktree, branch, moves, "the moves")
    unstaged = git(worktree, "diff", "--name-only").splitlines()
    untracked = git(worktree, "ls-files", "--others", "--exclude-standard").splitlines()
    print(
        f"{branch}: uncommitted on {git(worktree, 'rev-parse', '--short', 'HEAD')}; staged {renamed} rename(s) "
        f"and {hunks} package/import hunk(s), plus {comment_files} comment-only file(s); left for review: {len(unstaged)} changed file(s), "
        f"{len(untracked)} new file(s)"
    )


MOVE_LINE = re.compile(r"^\s*(?:(package|import)(?:\s+static)?\s+([\w.]+?)(\.\*)?\s*;)?\s*$")

COMMENT_LINE = re.compile(r"^\s*(?://|/\*|\*|$)")


def move_patch(diff):
    """The part of a ``-M -U0`` diff that is mechanical: renames, hunks touching only package/import
    lines whose imports name a class the diff moves, and every hunk of a Java file whose changes are
    all comments, blank lines or such imports.

    An import change that names no moved class goes with the code beside it, and so does a comment
    change in a file that also changes code.

    :param diff: the full diff
    :return: (patch text, renames kept, hunks kept, comment-only files kept)
    """
    sections = [s for s in re.split(r"(?m)^(?=diff --git )", diff) if s.startswith("diff --git ")]
    moved = re.findall(r"(?m)^rename (?:from|to) (.+)\.java$", diff)
    moved_classes = {Path(path).name for path in moved}
    moved_dirs = {str(Path(path).parent) for path in moved}

    def follows_move(line):
        match = MOVE_LINE.match(line)
        if not match:
            return False
        keyword, name, wildcard = match.groups()
        if keyword != "import":
            return True
        if wildcard:
            return any(directory.endswith(name.replace(".", "/")) for directory in moved_dirs)
        return any(segment in moved_classes for segment in name.split("."))

    def changed(hunk):
        return [line[1:] for line in hunk[1:] if line[:1] in "+-"]

    out = []
    renamed = kept_hunks = comment_files = 0
    for section in sections:
        lines = section.splitlines()
        first_hunk = next((i for i, line in enumerate(lines) if line.startswith("@@")), len(lines))
        header, body = lines[:first_hunk], lines[first_hunk:]
        is_rename = any(line.startswith("rename from ") for line in header)
        if any(
            line.startswith(("new file mode", "deleted file mode", "Binary files", "GIT binary"))
            for line in header
        ):
            if not is_rename:
                continue
        hunks, current = [], None
        for line in body:
            if line.startswith("@@"):
                current = [line]
                hunks.append(current)
            elif current is not None:
                current.append(line)
        mechanical = [
            hunk
            for hunk in hunks
            if moved and all(map(follows_move, changed(hunk))) and any(line.strip() for line in changed(hunk))
        ]
        comment_only = (
            header[0].endswith(".java")
            and hunks
            and len(mechanical) < len(hunks)
            and all(hunk in mechanical or all(map(COMMENT_LINE.match, changed(hunk))) for hunk in hunks)
        )
        if comment_only:
            mechanical = hunks
            comment_files += 1
        if not is_rename and not mechanical:
            continue
        keep_header = [line for line in header if not line.startswith("index ")]
        if not mechanical:
            keep_header = [line for line in keep_header if not line.startswith(("--- ", "+++ "))]
        out.extend(keep_header)
        for hunk in mechanical:
            out.extend(hunk)
        renamed += is_rename
        kept_hunks += 0 if comment_only else len(mechanical)
    return ("\n".join(out) + "\n") if out else "", renamed, kept_hunks, comment_files
