"""Run the watertight check over every production DSL and write the report of the open ones."""

from pathlib import Path
from typing import Annotated

from ... import watertight as check
from ... import worktree
from ...registry import CliOption, cli_command


@cli_command
def watertight_sweep(
    root: Annotated[list[str], CliOption(multiple=True)] = (),
    report: str = "",
    checkout: str = "",
) -> int:
    """Count every production DSL's outputs and write a report listing each open one, so the existing assets can be ticketed.

    The check ``wt done`` runs on a ticket's changed DSLs, run over all of them: every ``.dsl``
    under ``assets/`` and ``dsl/`` of the cromwell_movie repository (its main checkout unless
    ``--root`` names others, such as a ticket's worktree). Outputs, markers and counting are
    ``wt watertight``'s. The report is Markdown, written to ``reports/watertight-sweep.md`` here
    unless ``--report`` says otherwise: the totals, a table of every open output (file, line, node,
    boundary and non-manifold edges), every output marked open with its reason, every refused
    marker without a reason, and every output that could not be built. The exit code is 1 when any
    output is open without a marker.

    :param root: a cromwell_movie checkout or worktree to sweep (repeatable), default the main checkout
    :param report: where to write the Markdown report
    :param checkout: the Ixdar checkout to run the scene in instead of the master slot
    """
    roots = [Path(name).resolve() for name in root] or [worktree.CODE_ROOT / check.PRODUCTION_REPO]
    files = [file for one in roots for file in check.all_production_files(one)]
    print(f"== sweep: {len(files)} production DSL(s) under {', '.join(str(one) for one in roots)}")
    host = (Path(checkout).resolve(), False) if checkout else (check.slot_path(), True)
    findings = check.check_files(files, host)
    text, refused = check.summary(findings)
    print(text)
    target = (
        Path(report) if report else Path(__file__).resolve().parents[3] / "reports" / "watertight-sweep.md"
    )
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(check.sweep_report(roots, files, findings), encoding="utf-8")
    print(f"== sweep report: {target}")
    return 1 if refused else 0
