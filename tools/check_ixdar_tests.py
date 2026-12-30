"""Run with uv run python -m tools.check_ixdar_tests. All Git and Maven effects are simulated."""

import os
from contextlib import ExitStack
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from ixd import ixdar_tests, perf, worktree
from ixd.commands.land import land
from ixd.commands.wt import done


def refuses(action, reason):
    try:
        action()
    except SystemExit as error:
        assert reason in str(error), error
    else:
        raise AssertionError(f"Expected refusal: {reason}")


def check(path):
    reports = path / "ixdar-app/target/surefire-reports"
    reports.mkdir(parents=True)
    commands = []
    ticket = {"perf-benchmarks": ["RelevantBenchmark"]}
    default = ["unit.architecture.LayerRulesTest", "unit.RegularTest"]

    def report(cls):
        output = reports / f"TEST-{cls}.xml"
        stamp = output.stat().st_mtime + 2 if output.exists() else 1000000000
        output.write_text(
            f'<testsuite><testcase classname="{cls}" name="works(int)[1]"/>'
            f'<testcase classname="{cls}" name="disabled"><skipped/></testcase></testsuite>'
        )
        os.utime(output, (stamp, stamp))

    def maven(label, command, cwd):
        assert cwd == path
        commands.append(command)
        if command == ["mvn", "-q", "test"]:
            for cls in default:
                report(cls)
        elif "Extra" in command[-1]:
            report("unit.Extra")

    def verify(*tests):
        commands.clear()
        ticket["verify-tests"] = tests
        ixdar_tests.verify(path, ["topic"])

    with (
        patch.object(worktree, "ticket_for", return_value=ticket),
        patch.object(worktree, "run_step", side_effect=maven),
    ):
        verify()
        assert commands == [["mvn", "-q", "test"]]
        verify("RegularTest#works,LayerRulesTest", "unit.Reg*Test")
        assert len(commands) == 1
        verify("RegularTest", "Extra", "Extra")
        assert commands[1:] == [["mvn", "-q", "test", "-Dtest=Extra"]]
        assert perf.selectors_of(ticket) == ["RelevantBenchmark"]
        refuses(lambda: verify("Extra", "Missing"), "Missing")
        refuses(lambda: verify("RegularTest#disabled"), "RegularTest#disabled")
        refuses(lambda: verify("RegularTest#works+absent"), "absent")
        report("unit.StaleTest")
        refuses(lambda: verify("StaleTest"), "StaleTest")
        default.pop(0)
        refuses(verify, "architecture")
        default.clear()
        refuses(verify, "No default unit tests")


def check_review(path):
    (path / "pom.xml").touch()
    with ExitStack() as stack:
        for name in (
            "proposal_files",
            "require_ticket_record",
            "require_no_leftover_diagnostics",
            "require_no_stray_media",
            "require_reuse_checks",
            "require_java_checks",
            "review_gates",
            "watertight",
            "build",
            "require_generated_docs_current",
            "webbuild",
        ):
            stack.enter_context(patch.object(done, name))
        git = stack.enter_context(patch.object(done, "worktree"))
        git.resolve_worktree.return_value = path, "topic", "master"
        git.refresh_ide_classes.return_value = []
        git.ticket_for.return_value = {}
        suite = stack.enter_context(
            patch.object(ixdar_tests, "verify", side_effect=SystemExit("failed suite"))
        )
        timing = stack.enter_context(patch.object(perf, "check"))
        refuses(lambda: done.done("topic"), "failed suite")
        suite.assert_called_once_with(path, ["topic"])
        timing.assert_not_called()


def check_preparation(path, retry):
    item = land.Landing(path, "topic", "master", path / "Ixdar", "subject", ["base"])
    events = []

    def fail(label, command, cwd):
        events.append("test")
        raise SystemExit("unrelated architecture failure")

    with (
        patch.object(land, "finish_interrupted_sync"),
        patch.object(land, "require_clean_main_files"),
        patch.object(land, "worktree") as git,
        patch.object(worktree, "run_step", side_effect=fail),
    ):
        git.changed_files.return_value = [] if retry else ["edit"]
        git.ahead_behind.return_value = (1, 0)
        git.sync.side_effect = lambda *args: events.append("sync")
        git.commit.side_effect = lambda *args: events.append("squash")
        refuses(lambda: land.prepare_landing(item, True), "unrelated architecture failure")
        assert events == (["test"] if retry else ["sync", "squash", "test"])
        with patch.object(ixdar_tests, "verify") as suite:
            land.prepare_landing(item, True)
            suite.assert_called_once_with(path, ["topic", "base"])
            item.main_checkout = path / "autofix"
            land.prepare_landing(item, True)
            assert suite.call_count == 1


if __name__ == "__main__":
    with TemporaryDirectory() as directory:
        root = Path(directory)
        check(root)
        check_review(root)
        check_preparation(root, retry=False)
        check_preparation(root, retry=True)
    print("Ixdar review and landing checks passed")
