"""Ixdar's Maven gate shared by review and landing."""

import fnmatch
import xml.etree.ElementTree as ElementTree

from . import offload, worktree


def reports(path):
    """Fingerprint existing reports so a previous run cannot satisfy a selector."""
    return {report: report.stat().st_mtime_ns for report in path.glob("*/target/surefire-reports/TEST-*.xml")}


def run(path, selectors=(), host="local"):
    """Let the POM control discovery and heavy exclusions. Count only executed cases."""
    label = "extra tests" if selectors else "default unit suite"
    command = ["mvn", "-q", "test"]
    if selectors:
        command.append("-Dtest=" + ",".join(selectors))
    if host == "local":
        before = reports(path)
        worktree.run_step(label, command, path)
        current = [file for file, modified in reports(path).items() if before.get(file) != modified]
    else:
        current = offload.run(path, host, "test", command).reports
    cases = []
    for report in current:
        suite = ElementTree.parse(report).getroot()
        if host != "local" and int(suite.get("tests", -1)) != len(suite.findall("testcase")):
            raise SystemExit(f"Incomplete Surefire report from {host}: {report}")
        if int(suite.get("failures", 0)) or int(suite.get("errors", 0)):
            raise SystemExit(f"{label} failed: see {report}")
        for case in suite.findall("testcase"):
            if case.find("skipped") is None:
                cases.append((case.attrib["classname"], case.attrib["name"]))
    print(f"== {label}: {len(cases)} executed")
    return cases


def covered(selector, cases):
    """Check each requested method, including JUnit parameterized invocations."""
    pattern, _, methods = selector.partition("#")
    names = [
        name
        for cls, name in cases
        if fnmatch.fnmatchcase(cls if "." in pattern else cls.rsplit(".", 1)[-1], pattern)
    ]
    if not methods:
        return bool(names)
    return all(
        any(fnmatch.fnmatchcase(name.split("(")[0].split("[")[0], method) for name in names)
        for method in methods.split("+")
    )


def verify(path, branches, test_host=""):
    """Require the default suite even when no ticket asks for additional coverage."""
    # BatchUnionTest writes its results here, including in a freshly synced checkout.
    (path / "tmp").mkdir(exist_ok=True)
    host = offload.destination("test-host", test_host)
    expected = offload.fingerprint(path) if host != "local" else None
    cases = run(path, host=host)
    if not cases:
        raise SystemExit("No default unit tests ran. Check Maven's Surefire reports.")
    if not any(cls.startswith("unit.architecture.") for cls, _ in cases):
        raise SystemExit("No Ixdar architecture tests ran in the default unit suite.")
    selectors = dict.fromkeys(
        selector.strip()
        for branch in branches
        for entry in (worktree.ticket_for(branch) or {}).get("verify-tests") or []
        for selector in entry.split(",")
    )
    extras = [selector for selector in selectors if not covered(selector, cases)]
    if extras:
        extra_cases = run(path, extras, host)
        missing = [selector for selector in extras if not covered(selector, extra_cases)]
        if missing:
            raise SystemExit(
                f"No test matched {', '.join(missing)}. Fix verify-tests with generate_board.py "
                "update --remove-verify-test / --add-verify-test."
            )
    offload.unchanged(path, expected)
