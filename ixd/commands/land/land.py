"""Land a worktree's proposed change on the main branch and clean up after it.

FOR THE USER ONLY. Every spelling of this command is on the Claude permission deny list; agents use
``ixd wt``, which never touches the main branch.
"""

import datetime
import subprocess
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Annotated, Literal

from ... import editor, events, perf_records, worktree
from ...registry import CliOption, cli_command

TICKET_REPO = worktree.TICKET_REPO
# git config key under branch.<name> listing the unlanded bases a --force land takes in.
FOLDED_KEY = "ixdfolded"


@cli_command
def land(
    worktree_name: Annotated[str, CliOption(positional=True)] = "",
    message: Annotated[str, CliOption(short="-m")] = "",
    body: Literal["none", "changes", "description"] = "none",
    keep_launch: bool = False,
    keep_worktree: bool = False,
    no_build: bool = False,
    no_mark: bool = False,
    force: bool = False,
    folded_into: str = "",
    dry_run: bool = False,
) -> int:
    """Merge a worktree's change into the main branch and clean up after it.

    Once landed, a ``landed`` line goes to the workspace event log (``ixd/events.py``), which the
    ``land_events`` hook shows every Claude session on its next prompt.

    Six steps, each refusing to continue on failure. Replay the change onto the current main branch.
    Remove every .vscode/launch.json entry named after a ticket (``PATCH-117: quad-layout``), the
    F5 verification aids ``wt launch-add`` writes, while other launch.json changes, such as a new
    scene's entry, land. Squash the diff into one commit. Fast-forward the main checkout, then
    record the benchmark times the worktree's last ``wt perf`` or ``wt done`` measured
    (``tmp/<branch>-perf.json``) as master's baseline in ``<ticket store>/perf/``, per selector its
    mean, noise, runs, machine, date and the landed commit, skipping a benchmark whose reached code
    differs from what was measured; ``wt perf`` then reuses it instead of running master. Remove
    the worktree and its branch. Mark the branch's ticket DONE, which happens after the removal so
    the ticket CLI's unmerged-worktree guard sees the landed state.

    Every VS Code window that shows the worktree is closed and the worktree folder is deleted,
    always (``ixd/editor.py``). Run from a VS Code terminal, which may be that window's own, the
    close would kill land, so land finishes everything else first and hands the close and the
    deletion to a detached process that waits for land to exit; it logs to ``land-cleanup.log``
    beside the event log and records a ``cleaned up`` event with the outcome. Run from anywhere
    else, the windows are closed before the removal. A window with unsaved files asks before it
    closes. Where windows cannot be closed (no Win32 and no Hyprland), the window is switched to the
    main checkout with ``code -r`` instead, when that will reach it.

    If git cannot delete the folder because the editor keeps writing into it, the land goes on:
    git's record of the worktree is dropped, and the branch, the DONE mark and the rebuild still
    happen; the folder is deleted at the end.

    Run on a folder git no longer has a worktree for (already landed, but an editor kept writing
    into it, or the shell still sits in the deleted directory), it finishes the cleanup: a branch
    already in the main branch is deleted, its ticket marked DONE, VS Code moved off, folder deleted.

    A sync that stopped on conflicts is finished here when the markers are gone, so resolving the
    files and running this one command is the whole recovery; it refuses, naming the files, while
    any marker remains.

    The main checkout is then recompiled: the VS Code Java extension does not notice files git
    changed underneath it, so the next F5 would otherwise run pre-merge classes and answer HTTP 404
    for routes that now exist.

    A bare name finds the worktree in the repository the ticket's ``repo`` field names (the main
    checkout it merges into is that repository's, cromwell_movie's for a model ticket). A ticket
    naming several repositories has one worktree in each, and one run lands all of them: every
    pre-merge step (the interrupted-sync finish, sync, launch-entry strip, the main-checkout
    check, squash) runs for every worktree first, so a refusal in one repository, named with its
    reason, leaves none merged. Then each main branch is fast-forwarded, the repository the
    others build on first (Ixdar before cromwell_movie); when a later fast-forward fails, the ones
    already done are moved back (``git reset --keep``, so uncommitted edits in a main checkout
    survive). Then every worktree and branch is removed, the ticket is marked DONE once, and each
    main checkout is rebuilt. Pointed at the one worktree a ticket has left, it lands that one.
    A stacked worktree (``--force``) lands alone.

    ``--dry-run`` reads everything and changes nothing: for each worktree it prints the branch,
    its distance from the main branch, the files changed, the launch entries a land would strip,
    any main-checkout edits that would block the fast-forward, then the steps in the order a land
    would run them. A sync's conflicts cannot be known without syncing, so it does not name them.

    A worktree stacked on branches that have not landed (``wt new --base``) is refused, unless
    ``--force``: then the worktree comes off its stack and lands as one commit holding every
    unlanded base under it, for when the top of a stack already carries all of its bases' work.
    Each base is then tagged ``folded/<name>`` at its tip, its worktree and branch are removed, and
    its ticket is marked DONE with a note naming the ticket it landed inside. It refuses while a
    base's worktree has uncommitted changes, which the land would leave behind.

    ``--folded-into <branch>`` retires a worktree whose work already landed inside another one,
    the same way, without merging anything: for a base a ``--force`` land did not retire.

    :param worktree_name: worktree path or bare name, defaulting to the one holding the current directory
    :param message: override the commit message entirely, instead of building it from the ticket
    :param body: commit body: the subject alone, the ticket's changes-made bullets, or its description
    :param keep_launch: keep the ticket-named launch.json entries instead of removing them
    :param keep_worktree: merge but leave the worktree and branch in place
    :param no_build: skip recompiling the main checkout after the merge
    :param no_mark: leave the ticket's status alone instead of marking it DONE
    :param force: land a stacked worktree together with the unlanded bases it sits on
    :param folded_into: the branch this worktree's work already landed inside; retire it, merge nothing
    :param dry_run: print what a land of this ticket would do in every repository, and change nothing
    """
    leftover = worktree.leftover_directory(worktree_name)
    if leftover is not None:
        clean_up_leftover(*leftover)
        return 0
    path, branch, main_branch = worktree.resolve_worktree(worktree_name, allow_rebase=True)
    if folded_into:
        if worktree.changed_files(path):
            raise SystemExit(f"{branch} has uncommitted changes, which retiring it would leave behind")
        print(f"== retiring {branch}: its work landed inside {folded_into}")
        retire_folded_base(
            worktree.main_checkout_of(path), branch, folded_into.strip().lower(), keep_worktree, no_mark
        )
        print("done")
        return 0
    group = worktree.ticket_group(path, branch)
    if dry_run:
        dry_run_report(group, branch, message, body, force, keep_launch)
        return 0
    multiple = len(group) > 1
    subject = message.strip() or default_message(branch, body)
    items = []
    for slot in group:
        slot_path, slot_branch, slot_main = (
            (path, branch, main_branch)
            if slot == path
            else worktree.resolve_worktree(str(slot), allow_rebase=True)
        )
        with naming_repository(slot, multiple):
            items.append(begin_landing(slot_path, slot_branch, slot_main, subject, force, multiple))
    for item in items:
        with naming_repository(item.path, multiple):
            prepare_landing(item, keep_launch)
    fast_forward_all(items, multiple)
    finish_landings(items, keep_worktree, no_mark, no_build, multiple)
    print("done")
    return 0


@dataclass
class Landing:
    """One worktree on its way into its repository's main branch."""

    path: Path
    branch: str
    main_branch: str
    main_checkout: Path
    subject: str
    folded: list
    before: str = ""
    landed: str = ""
    pending: bool = False


@contextmanager
def naming_repository(slot, multiple):
    """Name the repository that refused, when a land spans several and none has merged yet.

    :param slot: the worktree being checked, whose ``.claude/worktrees/<name>`` parents give the repository
    :param multiple: whether the ticket lands in more than one repository
    """
    try:
        yield
    except SystemExit as stop:
        if not multiple or not isinstance(stop.code, str):
            raise
        repo = Path(slot).parent.parent.parent.name
        raise SystemExit(
            f"{repo} refused ({slot}); nothing was merged in any repository, every worktree is as it was "
            f"or already squashed on its branch:\n{stop.code}"
        ) from None


def begin_landing(path, branch, main_branch, subject, force, multiple):
    """Check a worktree can land at all: not stacked, and its main checkout on the main branch.

    :param path: the worktree
    :param branch: its branch
    :param main_branch: the branch it merges into, its base when stacked
    :param subject: the commit message
    :param force: land a stacked worktree together with the bases it sits on
    :param multiple: whether the ticket lands in several repositories
    :return: the :class:`Landing`, unstacked when ``force`` asked for it
    """
    base = worktree.base_branch_of(path, branch)
    if base and not force:
        raise SystemExit(
            f"{branch} is stacked on {base}, which has not landed; land {base} first, or run land "
            f"--force to land {base} inside {branch}"
        )
    if base and multiple:
        raise SystemExit(
            f"{branch} is stacked on {base}; a stacked worktree lands alone, not with its ticket's others"
        )
    # A --force land that stopped (on sync conflicts, say) has already unstacked; the bases it
    # took in are recorded so the land run again still retires them.
    recorded = worktree.git(path, "config", "--get", f"branch.{branch}.{FOLDED_KEY}", check=False)
    folded = unstack(path, branch) if base else recorded.split()
    if folded:
        # resolve_worktree named the base as the branch to land onto; off the stack it is main.
        main_branch = worktree.main_branch_of(path)
    where = f" in {path.parent.parent.parent.name}" if multiple else ""
    print(f"== landing {branch}{where} as: {subject.splitlines()[0]}")
    main_checkout = worktree.main_checkout_of(path)
    head = worktree.git(main_checkout, "symbolic-ref", "--quiet", "--short", "HEAD", check=False)
    if head != main_branch:
        raise SystemExit(f"main checkout {main_checkout} is on {head!r}, not {main_branch!r}; refusing")
    return Landing(path, branch, main_branch, main_checkout, subject, folded)


def prepare_landing(item, keep_launch):
    """Every step before the merge: finish a stopped sync, sync, strip launch entries, squash.

    A worktree with no change left is either already in the main branch, or already squashed on
    its branch by an earlier land that stopped, and is then ready to fast-forward.

    :param item: the :class:`Landing`
    :param keep_launch: keep the ticket-named launch.json entries
    """
    path, branch, main_branch = item.path, item.branch, item.main_branch
    finish_interrupted_sync(path, branch, main_branch)
    ahead, behind = worktree.ahead_behind(path, branch, main_branch)
    squashed = not worktree.changed_files(path) and ahead > 0 and behind == 0
    if not squashed:
        print(f"== sync {branch} onto {main_branch}")
        worktree.sync(path, branch, main_branch)

    if not keep_launch:
        removed = worktree.strip_ticket_launch_entries(path)
        if removed:
            print(f"== removed ticket launch entries: {', '.join(removed)}")

    if worktree.changed_files(path):
        require_clean_main_files(path, item.main_checkout)
        print(f"== squash-commit {branch}")
        worktree.commit(path, branch, main_branch, item.subject)
        item.pending = True
    elif squashed:
        print(f"== {branch} is already squashed on its branch; ready to fast-forward")
        item.pending = True
    else:
        require_already_merged(item.main_checkout, branch, main_branch)
    if item.pending:
        item.landed = worktree.git(path, "rev-parse", "--short", "HEAD")


def fast_forward_all(items, multiple):
    """Fast-forward each main branch in order, moving the finished ones back if a later one fails.

    :param items: the :class:`Landing` list, the repository the others build on first
    :param multiple: whether the ticket lands in several repositories
    """
    done = []
    for item in (one for one in items if one.pending):
        print(f"== fast-forward {item.main_branch} in {item.main_checkout}")
        item.before = worktree.git(item.main_checkout, "rev-parse", "HEAD")
        merge = subprocess.run(
            ["git", "-C", str(item.main_checkout), "merge", "--ff-only", item.branch],
            capture_output=True,
            text=True,
        )
        if merge.returncode != 0:
            undone = roll_back(done)
            where = f"{item.main_checkout.name}: " if multiple else ""
            raise SystemExit(
                f"{where}fast-forward failed; the commit {item.landed} is on {item.branch}, nothing removed:\n"
                f"{merge.stderr.strip()}" + undone
            )
        done.append(item)
        print(
            f"{item.main_branch} is now at {worktree.git(item.main_checkout, 'rev-parse', '--short', 'HEAD')}"
        )
    for item in done:
        record_perf(item.path, item.branch)


def roll_back(done):
    """Move the main branches already fast-forwarded back to where they were.

    ``reset --keep`` moves the branch and refuses rather than overwrite an uncommitted edit.

    :param done: the :class:`Landing` list already merged, in merge order
    :return: a line per repository for the refusal message, empty when nothing had merged
    """
    lines = []
    for item in reversed(done):
        back = subprocess.run(
            ["git", "-C", str(item.main_checkout), "reset", "--keep", item.before],
            capture_output=True,
            text=True,
        )
        if back.returncode == 0:
            lines.append(f"rolled back {item.main_checkout} to {item.before[:9]}")
        else:
            lines.append(
                f"could not roll back {item.main_checkout}: run `git -C {item.main_checkout} reset --keep "
                f"{item.before}` ({back.stderr.strip()})"
            )
    return "\n== " + "\n== ".join(lines) if lines else ""


def finish_landings(items, keep_worktree, no_mark, no_build, multiple):
    """Remove every worktree and branch, mark the ticket DONE once, record the event, rebuild.

    :param items: the merged :class:`Landing` list
    :param keep_worktree: leave the worktrees and branches in place
    :param no_mark: leave the ticket's status alone
    :param no_build: skip recompiling the main checkouts
    :param multiple: whether the ticket landed in several repositories
    """
    close_last = not keep_worktree and editor.running_in_vscode()
    for item in items:
        if not keep_worktree and not close_last:
            editor.close_and_remove(item.path, item.main_checkout, remove=False)
        if keep_worktree:
            print(f"== kept worktree {item.path} and branch {item.branch}")
            continue
        print(f"== remove worktree {item.path} and branch {item.branch}")
        worktree.remove_worktree_record(item.main_checkout, item.path)
        worktree.git(item.main_checkout, "branch", "-d", item.branch)
        if not close_last:
            editor.remove_folder(item.path)

    branch = items[0].branch
    if not no_mark:
        mark_ticket_done(branch, landed=[item.path for item in items])
    for item in items:
        for base in item.folded:
            retire_folded_base(item.main_checkout, base, branch, keep_worktree, no_mark)
    ticket = worktree.ticket_for(branch) or {}
    commits = [worktree.git(item.main_checkout, "rev-parse", "--short", "HEAD") for item in items]
    events.record(
        "landed",
        ticket.get("id", branch),
        commit=(
            ", ".join(f"{item.main_checkout.name} {sha}" for item, sha in zip(items, commits))
            if multiple
            else commits[0]
        ),
        branch=", ".join(dict.fromkeys(item.main_branch for item in items)),
    )
    try:
        if not no_build:
            for item in items:
                rebuild_main_checkout(item.main_checkout)
    finally:
        for item in items:
            if close_last:
                editor.close_and_remove_after_exit(item.path, item.main_checkout, ticket.get("id", branch))
            elif not keep_worktree:
                editor.remove_folder(item.path)


def dry_run_report(group, branch, message, body, force, keep_launch):
    """Print what a land of the ticket would do in every repository, changing nothing.

    :param group: the ticket's worktrees in landing order
    :param branch: the ticket's branch name
    :param message: the commit message override, or ""
    :param body: which ticket field becomes the commit body
    :param force: whether ``--force`` was given
    :param keep_launch: whether launch entries would be kept
    """
    subject = message.strip() or default_message(branch, body)
    print(f"== dry run: land {branch} as: {subject.splitlines()[0]}")
    print(
        f"   {len(group)} worktree(s), landing order: "
        + ", ".join(one.parent.parent.parent.name for one in group)
    )
    refusals = []
    for slot in group:
        repo = slot.parent.parent.parent.name
        path, slot_branch, main_branch = worktree.resolve_worktree(str(slot), allow_rebase=True)
        main_checkout = worktree.main_checkout_of(path)
        head = worktree.git(main_checkout, "symbolic-ref", "--quiet", "--short", "HEAD", check=False)
        ahead, behind = worktree.ahead_behind(path, slot_branch, main_branch)
        changed = worktree.changed_files(path)
        print(f"-- {repo}: {path}")
        print(f"   branch {slot_branch} onto {main_branch}: {ahead} commit(s) ahead, {behind} behind")
        print(f"   main checkout {main_checkout} is on {head!r}")
        print(f"   {len(changed)} changed file(s) in the worktree")
        if worktree.base_branch_of(path, slot_branch) and (not force or len(group) > 1):
            refusals.append(f"{repo}: stacked on a branch that has not landed")
        if head != main_branch:
            refusals.append(f"{repo}: main checkout is on {head!r}, not {main_branch!r}")
        if worktree.rebase_in_progress(path):
            markers = worktree.conflict_markers(path)
            print(f"   a sync is in progress; conflict markers remain: {bool(markers)}")
            if markers:
                refusals.append(f"{repo}: a sync is in progress with conflict markers remaining")
        entries = [] if keep_launch else stripped_entries(path)
        print(f"   launch entries a land would strip: {', '.join(entries) if entries else 'none'}")
        overlap = overlapping_files(path, main_checkout) if changed else []
        if overlap:
            refusals.append(
                f"{repo}: main checkout has uncommitted edits to {len(overlap)} file(s) this change touches"
            )
            print("   main checkout edits that block the fast-forward: " + ", ".join(overlap[:8]))
    print("== steps, in order")
    steps = []
    for slot in group:
        repo = slot.parent.parent.parent.name
        steps.append(
            f"{repo}: finish an interrupted sync, sync onto its main branch, strip launch entries, squash-commit"
        )
    for slot in group:
        steps.append(
            f"{slot.parent.parent.parent.name}: fast-forward its main branch (undone with reset --keep if a later one fails)"
        )
    steps.append("remove " + ", ".join(str(slot) for slot in group) + " and their branches")
    steps.append(f"mark {branch.upper()} DONE once")
    steps.append("record the landed event and rebuild each main checkout that has a pom.xml")
    for number, step in enumerate(steps, 1):
        print(f"   {number}. {step}")
    if refusals:
        print("== a land now would refuse:")
        for refusal in refusals:
            print(f"   {refusal}")
    else:
        print("== no refusal found without running the sync (its conflicts cannot be known in advance)")
    print("dry run; nothing changed")


def stripped_entries(path):
    """The ticket-named launch entries a land would remove, read without writing anything.

    :param path: the worktree
    :return: the entry names, empty without a launch.json
    """
    launch = path / ".vscode" / "launch.json"
    if not launch.exists():
        return []
    prefixes = worktree.ticket_prefixes()
    return worktree.remove_launch_entries(
        launch.read_text(encoding="utf-8"), lambda entry: worktree.names_a_ticket(entry, prefixes)
    )[1]


def record_perf(path, branch):
    """Record the landed ticket's measured benchmark times as master's baseline; only warns.

    :param path: the worktree, whose ``tmp/<branch>-perf.json`` holds its last perf check
    :param branch: its branch, now landed
    """
    try:
        perf_records.record_landing(path, branch, worktree.git(path, "rev-parse", "HEAD"))
    except (Exception, SystemExit) as problem:  # the merge is done; a missed record only costs a rerun
        print(f"== perf record: failed ({problem}); the next wt perf runs master fresh")


def unstack(path, branch):
    """Take a stacked worktree off its stack so its sync replays every unlanded base's commits too.

    The bases are walked down to the lowest one that has not landed. The worktree inherits that
    base's fork, if it has one (its own base already landed), so commits that landed under other
    hashes are not replayed again; otherwise the sync replays everything from the main branch up.

    :param path: the stacked worktree
    :param branch: its branch
    :return: the unlanded bases, nearest first
    """
    chain = []
    base = worktree.base_branch_of(path, branch)
    while base:
        if base in chain or base == branch:
            raise SystemExit(f"the stack under {branch} loops through {base}; refusing")
        chain.append(base)
        base = worktree.base_branch_of(path, base)
    head = worktree.git(path, "rev-parse", "HEAD")
    for base in chain:
        slot = worktree_of_branch(path, base)
        if slot and worktree.changed_files(slot):
            raise SystemExit(
                f"{base} has uncommitted changes in {slot}, which landing {branch} would leave "
                f"behind; commit them on {base} or carry them into {branch} first"
            )
        contained = subprocess.run(["git", "-C", str(path), "merge-base", "--is-ancestor", base, head])
        if contained.returncode != 0:
            print(
                f"== {base}'s commits are not in {branch}'s history; landing assumes {branch}'s "
                f"diff carries them (tag folded/{base} keeps them either way)"
            )
    fork = worktree.stack_fork_of(path, chain[-1])
    worktree.git(path, "config", "--unset", f"branch.{branch}.{worktree.BASE_KEY}", check=False)
    if fork:
        worktree.git(path, "config", f"branch.{branch}.{worktree.FORK_KEY}", fork)
    else:
        worktree.git(path, "config", "--unset", f"branch.{branch}.{worktree.FORK_KEY}", check=False)
    worktree.git(path, "config", f"branch.{branch}.{FOLDED_KEY}", " ".join(chain))
    print(f"== --force: {branch} is off its stack and lands with {', '.join(chain)}")
    return chain


def worktree_of_branch(path, branch):
    """The worktree that has a branch checked out, or None.

    :param path: any checkout of the repository
    :param branch: the branch name
    :return: the worktree directory, or None when no worktree holds the branch
    """
    slot = None
    for line in worktree.git(path, "worktree", "list", "--porcelain").splitlines():
        if line.startswith("worktree "):
            slot = Path(line[len("worktree ") :])
        elif line == f"branch refs/heads/{branch}":
            return slot
    return None


def retire_folded_base(main_checkout, base, branch, keep_worktree, no_mark):
    """Close a base that landed inside the worktree above it: tag it, remove it, mark it DONE.

    :param main_checkout: the repository's main checkout
    :param base: the folded base's branch
    :param branch: the branch it landed inside
    :param keep_worktree: leave the base's worktree and branch in place
    :param no_mark: leave the base's ticket alone
    """
    tag = f"folded/{base}"
    if not worktree.git(main_checkout, "rev-parse", "--verify", "--quiet", f"refs/heads/{base}", check=False):
        print(f"== {base} is already gone; nothing to retire")
        return
    if worktree.git(main_checkout, "rev-parse", "--verify", "--quiet", f"refs/tags/{tag}", check=False):
        print(f"== tag {tag} already exists; left as it is")
    else:
        worktree.git(main_checkout, "tag", "-a", tag, "-m", f"landed inside {branch}", f"refs/heads/{base}")
        print(f"== tagged {tag} at {worktree.git(main_checkout, 'rev-parse', '--short', tag + '^{}')}")
    slot = worktree_of_branch(main_checkout, base)
    if keep_worktree:
        print(f"== kept {base}'s worktree and branch")
    else:
        print(f"== remove {base}'s worktree and branch")
        if slot:
            editor.close_and_remove(slot, main_checkout, remove=False)
            worktree.remove_worktree_record(main_checkout, slot)
        worktree.git(main_checkout, "branch", "-D", base)
        if slot:
            editor.remove_folder(slot)
    ticket = worktree.ticket_for(base)
    if no_mark or not ticket:
        return
    into = (worktree.ticket_for(branch) or {}).get("id", branch)
    note = f"Landed {datetime.date.today().isoformat()} inside {into} (ixd land --force); its branch is tag {tag}"
    done = "the merge itself is done"
    if worktree.ticket_command("update", ticket["id"], "--add-changes", note, after=done):
        worktree.ticket_command("mark", "done", ticket["id"], after=done)


def clean_up_leftover(slot, main_checkout):
    """Finish a land that stopped after the merge: branch gone, ticket DONE, editor off, folder gone.

    Landing or removing a worktree an editor still shows leaves a folder the editor keeps writing
    into, and a shell whose current directory was deleted. A land that stopped there also left its
    branch and an unmarked ticket; when the branch is already in the main branch, both are finished
    here. Nothing is merged here, and an unmerged branch is left alone.

    :param slot: the ``.claude/worktrees/<name>`` directory
    :param main_checkout: the repository's main checkout
    """
    branch = worktree.git(main_checkout, "show-ref", "--verify", f"refs/heads/{slot.name}", check=False)
    state = f"branch {slot.name} still exists" if branch else f"branch {slot.name} is gone"
    print(f"== {slot.name}: git has no worktree there ({state}); cleaning up what is left")
    main_branch = worktree.git(main_checkout, "symbolic-ref", "--quiet", "--short", "HEAD", check=False)
    merged = not branch or (
        subprocess.run(
            ["git", "-C", str(main_checkout), "merge-base", "--is-ancestor", slot.name, main_branch],
            capture_output=True,
        ).returncode
        == 0
    )
    if branch and merged:
        print(f"== {slot.name} is already in {main_branch}; deleting the branch")
        worktree.git(main_checkout, "branch", "-d", slot.name)
    elif branch:
        print(f"== {slot.name} is not in {main_branch}; branch and ticket left alone")
    ticket = worktree.ticket_for(slot.name)
    if merged and ticket and ticket.get("status") != "DONE":
        mark_ticket_done(slot.name, landed=slot)
    if editor.running_in_vscode():
        editor.close_and_remove_after_exit(slot, main_checkout, (ticket or {}).get("id", slot.name))
    else:
        editor.close_and_remove(slot, main_checkout)
    if worktree.enclosing_worktree_slot(worktree.shell_directory()) == slot:
        print(f"your shell is still in the deleted folder: cd {main_checkout}")
    print("done")


def finish_interrupted_sync(path, branch, main_branch):
    """Complete a sync that stopped on conflicts, once the working tree no longer holds markers.

    This is `ixd wt continue` run on the user's behalf: the resolved files are staged, the rebase
    step is committed, and the change is unpacked as an uncommitted diff again, so the land can go
    on as if the sync had never stopped. Markers still present are a refusal, not a prompt.

    :param path: the worktree directory
    :param branch: its branch
    :param main_branch: the branch being landed onto
    """
    if not worktree.rebase_in_progress(path):
        return
    markers = worktree.conflict_markers(path)
    if markers:
        raise SystemExit(
            f"{branch}: a sync is in progress and conflict markers remain in:\n{markers}\n"
            f"resolve them and run land again, or run `ixd wt abort {branch}` to drop the sync"
        )
    print(f"== finishing the interrupted sync of {branch} (conflicts resolved)")
    worktree.continue_rebase(path, branch, main_branch)


def default_message(branch, body):
    """Build the commit subject, and body, from the ticket named like the branch.

    :param branch: the worktree's branch, such as ``craw-27``
    :param body: which ticket field becomes the commit body, if any
    :return: ``CRAW-27: <title>`` with the chosen body, or the branch name when there is no ticket
    """
    ticket = worktree.ticket_for(branch)
    if not ticket or not ticket.get("title"):
        return branch
    subject = f"{ticket.get('id', branch.upper())}: {ticket['title']}"
    if body == "changes" and ticket.get("changes-made"):
        return subject + "\n\n" + "\n".join(f"- {entry}" for entry in ticket["changes-made"])
    if body == "description" and ticket.get("description"):
        return subject + "\n\n" + ticket["description"]
    return subject


def require_clean_main_files(path, main_checkout):
    """Refuse before the squash commit when the main checkout has uncommitted edits to files the change touches.

    Git will not fast-forward over them, so without this the land would stop after committing on the
    branch, which leaves it behind master once those edits are committed.

    :param path: the worktree, its change as the uncommitted diff
    :param main_checkout: the repository's main checkout
    """
    overlap = overlapping_files(path, main_checkout)
    if overlap:
        raise SystemExit(
            f"the main checkout {main_checkout} has uncommitted edits to files this change touches, "
            f"which the fast-forward would overwrite; commit or move them first; nothing was committed or merged:\n"
            + "\n".join(f"  {name}" for name in overlap)
        )


def overlapping_files(path, main_checkout):
    """The files both the worktree's change and the main checkout's uncommitted edits touch.

    :param path: the worktree, its change as the uncommitted diff
    :param main_checkout: the repository's main checkout
    :return: sorted file names
    """

    def touched(checkout):
        status = worktree.git(checkout, "status", "--porcelain", "--untracked-files=all")
        return {line[3:].split(" -> ")[-1].strip('"') for line in status.splitlines() if line.strip()}

    return sorted(touched(path) & touched(main_checkout))


def require_already_merged(main_checkout, branch, main_branch):
    """Refuse to clean up a branch with nothing to land unless the main branch already holds it.

    :param main_checkout: the repository's main checkout
    :param branch: the worktree's branch
    :param main_branch: the branch being landed onto
    """
    ancestor = subprocess.run(
        ["git", "-C", str(main_checkout), "merge-base", "--is-ancestor", branch, main_branch],
        capture_output=True,
        text=True,
    )
    if ancestor.returncode != 0:
        raise SystemExit(f"{branch} has no uncommitted change but is not merged into {main_branch}; refusing")
    print(f"== {branch} already merged into {main_branch}; cleaning up only")


def mark_ticket_done(branch, landed=None):
    """Mark the branch's ticket DONE, now that its change is on the main branch.

    A failure here only warns: the merge has already happened, so aborting would leave a worse state
    than an unmarked ticket. A branch with no ticket is fine. A ticket naming several repositories
    stays unmarked while a worktree of it is left in another one, so the last land marks it.

    :param branch: the worktree's branch, whose upper-cased name is the ticket id
    :param landed: the worktree just landed, or the list of them, which do not count as ones left
    """
    ticket = worktree.ticket_for(branch)
    if not ticket:
        print(f"== ticket: no {branch.upper()} in {TICKET_REPO}; nothing to mark")
        return
    gone = [landed] if isinstance(landed, Path) else list(landed or [])
    remaining = [one for one in worktree.ticket_worktrees(branch) if one not in gone]
    if remaining:
        print(
            f"== ticket: {ticket['id']} left as it is; still has worktree(s) in "
            + ", ".join(str(one) for one in remaining)
            + " (the last one to land marks it DONE)"
        )
        return
    worktree.ticket_command("mark", "done", ticket["id"], after="the merge itself is done")


def rebuild_main_checkout(main_checkout):
    """Recompile the main checkout so a scene launched from it picks up the merge.

    :param main_checkout: the repository's main checkout
    """
    if not (main_checkout / "pom.xml").exists():
        return
    # The whole reactor: `-pl` would resolve the skipped modules from ~/.m2, which every
    # worktree shares at one version.
    command = ["mvn", "-q", "compile"]
    print(f"== rebuild {main_checkout} ({' '.join(command)})")
    result = subprocess.run(
        worktree.resolved(command), cwd=str(main_checkout), capture_output=True, text=True
    )
    if result.returncode != 0:
        raise SystemExit(
            "rebuild failed (the merge itself is done):\n" + (result.stderr or result.stdout).strip()[-3000:]
        )
    print("rebuilt; restart any running scene to pick up the merge")
