"""Run the watertight and winding check over every production DSL and write the report of the faults."""

from pathlib import Path
from typing import Annotated

from ... import watertight as check
from ... import worktree
from ...registry import CliOption, cli_command


@cli_command
def watertight_sweep(
    root: Annotated[list[str], CliOption(multiple=True)] = (),
    bundled: Annotated[list[str], CliOption(multiple=True)] = (),
    report: str = "",
    checkout: str = "",
    timeout: int = check.OUTPUT_TIMEOUT_SECONDS,
) -> int:
    """Check every production DSL's outputs, and Ixdar's bundled DSLs' winding, and report each fault to ticket.

    ``wt watertight``'s check over every ``.dsl`` under ``assets/`` and ``dsl/`` of cromwell_movie
    (its main checkout unless ``--root`` names others), plus, with ``--bundled``, every DSL under an
    Ixdar checkout's ``ixdar-app/src/main/resources/dsl`` (winding only). The Markdown report, by
    default ``reports/watertight-sweep.md`` here, lists the open outputs, the exemptions, the
    failures, every output wound inward with the first node where the winding turned, and those
    nodes, one bug ticket each. The exit code is 1 when any output is refused.

    :param root: a cromwell_movie checkout or worktree to sweep (repeatable), default the main checkout
    :param bundled: an Ixdar checkout whose bundled DSLs' winding is swept too (repeatable)
    :param report: where to write the Markdown report
    :param checkout: the Ixdar checkout to run the scene in instead of the master slot
    :param timeout: seconds one output may take to build before its scene is stopped
    """
    roots = [Path(name).resolve() for name in root] or [worktree.CODE_ROOT / check.PRODUCTION_REPO]
    files = [file for one in roots for file in check.all_production_files(one)]
    extra = [file for one in bundled for file in check.all_bundled_files(Path(one).resolve())]
    print(
        f"== sweep: {len(files)} production DSL(s) under {', '.join(str(one) for one in roots)}"
        + (f", {len(extra)} bundled DSL(s)" if extra else "")
    )
    host = (Path(checkout).resolve(), False) if checkout else (check.slot_path(), True)
    findings = check.check_files(files + extra, host, unjudged=set(extra), timeout=timeout)
    text, refused = check.summary(findings)
    print(text)
    target = (
        Path(report) if report else Path(__file__).resolve().parents[3] / "reports" / "watertight-sweep.md"
    )
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(
        check.sweep_report(roots + [Path(one) for one in bundled], files + extra, findings), encoding="utf-8"
    )
    print(f"== sweep report: {target}")
    return 1 if refused else 0
