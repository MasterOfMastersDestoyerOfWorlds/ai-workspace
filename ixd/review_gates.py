"""The deterministic review gates ``wt done`` runs for a film ticket, behind one call.

Each gate lives in its own module and refuses by raising ``SystemExit`` with the file and the rule;
this runs them all, so one ``wt done`` names every break instead of one per run, and raises once.

1. ``acceptance``: the ``expect:`` sheet read against each built output's ``mesh-topology``;
2. ``film_contract``: the part folder, ``part.json``, preview, refs and the launch entry;
3. ``compare``: a reference beside the render, newer than ``source.glb``;
4. ``checkout_guard``: nothing from an agent run in a main Ixdar or cromwell_movie checkout;
5. ``review_integrity``: the ticket has its row on the film site's models page.
"""

from . import acceptance, checkout_guard, compare, film_contract, review_integrity, watertight


def require_review_gates(path, branch, findings=None):
    """Run every review gate and refuse with all their refusals together.

    :param path: the worktree directory
    :param branch: its branch
    :param findings: the Findings ``watertight.require_watertight`` returned, or None to build them now
    """
    if findings is None:
        findings = watertight.require_watertight(path, branch)
    gates = (
        lambda: acceptance.require_acceptance(path, branch, findings),
        lambda: film_contract.require_film_contract(path, branch),
        lambda: compare.require_compare(path, branch),
        lambda: checkout_guard.require_clean_checkouts(branch),
        lambda: review_integrity.require_models_row(branch),
    )
    refusals = []
    for gate in gates:
        try:
            gate()
        except SystemExit as refusal:
            refusals.append(str(refusal))
    if refusals:
        raise SystemExit(
            f"{len(refusals)} review gate(s) refused; nothing marked.\n\n" + "\n\n".join(refusals)
        )
