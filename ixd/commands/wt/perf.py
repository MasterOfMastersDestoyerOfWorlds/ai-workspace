"""Time a worktree's benchmarks against master."""

from typing import Annotated

from ... import perf as perf_check
from ... import worktree
from ...registry import CliOption, cli_command


@cli_command
def perf(
    worktree_name: Annotated[str, CliOption(positional=True)] = "",
    fresh_baseline: bool = False,
    benchmark: Annotated[list[str], CliOption(multiple=True)] = (),
    ignore_acceptance: bool = False,
) -> int:
    """Run the ticket's perf-benchmarks in the worktree, compare with master's baseline, refuse a regression.

    The same check ``wt done`` runs; this never marks or changes the ticket. Each selector runs once
    in the worktree against master's newest recorded baseline that still holds, or against two
    fresh master runs in ``.claude/worktrees/.perf-baseline`` when none does. A reading slower than
    the baseline by more than its noise is re-measured in pairs with master, which alone decide.
    The table goes to ``tmp/<ticket>-perf.txt`` and ``.json``; a failure, or a regression the user
    did not accept in the definition of done, refuses. The rules are in ``ixd/perf.py``.

    :param worktree_name: worktree path or bare name, defaulting to the one holding the current directory
    :param fresh_baseline: run master twice again, ignoring the records and the cache, and record that run
    :param benchmark: a selector to time instead of the ticket's perf-benchmarks (repeatable)
    :param ignore_acceptance: judge as if the definition of done accepted nothing
    """
    path, branch, _ = worktree.resolve_worktree(worktree_name)
    perf_check.check(
        path,
        branch,
        fresh_baseline=fresh_baseline,
        benchmarks=benchmark,
        ignore_acceptance=ignore_acceptance,
    )
    return 0
