"""Verify a worktree's work and hand it to the user."""

import fnmatch
import hashlib
import json
import re
import subprocess
import time
import xml.etree.ElementTree as ElementTree
from typing import Annotated

from ... import (
    diagnostics,
    launch_check,
    perf,
    proposal_files,
    review_gates,
    reuse,
    watertight,
    webbuild,
    worktree,
)
from ...registry import CliOption, cli_command
from ..review import review as review_command

VERIFY_TESTS = "verify-tests"
GEN_DOCS_SOURCE = "ixdar_automation_cli/cli_commands/gen_docs.py"
AUTOFIX_REPO = "autofix"
AUTOFIX_RULE = re.compile(
    r"^src/main/java/ixdar/autofix/(?:checkstyle/(?P<check>\w+Check)|recipes/(?:\w+/)*(?P<recipe>\w+Recipe))\.java$"
)
FIXTURE_ROOT = "src/test/resources/fixtures"
FIXTURE_FILES = ("Before.java", "After.java")
FIXTURE_HELPER_MARK = "Fixture"
CHANGED_FILE = re.compile(r"^diff --git a/.+? b/(?P<path>.+)$", re.MULTILINE)


@cli_command
def done(
    worktree_name: Annotated[str, CliOption(positional=True)] = "",
    fresh_baseline: bool = False,
) -> int:
    """Run every gate on a worktree's change and mark its ticket REVIEW once all of them pass.

    Before sync and after generation, reject images, Blender files and backups, Blender scripts
    and Python geometry helpers in all linked proposals. Keep review evidence under ignored tmp/.
    Check the ticket, diagnostics, media, reuse, Java edits, duplication, watertight meshes and film gates.
    Name the node with inward or folded shells in changed DSL outputs, including those hidden by mirrors.
    Then build, check the generated docs and web bundle, run the ticket's
    verify-tests, time its perf-benchmarks against master, and run its launch entry headless,
    refusing a run that never reaches the change. Each refusal says what to fix. Without a pom.xml
    the gate is evidence under tmp/; autofix runs its rule fixtures and its own tests instead.

    :param worktree_name: worktree path or bare name, defaulting to the one holding the current directory
    :param fresh_baseline: run master's side of the benchmarks again, ignoring the recorded baselines
    """
    path, branch, main_branch = worktree.resolve_worktree(worktree_name)
    proposal_files.require_clean_proposal(path, branch)
    tests = (worktree.ticket_for(branch) or {}).get(VERIFY_TESTS) or []
    print(
        f"== done {branch}: sync, check reuse, Java methods, comments and duplication, count production meshes watertight and every changed DSL output's winding, build, check generated docs, run the named tests, time the benchmarks, run the launch entry "
        f"and check it runs the change, mark REVIEW once every worktree of the ticket passed"
    )
    worktree.sync(path, branch, main_branch)
    require_ticket_record(path, branch)
    require_no_leftover_diagnostics(path, branch)
    require_no_stray_media(path, branch)
    require_reuse_checks(path, branch)
    require_java_checks(path)
    review_gates.require_review_gates(path, branch, watertight.require_watertight(path, branch))
    if not (path / "pom.xml").exists():
        return finish_without_maven(path, branch)
    if worktree.main_checkout_of(path).name == AUTOFIX_REPO:
        return finish_autofix(path, branch, main_branch)
    build(path)
    require_generated_docs_current(path)
    webbuild.require_web_build(path, branch)
    refreshed = worktree.refresh_ide_classes(path)
    if refreshed:
        print(
            f"== IDE classes: {', '.join(module.name for module in refreshed)} target-ide/ now hold the build"
        )
    if tests:
        run_named_tests(path, tests)
    perf.check(path, branch, fresh_baseline=fresh_baseline)
    entry = require_launch_entry(path, branch)
    print(f"== launch entry: {entry.get('name')} (scene {entry.get('args')})")
    started = time.time()
    places = list(dict.fromkeys([path, *worktree.ticket_worktrees(branch)]))
    ticket = worktree.ticket_for(branch) or {}
    for line in launch_check.check(path, branch, entry, ticket, main_branch, places):
        print(f"   {line}")
    require_scene_loaded(path, started)
    mark_review(branch, path)
    return 0


SCENE_FAILURES = ("DSL load failed", 'Exception in thread "main"')


def require_scene_loaded(path, since):
    """Refuse a launch whose scene logged a load failure, which ``ixdar-cli launch`` exits 0 on.

    A scene that cannot load its DSL (an unknown node, a parse error) still opens, takes a
    screenshot of an empty view and exits cleanly, so the launch step's exit code says nothing.
    The scene logs written since the launch began are read for the failure lines instead.

    :param path: the worktree directory
    :param since: the time the launch began, as from ``time.time()``
    """
    # A latest-<scene>.log link whose run is gone is no log of this launch.
    logs = [
        log for log in (path / "tmp" / "logs").glob("*.log") if log.exists() and log.stat().st_mtime >= since
    ]
    failures = [
        f"{log.relative_to(path)}: {line.strip()}"
        for log in logs
        for line in log.read_text(encoding="utf-8", errors="replace").splitlines()
        if any(marker in line for marker in SCENE_FAILURES)
    ]
    if failures:
        raise SystemExit(
            "the launch entry's scene did not load what it opens; nothing marked.\n"
            + "\n".join(f"  {failure}" for failure in failures[:10])
        )
    print(f"== scene loaded: {len(logs)} log(s) from this launch, no load failure")


def finish_without_maven(path, branch):
    """The gate for a worktree whose repository is not a Maven project: evidence under tmp/, then REVIEW.

    :param path: the worktree directory
    :param branch: its branch
    :return: 0 once the ticket is marked
    """
    print(
        "== no pom.xml here (not a Maven project): build, named tests, benchmarks and the launch entry "
        "are skipped; they are Ixdar's"
    )
    evidence = (
        [entry for entry in (path / "tmp").rglob("*") if entry.is_file()] if (path / "tmp").is_dir() else []
    )
    if not evidence:
        raise SystemExit(
            f"{branch}: tmp/ holds no file, so nothing shows the change working; the ticket is not marked. "
            f"Put the evidence there (a screenshot, or the output of the command that shows it working) "
            f"and run `ixd wt done` again."
        )
    print(f"== evidence: {len(evidence)} file(s) under tmp/")
    entry = worktree.entry_for_ticket(path, branch) if (path / ".vscode" / "launch.json").is_file() else None
    if entry is not None:
        print(
            f"== launch entry: {entry.get('name')} (scene {entry.get('args')}), run through Ixdar's ixdar-cli"
        )
        _, _, main_branch = worktree.resolve_worktree(str(path))
        places = list(dict.fromkeys([path, *worktree.ticket_worktrees(branch)]))
        started = time.time()
        with watertight.ixdar_cli_project(path, branch) as (project, scene_checkout):
            lines = launch_check.check(
                path, branch, entry, worktree.ticket_for(branch) or {}, main_branch, places, project=project
            )
        for line in lines:
            print(f"   {line}")
        require_scene_loaded(scene_checkout, started)
    mark_review(branch, path)
    return 0


def finish_autofix(path, branch, main_branch):
    """The gate for an autofix worktree: fixtures for every changed rule, then autofix's own tests.

    Ixdar's verify-tests, benchmarks and launch entry do not apply to the checkstyle and recipe
    repository. Each check or recipe the change adds or edits needs ``Before.java`` (the error it
    catches or fixes) and ``After.java`` (the fixed file it expects) under
    ``src/test/resources/fixtures/<Rule>/``, and a ``<Rule>Test`` that reads them and ran. The whole
    suite must pass with at least one test run; the counts go to ``tmp/<branch>-autofix-tests.txt``.

    :param path: the worktree directory
    :param branch: its branch
    :param main_branch: the branch its change sits on
    :return: 0 once the worktree's pass is recorded
    """
    print(
        "== autofix: its own build and tests and the rule fixtures; Ixdar's tests, benchmarks and launch entry do not apply"
    )
    rules = changed_rules(path, main_branch)
    require_rule_fixtures(path, rules)
    started = time.time()
    worktree.run_step("autofix tests", ["mvn", "-q", "test"], path)
    suites = {}
    for report in (path / "target" / "surefire-reports").glob("TEST-*.xml"):
        if report.stat().st_mtime < started:
            continue
        suite = ElementTree.parse(report).getroot()
        tests = int(suite.get("tests", 0))
        failed = int(suite.get("failures", 0)) + int(suite.get("errors", 0))
        suites[report.stem.removeprefix("TEST-").rsplit(".", 1)[-1]] = (tests, failed)
    run = sum(tests for tests, _ in suites.values())
    failed = sum(failures for _, failures in suites.values())
    if run == 0 or failed:
        raise SystemExit(f"autofix tests: {run} run, {failed} failed; nothing marked.")
    unrun = [rule for rule in rules if suites.get(f"{rule}Test", (0, 0))[0] == 0]
    if unrun:
        raise SystemExit(
            f"no test ran for {', '.join(unrun)}; nothing marked. Each changed check or recipe needs a "
            f"<Rule>Test that runs its fixtures."
        )
    summary = path / "tmp" / f"{branch}-autofix-tests.txt"
    summary.parent.mkdir(parents=True, exist_ok=True)
    summary.write_text(
        "".join(
            f"{name}: {tests} run, {failures} failed\n" for name, (tests, failures) in sorted(suites.items())
        ),
        encoding="utf-8",
    )
    print(
        f"== autofix tests: {run} run in {len(suites)} class(es), 0 failed; saved to {summary.relative_to(path)}"
    )
    mark_review(branch, path)
    return 0


def changed_rules(path, main_branch):
    """The checks and recipes the change adds or edits, by class name.

    :param path: an autofix worktree
    :param main_branch: the branch its change sits on
    :return: rule class names, such as ``SystemPropertyOutsideRegistryCheck``, in diff order
    """
    _, diff = worktree.change_diff(path, main_branch)
    rules = []
    for match in CHANGED_FILE.finditer(diff):
        rule = AUTOFIX_RULE.match(match.group("path"))
        if rule and (path / match.group("path")).is_file():
            rules.append(rule.group("check") or rule.group("recipe"))
    return list(dict.fromkeys(rules))


def require_rule_fixtures(path, rules):
    """Refuse a changed check or recipe without its fixture pair and a test that reads it.

    :param path: an autofix worktree
    :param rules: rule class names from ``changed_rules``
    """
    missing = []
    for rule in rules:
        folder = path / FIXTURE_ROOT / rule
        missing += [
            f"{FIXTURE_ROOT}/{rule}/{name}" for name in FIXTURE_FILES if not (folder / name).is_file()
        ]
        tests = list((path / "src" / "test" / "java").rglob(f"{rule}Test.java"))
        if not any(FIXTURE_HELPER_MARK in test.read_text(encoding="utf-8") for test in tests):
            missing.append(f"a {rule}Test that reads those fixtures")
    if missing:
        raise SystemExit(
            "a changed check or recipe lacks its fixtures; nothing marked.\n"
            + "\n".join(f"  {item}" for item in missing)
            + "\nBefore.java shows the error the rule catches or fixes (a check marks each reported line "
            "with a trailing `// violation`), After.java the fixed file it expects; the test runs both "
            "(CheckFixture for a check)."
        )
    print(f"== rule fixtures: {len(rules)} changed rule(s), each with Before.java, After.java and its test")


def run_named_tests(path, tests):
    """Run the ticket's verify-tests and refuse unless every selector ran a test and all passed.

    The pom sets ``failIfNoSpecifiedTests=false``, which every module without a matching test
    needs, so a misspelt selector passes Maven silently. The reports the run wrote are read
    instead: each selector's class pattern must match a report, and zero tests run refuses.

    :param path: the worktree directory
    :param tests: Maven ``-Dtest`` selectors, such as ``GoldenFingerprintTest`` or ``Ring*Test#escape``
    """
    started = time.time()
    worktree.run_step("named tests", ["mvn", "-q", "test", f"-Dtest={','.join(tests)}"], path)
    run = failed = 0
    classes = []
    for report in path.glob("*/target/surefire-reports/TEST-*.xml"):
        if report.stat().st_mtime < started:
            continue
        suite = ElementTree.parse(report).getroot()
        run += int(suite.get("tests", 0))
        failed += int(suite.get("failures", 0)) + int(suite.get("errors", 0))
        classes.append(report.stem.removeprefix("TEST-").rsplit(".", 1)[-1])
    unmatched = [
        selector
        for selector in tests
        if not any(fnmatch.fnmatchcase(name, selector.split("#")[0]) for name in classes)
    ]
    if run == 0 or failed or unmatched:
        raise SystemExit(
            f"named tests {', '.join(tests)}: {run} run, {failed} failed"
            + (f", no test matched {', '.join(unmatched)}" if unmatched else "")
            + "; nothing marked. Fix the selectors with generate_board.py update "
            "--remove-verify-test / --add-verify-test."
        )
    print(f"== named tests: {run} run, 0 failed")


def require_ticket_record(path, branch):
    """Refuse a ticket whose record does not say why the change exists, and a bug that does not show
    its incident fixed.

    Every ticket needs its ``review-summary``, the plain-words account ``ixd review`` opens with. A
    ticket of kind ``bug`` needs its ``incident`` (what went wrong and where) and an
    ``incident-check``: the incident's own case re-run with the fix, naming a capture under the
    worktree's ``tmp/`` (or the ticket's worktree in another repository) that exists.

    :param path: the worktree directory
    :param branch: its branch, whose upper-cased name is the ticket id
    """
    ticket = worktree.ticket_for(branch) or {}
    ticket_id = ticket.get("id", branch.upper())
    update = f"generate_board.py update {ticket_id}"
    if not (ticket.get("review-summary") or "").strip():
        raise SystemExit(
            f"{ticket_id} has no review-summary, so the review page cannot say why the change exists; "
            f'nothing marked. Set it: {update} --review-summary "<what changed, in one sentence; why it '
            f'is needed, in one>"'
        )
    if ticket.get("kind") != "bug" and not (ticket.get("incident") or "").strip():
        print("== ticket record: review summary present")
        return
    if not (ticket.get("incident") or "").strip():
        raise SystemExit(
            f"{ticket_id} is a bug with no incident; nothing marked. Find what showed it (the ticket, "
            f'file and capture) and set it: {update} --incident "..."'
        )
    check = (ticket.get("incident-check") or "").strip()
    places = [path] + [other for other in worktree.ticket_worktrees(branch) if other != path]
    named = re.findall(r"tmp/[^\s,;:'\")]+", check.replace("\\", "/"))
    found = [name for name in named if any((place / name.rstrip(".")).is_file() for place in places)]
    if not check or not found:
        raise SystemExit(
            f"{ticket_id} records an incident, and its incident-check does not show the incident's own case re-run "
            f"with the fix; nothing marked.\n  incident: {ticket['incident']}\n  incident-check: "
            f"{check or '(none)'}\nRe-run that case (the model, DSL or scene that showed it, with any "
            f"workaround it carried removed), capture it under tmp/, and say what it shows now: "
            f'{update} --incident-check "<what was re-run>; <what it shows>; tmp/<capture>.png"'
        )
    print(f"== ticket record: review summary present; incident re-run, shown in {', '.join(found)}")


def require_no_leftover_diagnostics(path, branch):
    """Refuse when the diff adds debugging scaffolding the ticket's definition of done never names.

    :param path: the worktree directory
    :param branch: its branch, whose upper-cased name is the ticket id
    """
    ticket = worktree.ticket_for(branch) or {}
    findings = diagnostics.scan(path)
    left = diagnostics.unaccounted(findings, ticket.get("definition-of-done", ""))
    if not left:
        print(f"== diagnostics: {len(findings)} added, all named in the definition of done")
        return
    listing = "\n".join(f"  {finding.describe()}" for finding in left)
    ticket_id = ticket.get("id", branch.upper())
    raise SystemExit(
        f"the diff adds {len(left)} diagnostic(s) the definition of done of {ticket_id} does not "
        f"name; nothing marked.\n{listing}\nStrip each one (ask the running scene through an "
        f"ixdar-cli probe instead of committing a log line), or, when it is meant to land, name "
        f"it in the DoD: generate_board.py update {ticket_id} --append-definition-of-done "
        f'"Keeps <identifier>: <why>."'
    )


def require_no_stray_media(path, branch):
    """Check remaining meshes and videos after the unconditional proposal exclusions.

    :param path: the worktree directory
    :param branch: its branch, whose upper-cased name is the ticket id
    """
    ticket = worktree.ticket_for(branch) or {}
    findings = diagnostics.added_media(path)
    left = diagnostics.unaccounted(findings, ticket.get("definition-of-done", ""))
    if not left:
        print(
            f"== media: {len(findings)} video or mesh file(s) added outside tmp/, all named in the definition of done"
        )
        return
    ticket_id = ticket.get("id", branch.upper())
    meshes = [finding.path for finding in left if finding.kind == "glb"]
    others = [finding.path for finding in left if finding.kind != "glb"]
    message = [f"the diff carries {len(left)} file(s) that must not reach git history; nothing marked."]
    if meshes:
        message += [
            f"{len(meshes)} .glb file(s), which never go into git history (no definition of done allows one):"
        ]
        message += [f"  {name}" for name in meshes]
        message += [
            "Git-ignore them (`*.glb` in the repository's .gitignore; a worktree forked before master "
            "ignored them gets it with `ixd wt sync`), or move them under tmp/, or delete them."
        ]
    if others:
        message += [f"{len(others)} video or mesh file(s) outside tmp/ the definition of done does not name:"]
        message += [f"  {name}" for name in others]
        message += [
            "Screenshots and scratch output belong under tmp/ (ignored): move or delete each one. When a file "
            "is meant to land (an asset a film part or a test fixture needs), name its path, or its folder at "
            f"least two levels deep with the trailing slash (assets/parts/<part>/), in the DoD: "
            f'generate_board.py update {ticket_id} --append-definition-of-done "Keeps <path>: <why>."'
        ]
    raise SystemExit("\n".join(message))


def require_reuse_checks(path, branch):
    """Refuse a new node id or public class the ticket's reuse-checks do not name.

    :param path: the worktree directory
    :param branch: its branch, whose upper-cased name is the ticket id
    """
    ticket = worktree.ticket_for(branch) or {}
    ticket_id = ticket.get("id", branch.upper())
    repeated = reuse.repeated_searches(ticket)
    if repeated:
        listing = "\n".join(f"  {', '.join(names)}" for names in repeated)
        raise SystemExit(
            f"reuse checks of {ticket_id} share one search text between entries; nothing marked.\n"
            f"{listing}\nEach class does its own job: grep every module's src/main/java for that job "
            f"(point in polygon, segment intersection, clipping, ...) and `nodes --like` it, then "
            f"replace the entry (--remove-reuse-check, --add-reuse-check) with that search, the "
            f"closest code it found by file, and why that code does not fit or extend."
        )
    left = reuse.unchecked(path, ticket)
    if not left:
        print("== reuse checks: every new node and public class has one, each with its own search")
        require_nodes_used(path, branch, ticket_id)
        return
    listing = "\n".join(f"  {kind} {name}" for name, kind in left)
    raise SystemExit(
        f"the diff adds {len(left)} node(s) or public class(es) that no reuse check of {ticket_id} "
        f"names; nothing marked.\n{listing}\nFor each, search for an existing one by what it does "
        f'(`uv run ixdar-cli nodes --like "<the need in a sentence>"`, `nodes --search <word>`, a '
        f"grep of src/main for the operation), then extend the closest one or fold the new code "
        f"into it. When none fits, record why:\n  generate_board.py update {ticket_id} "
        f'--add-reuse-check "<name>: searched <queries>; closest <existing>; <why none fits>"\n'
        f"The create-node skill has the method."
    )


def require_nodes_used(path, branch, ticket_id):
    """Refuse a new node that no ``.dsl`` file the change adds or edits calls.

    :param path: the worktree directory
    :param branch: its branch, which finds the ticket's worktrees in other repositories
    :param ticket_id: the ticket, named in the refusal
    """
    others = [other for other in worktree.ticket_worktrees(branch) if other != path]
    unused = reuse.unused_nodes(path, others)
    if not unused:
        print("== new nodes: each is called by a .dsl file in the change")
        return
    raise SystemExit(
        f"the diff adds {len(unused)} node(s) that no .dsl file in the change of {ticket_id} calls; "
        f"nothing marked.\n" + "\n".join(f"  node {node}" for node in unused) + "\nAdd the DSL that "
        f"uses each one, in this worktree or the ticket's worktree of another repository: the model "
        f"it was written for, a library group, or a fixture under dsl/fixtures/ that the launch "
        f"entry opens."
    )


def require_java_checks(path):
    """Require the incremental Java edit checks before marking a ticket for review."""
    reports = reuse.java_reports(path)
    if reports:
        listing = "\n".join(f"  {report}" for report in reports)
        raise SystemExit(f"Java checks found {len(reports)} issue(s). Nothing marked.\n{listing}")
    print("== Java methods, visibility, comments and duplication: passed")


def build(path):
    """Compile the worktree, preferring the project's own build command over raw maven.

    :param path: the worktree directory
    """
    command = worktree.build_command(path)
    if command is None:
        print("== build: no pom.xml here, skipped")
    else:
        worktree.run_step("build", command, path)


def require_generated_docs_current(path):
    """Refuse when the docs ``ixdar-cli gen-docs`` writes from the code differ from the build's.

    Runs after the build, which rewrites the node catalog and the routes manifest those docs are
    read from, so a node, port or grammar change without a ``gen-docs`` run is caught here.

    :param path: the worktree directory; a checkout without the generator is skipped
    """
    if not (path / GEN_DOCS_SOURCE).exists():
        print("== generated docs: no gen-docs here, skipped")
        return
    result = subprocess.run(
        ["uv", "run", "ixdar-cli", "gen-docs", "--check"],
        cwd=path,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
    )
    start = result.stdout.find("{")
    try:
        report = json.loads(result.stdout[start:]) if start >= 0 else {}
    except json.JSONDecodeError:
        report = {}
    if result.returncode == 0 and report.get("ok"):
        print("== generated docs: current")
        return
    drifted = report.get("drifted") or [(result.stdout + result.stderr).strip()[-400:]]
    raise SystemExit(
        f"generated docs are stale: {', '.join(drifted)}; nothing marked. Run "
        f"`uv run ixdar-cli gen-docs` in the worktree and keep what it writes."
    )


def require_launch_entry(path, branch):
    """The launch entry for this ticket, or a refusal naming the entries that do exist.

    :param path: the worktree directory
    :param branch: its branch, whose upper-cased name the entry is expected to carry
    :return: the launch.json entry
    """
    entry = worktree.entry_for_ticket(path, branch)
    if entry is not None:
        return entry
    names = [str(one.get("name", "?")) for one in worktree.launch_entries(path)]
    raise SystemExit(
        f"no .vscode/launch.json entry named {branch.upper()}: ...; add one "
        f"with `ixd wt launch-add {branch} --scene <id>` so the user can verify with F5 (verify-tests "
        f"never replace it; every ticket needs both).\n"
        f"entries present: {', '.join(names) or 'none'}"
    )


def require_launch_check_passed(ticket_id):
    """Refuse REVIEW while the entry the review page's "Open in Ixdar" runs has no passing launch check.

    :param ticket_id: the ticket id
    """
    found = launch_check.ticket_entry(ticket_id)
    if not found:
        return
    place, entry = found
    _, passed, state = launch_check.entry_state(place, entry, ticket_id)
    if not passed:
        raise SystemExit(
            f"the launch entry {entry.get('name')!r} in {place} that the review page opens is {state}; "
            f"the ticket is not marked. Run `ixd wt done` in {place}, with a java entry that opens the change."
        )
    print(f"== launch entry {entry.get('name')!r}: {state}")


def diff_digest(path):
    """A digest of the worktree's change as it stands, so a recorded pass goes stale with any edit.

    :param path: the worktree directory
    :return: the SHA-256 of its diff against its base, untracked files included
    """
    _, _, base = worktree.resolve_worktree(str(path))
    return hashlib.sha256(worktree.change_diff(path, base)[1].encode("utf-8")).hexdigest()


def mark_review(branch, path):
    """Record that this worktree passed, then move the ticket to REVIEW once every one of its worktrees has.

    A ticket naming several repositories has a worktree in each, and each runs its own gates; the
    pass is kept in ``tmp/<branch>-done.json`` with a digest of the diff it judged, and the ticket is
    marked only when every sibling worktree holds a pass for the diff it holds now.

    :param branch: the worktree's branch, whose upper-cased name is the ticket id
    :param path: the worktree that just passed
    """
    proposal_files.require_clean_proposal(path, branch)
    record = path / "tmp" / f"{branch}-done.json"
    record.parent.mkdir(parents=True, exist_ok=True)
    record.write_text(json.dumps({"diff": diff_digest(path), "time": time.time()}), encoding="utf-8")
    try:
        ticket_id = mark_if_ready(branch, path)
    finally:
        # Read the resulting status, including when another worktree still needs to pass.
        store_review_checks(
            branch, lambda: review_command.refresh_ticket(branch, "ixd wt done"), "page checks"
        )
    if ticket_id:
        store_review_checks(branch, lambda: review_command.refresh_list("ixd wt done"), "REVIEW list check")
        print(f"{ticket_id} is REVIEW; the user reviews the diff and runs `ixd land {branch}`")


def mark_if_ready(branch, path):
    """Return the ticket ID after all worktrees pass and the board records REVIEW."""
    pending = []
    for other in worktree.ticket_worktrees(branch):
        if other == path:
            continue
        passed = other / "tmp" / f"{branch}-done.json"
        try:
            current = json.loads(passed.read_text(encoding="utf-8")).get("diff") == diff_digest(other)
        except (OSError, ValueError):
            current = False
        if not current:
            pending.append(other)
    if pending:
        raise SystemExit(
            f"{path} passed; the ticket is not marked until every worktree of it passes for the diff it "
            f"holds now. Run `ixd wt done` in:\n" + "\n".join(f"  {other}" for other in pending)
        )
    ticket = worktree.ticket_for(branch)
    if not ticket:
        print(f"== ticket: no {branch.upper()} in {worktree.TICKET_REPO}; everything else passed")
        return
    require_launch_check_passed(ticket["id"])
    worktree.run_step(
        "mark REVIEW",
        ["uv", "run", "python", "generate_board.py", "mark", "review", ticket["id"]],
        worktree.TICKET_REPO,
    )
    return ticket["id"]


def store_review_checks(branch, write, what):
    """Run one of the review page's writers, so ``ixd review`` only reads; a failure only warns.

    The page's sections that come from a check (the diff's boundaries and clusters, the worktree
    details, the reference comparison, the REVIEW list) are computed here, when the work is
    handed back, and stored beside the page; the page marks them stale once the worktree changes.

    :param branch: the ticket's branch, for the message
    :param write: the writer to run
    :param what: what it stores, for the message
    """
    started = time.perf_counter()
    try:
        write()
    except (
        Exception,
        SystemExit,
    ) as error:  # the review page is a convenience; it must not fail a passed gate
        print(
            f"== review {what}: not stored ({type(error).__name__}: {error}); `ixd review {branch} --refresh`"
        )
        return
    print(f"== review {what}: stored for ixd review ({time.perf_counter() - started:.1f} s)")
