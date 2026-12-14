"""Verify a worktree's work and hand it to the user."""

import fnmatch
import hashlib
import json
import re
import subprocess
import time
import xml.etree.ElementTree as ElementTree
from typing import Annotated

from ... import diagnostics, launch_check, perf, review_gates, reuse, watertight, webbuild, worktree
from ...registry import CliOption, cli_command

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
    """Sync, refuse a missing summary or unfixed incident, leftover diagnostics, unchecked new nodes and duplicate blocks, a production mesh that is not watertight, build, check generated docs, run the named tests, time the benchmarks, run the launch entry and refuse one that never runs the change, mark REVIEW once every worktree of the ticket passed.

    First the ticket's record: every ticket needs a ``review-summary``; a ticket of kind ``bug``
    needs its ``incident`` (what went wrong and where) and an ``incident-check`` that re-runs the
    incident's own case with the fix and names an existing capture under ``tmp/``
    (``generate_board.py update ID --incident-check``), so a bug is never closed without showing
    that the thing which incited it now works.

    Before the build, every node id and public class the diff adds under ``src/main`` must be
    named by one of the ticket's ``reuse-checks`` (``generate_board.py update ID --add-reuse-check
    "<name>: searched <queries>; closest <existing>; <why none fits>"``), the record that an
    existing node or class was looked for and does not fit, each entry with a search of its own
    (two entries sharing one search text refuse); every node id the diff adds must be called by a
    ``.dsl`` file the change adds or edits, here or in the ticket's worktree of another
    repository (the model it was written for, a library group, or a fixture), so no node lands
    unused; and no block the diff adds, main or
    test source, may repeat code the module or the change already has (the edit hook's
    DuplicateBlock report, with no opt-out).

    Production meshes must be watertight. A ``.dsl`` the change adds or edits under ``assets/`` or
    ``dsl/`` of the cromwell_movie repository (its worktree, or the ticket's cromwell_movie
    worktree when ``done`` runs in the Ixdar one, and the other way round; Ixdar's own DSLs,
    fixtures and demos are not production and are not checked) is built headless, each output
    (the ``final`` node of a built file, else each ``out_<material>``, plus the geometry any
    ``export_mesh`` writes) counted by ``ixdar-cli mesh-topology``, and an output with a boundary
    edge or a non-manifold edge is refused, naming the file, the line, the node and the counts.
    An output is exempt only when its DSL marks it open and says why, as a comment on the
    output's line or the comment line directly above it: ``out_flag = transform_geometry(...)  #
    open: a flag is one sheet by design``. A marker with no reason (``# open``), or one word, is
    refused, and every exemption is printed with its reason. It runs in the ticket's Ixdar
    worktree when it has one, else in ``Ixdar/.claude/worktrees/.watertight``, a detached
    checkout of master ixd keeps. ``ixd wt watertight`` runs this check alone, on the changed
    DSLs or on ``--file`` paths, and ``ixd wt watertight-sweep`` runs it over every production
    DSL and writes the report of the open ones.

    After the build, ``ixdar-cli gen-docs --check`` must pass: the CLAUDE.md command list, the
    CLI README and the dsl-modelling skill are generated from the code, and a change that leaves
    them stale is refused with the files named.

    Then, when the diff touches ``ixdar-app/src/main``, ``ixdar-cli teavm-build`` packages the web
    bundle and the gate refuses the TeaVM ``[ERROR]`` entries the diff adds over master's (a
    method the web build cannot compile, with our first frame in its call path); master's set is
    built once per master commit and cached, and the time the gate adds is printed.

    Log lines, public counters, describe/dump helpers, sample limits and ``*Probe.java`` files
    the diff adds are refused unless the ticket's definition of done names them: strip them, or
    name them there when they are meant to land. A ``.glb`` the diff adds or edits outside ``tmp/``
    is refused in every repository with no definition-of-done allowance: GLBs stay out of git
    history and are git-ignored instead (an ignored file never reaches the diff). Likewise an
    image, video or other mesh file (png, jpg, obj, blend, mp4) the diff adds outside any ``tmp/``
    directory is refused, each one listed, unless the definition of done names its path, or its
    folder two or more levels deep with the trailing slash (an asset a film part or a test fixture
    needs): screenshots and scratch output belong under ``tmp/``. Every step must pass. A failure stops with the reason and nothing is marked, because a ticket in
    REVIEW is a claim that the user can verify the work.

    A ticket's ``verify-tests`` (Maven ``-Dtest`` selectors, set with ``generate_board.py update ID
    --add-verify-test GoldenFingerprintTest``) are run after the build and must pass with at least
    one test run, so a misspelt selector refuses instead of passing with "Tests run: 0". Tests
    never stand in for the launch entry: every ticket needs one (``<ID>: ...``, the entry the
    review page's button opens), so the user can see the work with F5, and it is run exactly as
    F5 runs it, only headless, so a crash on that path is caught here and never at the user's
    keyboard. The run must show the change (``ixd wt launch-check`` runs this step alone): every
    method the diff edits under ``src/main/java`` is probed and must be entered by the run, or be
    excused by a definition-of-done line ``Launch does not run <Class.method>: <reason>``
    (automation routes are excused by themselves); a diff with no changed method must open a
    ``.dsl`` the change edits, or one importing it; an entry's ``-Dixdar.model`` must be the model
    the scene loaded; and the screenshot is the run's own ``tmp/<branch>-launch.png``. The verdict
    goes to ``tmp/<branch>-launch-check.txt``, which the review page shows beside that capture.

    The ticket's ``perf-benchmarks`` (``generate_board.py update ID --add-perf-benchmark
    <Selector>``) are then timed against master exactly as ``ixd wt perf`` does: a diff touching
    any module's ``src/main`` with none named refuses (unless every such file is automation code
    under ``ixdar/automation/``, which no benchmark runs), and so does a failing benchmark or a
    regression the definition of done does not accept with ``Accepts perf regression <Selector>:
    <reason>``. Master's side comes from the newest recorded baseline that still holds (a landed
    ticket's times, or an earlier fresh run, on this machine, with nothing the benchmark reaches
    changed since), and runs fresh only when none does.

    Right after the watertight count come the review gates for a film ticket (``ixd wt gates`` runs
    them alone): the ``expect:`` acceptance sheet read against each built output's ``mesh-topology``
    (components, outward normals by signed volume, stray tiny components, aspect, label presence
    and share; an ``assets/`` DSL with no sheet is refused), the film part contract (PARTS.md's
    files, ``part.json``, a three-view ``preview.png`` newer than ``source.glb``, Trellis concept and
    prompt, ``SOURCES.md`` rows, a launch entry ``<ID>: ...`` opening an existing ``.dsl``), a
    reference beside the render (``ixd compare``), no render that appeared in a main Ixdar or
    cromwell_movie checkout since the oldest open worktree began, and the ticket's row on the film
    site's models page. Their refusals are listed together.

    In a repository with no root ``pom.xml`` (cromwell_movie, ai-workspace) the Maven steps do not
    apply: the gate is the sync, the diagnostics check (which reads only ``.java`` lines, so it
    passes there) and a tmp/ that holds at least one file, the evidence the change works (a
    rendered screenshot, or the output of the command run). There is no build, no named tests, no
    benchmark and no launch entry there.

    In autofix (the checkstyle checks and OpenRewrite recipes) the gate is its own: Ixdar's named
    tests, benchmarks and launch entry do not apply. Every check or recipe the change adds or edits
    needs a fixture pair under ``src/test/resources/fixtures/<Rule>/``: ``Before.java``, the error
    the rule catches or fixes (a check marks each line it must report with ``// violation``), and
    ``After.java``, the fixed file it expects, read by a ``<Rule>Test``. Then ``mvn test`` runs the
    whole suite, which must pass with that test among those run.

    A ticket naming several repositories is checked in each: every worktree's pass is recorded in
    its ``tmp/<branch>-done.json`` with a digest of the diff it judged, and the ticket is marked
    REVIEW only by the run that finds every one of its worktrees passed for the diff it holds now;
    until then ``done`` names the worktrees still to run.

    After the build, each module's Maven classes are copied over the IDE's ``target-ide/``
    output, which is what F5 actually runs: VS Code's Java extension may not have rebuilt after
    the agent's edits, and would otherwise launch stale classes without a word.

    :param worktree_name: worktree path or bare name, defaulting to the one holding the current directory
    :param fresh_baseline: run master's side of the benchmarks again, ignoring the recorded baselines
    """
    path, branch, main_branch = worktree.resolve_worktree(worktree_name)
    tests = (worktree.ticket_for(branch) or {}).get(VERIFY_TESTS) or []
    print(
        f"== done {branch}: sync, check reuse and duplicate blocks, count production meshes watertight, build, check generated docs, run the named tests, time the benchmarks, run the launch entry "
        f"and check it runs the change, mark REVIEW once every worktree of the ticket passed"
    )
    worktree.sync(path, branch, main_branch)
    require_ticket_record(path, branch)
    require_no_leftover_diagnostics(path, branch)
    require_no_stray_media(path, branch)
    require_reuse_checks(path, branch)
    require_no_duplicate_blocks(path)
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
    logs = [log for log in (path / "tmp" / "logs").glob("*.log") if log.stat().st_mtime >= since]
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
    """Refuse a ``.glb`` in the diff outright, and an image, video or mesh file outside ``tmp/`` the definition of done does not name.

    :param path: the worktree directory
    :param branch: its branch, whose upper-cased name is the ticket id
    """
    ticket = worktree.ticket_for(branch) or {}
    findings = diagnostics.added_media(path)
    left = diagnostics.unaccounted(findings, ticket.get("definition-of-done", ""))
    if not left:
        print(
            f"== media: {len(findings)} image or mesh file(s) added outside tmp/, all named in the definition of done"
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
        message += [
            f"{len(others)} image, video or mesh file(s) outside tmp/ the definition of done does not name:"
        ]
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


def require_no_duplicate_blocks(path):
    """Refuse when a block the diff adds repeats code the module or the change already has.

    The same DuplicateBlock check the checkstyle edit hook reports after each edit, run over the
    whole diff, main and test sources. There is no opt-out: call the existing code, or extract
    one helper both places use.

    :param path: the worktree directory
    """
    reports = reuse.duplicate_blocks(path)
    if not reports:
        print("== duplicate blocks: none added")
        return
    listing = "\n".join(f"  {report}" for report in reports)
    raise SystemExit(
        f"the diff adds {len(reports)} block(s) that repeat existing code; nothing marked.\n{listing}\n"
        f"Call the code it repeats, or extract one helper both places use. A report that is wrong "
        f"(two blocks that only look alike) is a bug in hooks/method_index.py: say so in the report "
        f"and file a ticket instead of rewording the code to dodge it."
    )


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
        f"with `ixd wt launch-add {branch} --scene <id>` so the user can verify with F5.\n"
        f"entries present: {', '.join(names) or 'none'}"
    )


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
    record = path / "tmp" / f"{branch}-done.json"
    record.parent.mkdir(parents=True, exist_ok=True)
    record.write_text(json.dumps({"diff": diff_digest(path), "time": time.time()}), encoding="utf-8")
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
    worktree.run_step(
        "mark REVIEW",
        ["uv", "run", "python", "generate_board.py", "mark", "review", ticket["id"]],
        worktree.TICKET_REPO,
    )
    print(f"{ticket['id']} is REVIEW; the user reviews the diff and runs `ixd land {branch}`")
