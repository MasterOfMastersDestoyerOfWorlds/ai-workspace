"""The acceptance sheet: what the user would reject, written as a line and checked on the built mesh.

A film ticket's definition of done (or ``dsl/plans/<object>.md``, which PARTS.md already requires
before modelling) carries one or more machine-readable lines the coordinator writes from the user's
own rules::

    expect: {components: 1, outward_normals: true, aspect: "height>width", labels: [trunk, roots],
             min_label_share: {roots: 0.02}}
    expect[out_glass]: {components: 3, max_stray: 2}

(one line each; a ``[node]`` makes the line apply to that output only). ``wt done`` has already built
each output headless for the watertight check and kept ``mesh-topology``'s answer; the sheet is read
against it, so nothing is built twice. Keys:

* ``components``: the exact number of edge-connected shells (a floating pearl or a detached strap
  makes it larger than expected);
* ``outward_normals``: every shell has positive signed volume (a flipped or inward shell is
  negative), applied only to an output with no boundary and no non-manifold edge, where the volume
  is exact;
* ``max_stray``: the most shells allowed whose bounding-box diagonal is under 0.8 percent of the
  largest shell's (0.5 percent of its bounding volume), default 0, so "random dots" fail;
* ``aspect``: ``<axis> <op> <factor>*<axis>`` over ``width`` (x), ``height`` (y) and ``depth`` (z) of
  the whole output, such as ``"height>width"`` or ``"height>1.5*width"``;
* ``labels`` and ``min_label_share``: labels the part's ``labels.json`` must carry, and the least
  share of the vertices each must tag (the file of the part folder, anywhere under ``assets/``,
  whose ``part.json`` names this DSL).

An ``assets/`` DSL with no sheet at all is refused with "write what the user would reject".
"""

import json
import operator
import re
from pathlib import Path

from . import asset_paths, watertight, worktree

FLOW_LINE = re.compile(r"^[\s>*+-]*`?expect(?:\[([\w.]+)\])?`?\s*:\s*(\{.*\})\s*$", re.MULTILINE)
BAREWORD = re.compile(r'"(?:\\.|[^"\\])*"|([A-Za-z_][\w.]*)')
LITERALS = ("true", "false", "null")
ASPECT = re.compile(r"^\s*(width|height|depth)\s*(>=|<=|>|<)\s*(?:([\d.]+)\s*\*\s*)?(width|height|depth)\s*$")
OPERATORS = {">": operator.gt, "<": operator.lt, ">=": operator.ge, "<=": operator.le}
AXES = {"width": "x", "height": "y", "depth": "z"}
STRAY_DIAGONAL_RATIO = 0.005 ** (1 / 3)
PLANS = Path("dsl") / "plans"
KNOWN_KEYS = ("node", "components", "outward_normals", "max_stray", "aspect", "labels", "min_label_share")
SHEET_ADVICE = (
    "write what the user would reject as a line of the definition of done "
    "(generate_board.py update <ID> --append-definition-of-done 'expect: {components: 1, outward_normals: true, "
    'aspect: "height>width", labels: [<names>], min_label_share: {<name>: 0.02}}\') or in dsl/plans/<object>.md'
)


def flow_value(text):
    """Parse the flow mapping of an expect line, barewords as strings.

    :param text: ``{components: 1, labels: [trunk]}`` style text
    :return: the dict, or raise ValueError
    """
    quoted = BAREWORD.sub(
        lambda found: (
            found.group(0) if found.group(1) is None or found.group(1) in LITERALS else f'"{found.group(1)}"'
        ),
        text,
    )
    quoted = re.sub(r'(?<=[{,])\s*"?([A-Za-z_]\w*)"?\s*:', r' "\1":', quoted)
    return json.loads(quoted)


def sheets_in(text):
    """The expect lines of a text as (node or None, sheet dict) pairs.

    :param text: a definition of done or a plan
    :return: the pairs in order; a line that does not parse raises ValueError naming it
    """
    found = []
    for line in FLOW_LINE.finditer(text):
        try:
            sheet = flow_value(line.group(2))
        except ValueError as error:
            raise ValueError(f"cannot read `{line.group(0).strip()}`: {error}")
        unknown = [key for key in sheet if key not in KNOWN_KEYS]
        if unknown:
            raise ValueError(f"unknown expect key(s) {', '.join(unknown)} (known: {', '.join(KNOWN_KEYS)})")
        found.append((line.group(1), sheet))
    return found


def sheet_for(node, sheets):
    """The sheet that applies to an output: its own ``[node]`` line, else the general one.

    :param node: the output's node id
    :param sheets: the (node or None, sheet) pairs
    :return: the sheet dict or None
    """
    own = [sheet for named, sheet in sheets if named == node]
    general = [sheet for named, sheet in sheets if named is None]
    return (own or general or [None])[0]


def gather_sheets(path, branch, stem):
    """Every expect line for a DSL: the ticket's definition of done and its plan file.

    :param path: the worktree ``wt done`` runs in
    :param branch: its branch
    :param stem: the DSL's file stem, naming ``dsl/plans/<stem>.md``
    :return: the (node or None, sheet) pairs
    """
    texts = [(worktree.ticket_for(branch) or {}).get("definition-of-done", "")]
    for root in [path, *worktree.ticket_worktrees(branch), *film_roots(branch)]:
        plan = root / PLANS / f"{stem}.md"
        if plan.is_file():
            texts.append(plan.read_text(encoding="utf-8", errors="replace"))
    return [pair for text in texts for pair in sheets_in(text)]


def film_roots(branch):
    """The ticket's cromwell_movie worktrees."""
    candidate = worktree.CODE_ROOT / watertight.PRODUCTION_REPO / ".claude" / "worktrees" / branch
    return [candidate] if (candidate / ".git").exists() else []


def whole_extent(shells):
    """The width, height and depth of the box around every shell.

    :param shells: the ``shells`` entries of a ``mesh-topology`` report
    :return: {"width", "height", "depth"}
    """
    result = {}
    for name, axis in AXES.items():
        low = min(float(shell.get(f"min_{axis}", 0)) for shell in shells)
        high = max(
            float(shell.get(f"min_{axis}", 0)) + float(shell.get(f"extent_{axis}", 0)) for shell in shells
        )
        result[name] = high - low
    return result


def diagonal(shell):
    """The length of a shell's bounding-box diagonal."""
    return sum(float(shell.get(f"extent_{axis}", 0)) ** 2 for axis in AXES.values()) ** 0.5


def labels_of(finding):
    """The (tags, vertex count) of the part ``labels.json`` that belongs to a DSL, or None.

    :param finding: a watertight Finding
    :return: ``({label: [vertex ids]}, vertex_count)`` from the part folder whose ``part.json`` names this DSL
    """
    stem = finding.file.name.split(".")[0]
    for root in finding.file.parents:
        if not (root / "assets").is_dir():
            continue
        for folder in asset_paths.part_folders(root).values():
            info = folder / "part.json"
            if not info.is_file():
                continue
            try:
                named = json.loads(info.read_text(encoding="utf-8")).get("dsl", "")
            except ValueError:
                continue
            if Path(named).stem == stem and (info.parent / "labels.json").is_file():
                data = json.loads((info.parent / "labels.json").read_text(encoding="utf-8"))
                return data.get("tags", {}), int(data.get("vertex_count") or finding.vertices or 1)
        return None
    return None


def judge_sheet(finding, sheet):
    """What one sheet says about one built output.

    :param finding: a watertight Finding with its ``mesh-topology`` report
    :param sheet: the expect dict
    :return: (passes, failures) as lists of sentences
    """
    shells = finding.report.get("shells") or []
    passes, failures = [], []

    def record(ok, good, bad):
        (passes if ok else failures).append(good if ok else bad)

    if shells and "signed_volume" not in shells[0]:
        return passes, [
            "the Ixdar build that counted this output has a mesh-topology without per-shell signed_volume and "
            "extents (TOOL-81's Ixdar change is not in it yet); run `wt done` where the ticket's Ixdar worktree "
            "of that name exists, or after it has landed"
        ]

    if "components" in sheet:
        record(
            len(shells) == sheet["components"],
            f"components {len(shells)}",
            f"{len(shells)} component(s), the sheet expects {sheet['components']}: sizes by faces "
            f"{[shell['faces'] for shell in shells[:8]]}{' ...' if len(shells) > 8 else ''}",
        )
    if sheet.get("outward_normals"):
        closed = finding.boundary_edges == 0 and finding.non_manifold_edges == 0
        negative = [index for index, shell in enumerate(shells) if float(shell.get("signed_volume", 0)) <= 0]
        if not closed:
            passes.append("outward_normals not applicable: the output is open by design")
        else:
            record(
                not negative,
                "outward normals (every shell has positive volume)",
                f"shell(s) {negative[:8]} have zero or negative signed volume: the faces wind inward",
            )
    allowed = int(sheet.get("max_stray", 0))
    if shells:
        biggest = max(diagonal(shell) for shell in shells)
        stray = [
            index
            for index, shell in enumerate(shells)
            if 0 < diagonal(shell) < STRAY_DIAGONAL_RATIO * biggest
        ]
        record(
            len(stray) <= allowed,
            f"stray tiny components {len(stray)} (allowed {allowed})",
            f"{len(stray)} stray tiny component(s) (under 0.5% of the largest by bounding volume; allowed "
            f"{allowed}): shells {stray[:8]} with faces {[shells[i]['faces'] for i in stray[:8]]}",
        )
    if "aspect" in sheet:
        found = ASPECT.match(str(sheet["aspect"]))
        if not found or not shells:
            failures.append(
                f"aspect `{sheet['aspect']}` is not `<axis><op>[k*]<axis>` over width, height, depth"
            )
        else:
            extent = whole_extent(shells)
            left, op, factor, right = found.groups()
            record(
                OPERATORS[op](extent[left], float(factor or 1) * extent[right]),
                f"aspect {sheet['aspect']} (width {extent['width']:.3f}, height {extent['height']:.3f}, depth {extent['depth']:.3f})",
                f"aspect {sheet['aspect']} fails: width {extent['width']:.3f}, height {extent['height']:.3f}, depth {extent['depth']:.3f}",
            )
    wanted = list(sheet.get("labels") or []) + [name for name in (sheet.get("min_label_share") or {})]
    if wanted:
        known = labels_of(finding)
        if known is None:
            failures.append(
                f"labels {sorted(set(wanted))} are expected but no part folder's part.json under assets/ names "
                f"{finding.file.name} with a labels.json"
            )
        else:
            tags, total = known
            for name in dict.fromkeys(wanted):
                share = len(tags.get(name, [])) / total
                minimum = float((sheet.get("min_label_share") or {}).get(name, 0))
                record(
                    name in tags and share > 0 and share >= minimum,
                    f"label {name} tags {share:.1%} of the vertices",
                    f"label {name} is "
                    + (
                        f"absent from labels.json (has {sorted(tags)[:10]})"
                        if name not in tags
                        else f"{share:.2%} of the vertices, the sheet needs {minimum:.2%}"
                    ),
                )
    return passes, failures


def require_acceptance(path, branch, findings):
    """The ``wt done`` gate: each production output meets the ticket's acceptance sheet.

    :param path: the worktree directory
    :param branch: its branch
    :param findings: the Findings ``watertight.require_watertight`` returned
    """
    files = watertight.changed_production_files(path, branch)
    ticket_id = (worktree.ticket_for(branch) or {}).get("id", branch.upper())
    refused = []
    for file in files:
        parts = file.parts
        in_assets = "assets" in parts and parts.index("assets") < len(parts) - 1
        stem = file.name.split(".")[0]
        try:
            sheets = gather_sheets(path, branch, stem)
        except ValueError as error:
            refused.append(f"{file}: {error}")
            continue
        if in_assets and not sheets:
            refused.append(
                f"{file}: no `expect:` sheet in the definition of done of {ticket_id} or dsl/plans/{stem}.md; {SHEET_ADVICE}"
            )
            continue
        for finding in [one for one in findings if one.file.name.split(".")[0] == stem]:
            sheet = sheet_for(finding.output.node, sheets)
            where = f"{finding.file}:{finding.output.line} node {finding.output.node}"
            if sheet is not None and not finding.report and finding.status == "exempt":
                print(f"== acceptance: {where}: not counted (marked open), its sheet is not checked")
            if sheet is None or not finding.report:
                continue
            passes, failures = judge_sheet(finding, sheet)
            print(f"== acceptance: {where}: {'; '.join(passes) or 'nothing checked'}")
            refused += [f"{where}: {failure}" for failure in failures]
    if not files:
        print("== acceptance: no production DSL in the change, no sheet to read")
    if refused:
        raise SystemExit(
            f"{len(refused)} acceptance sheet break(s); nothing marked.\n"
            + "\n".join(f"  {line}" for line in refused)
            + "\nThe sheet is the user's own rules for this part: fix the mesh, or, when the user has "
            "changed the rule, change the `expect:` line."
        )
    if files:
        print(f"== acceptance: {len(files)} production DSL(s) read against their sheets")
