"""Refuse a production mesh that is not watertight, unless its DSL marks the output open with a reason.

The production meshes are the film's assets: the ``.dsl`` files under the ``assets/`` and ``dsl/``
folders of the cromwell_movie repository (``dsl/`` is where its sources sit today, ``assets/`` where
they are moving). Ixdar's own DSLs, fixtures and demos are not production and are never checked.
Every output of such a file must be a closed solid: no boundary edge and no non-manifold edge.

Outputs. A DSL has no output statement, so the check reads the conventions the film's DSLs use,
each output named by its node id:

* a statement named ``final``: a built file (a body plus its library, ending
  ``final = transform_geometry(geometry=out_stone.geometry)``) has that one output, and the body's
  other ``out_`` nodes belong to the sibling files built for them;
* otherwise every top-level statement named ``out_<material>`` (``out_stone``, ``out_glass``);
* in either case the geometry an ``export_mesh`` statement writes (the node ``geometry=`` names,
  never the export itself, so the check writes no file).

A file with none of them has one output, its last statement, which is what the viewer shows. A file
of ``def`` groups alone has no output and is passed.

Counting. Nothing here counts edges. The scene is Ixdar's ``mesh-viewer``, driven by
``ixdar-cli mesh-dsl --name <file> --node <id>``, and the answer is ``ixdar-cli mesh-topology``'s:
its boundary loops and non-manifold edges. The scene runs in ``<Ixdar>/.claude/worktrees/.watertight``,
a detached checkout of Ixdar's master that ixd keeps and builds (the user's main checkout and the
IDE's output stay alone), or in the ticket's own Ixdar worktree when it has one, so a node the
ticket adds is there.

The marker. An output is open on purpose when its DSL says so, with the reason, in a comment::

    out_cloth = solidify_mesh(geometry=sheet.geometry, thickness=0.0)  # open: a cloth sheet, one face thick by design
    # open: the flag is a single sheet
    out_flag = transform_geometry(geometry=flag.geometry)

on the output's own line (after the statement) or on a comment line directly above it. For an
``export_mesh`` the marker may sit on the export line or on the exported node's. ``# open`` and
``# open:`` with no reason, or with one word, are refused. Every exemption is printed with its
reason, and the sweep lists them all.
"""

import json
import re
import subprocess
import time
from dataclasses import dataclass, field
from pathlib import Path

from . import perf, worktree

PRODUCTION_REPO = "cromwell_movie"
PRODUCTION_ROOTS = ("assets", "dsl")
EXCLUDED_PARTS = ("tmp", ".claude", "plans")
SLOT = ".watertight"
SCENE = "mesh-viewer"
OUTPUT_PREFIX = "out_"
FINAL = "final"
MARKER = re.compile(r"^#\s*open(?:\s*:\s*(.*?))?\s*$", re.IGNORECASE)
STATEMENT = re.compile(r"^([A-Za-z_]\w*)\s*=\s*([A-Za-z_][\w.]*)\s*\(")
GEOMETRY_ARGUMENT = re.compile(r"\bgeometry\s*=\s*([A-Za-z_]\w*)\b")
DEF_START = re.compile(r"^\s*def\s")
DEF_END = re.compile(r"^\s*end\s*$")
MIN_REASON_WORDS = 2
SCENE_START_SECONDS = 1200
OUTPUT_TIMEOUT_SECONDS = 600
EXPORT_FUNCTION = "export_mesh"


@dataclass
class Output:
    """One output of a DSL file, with its marker.

    :param node: the statement id whose geometry is the output
    :param line: the 1-based line of the statement the output is read from
    :param kind: ``out_``, ``export``, ``final`` or ``last``
    :param marker: None when the DSL does not mark it open, ``""`` when it marks it open with no reason, else the reason
    """

    node: str
    line: int
    kind: str
    marker: str | None = None


@dataclass
class Finding:
    """What the check found for one output.

    :param file: the DSL file
    :param output: the output read
    :param status: ``closed``, ``open``, ``exempt``, ``unreasoned``, ``failed`` or ``empty``
    :param boundary_edges: boundary edges counted by ``mesh-topology``
    :param non_manifold_edges: non-manifold edges counted by ``mesh-topology``
    :param detail: the reason for an exemption, or the failure line
    """

    file: Path
    output: Output
    status: str
    boundary_edges: int = 0
    non_manifold_edges: int = 0
    vertices: int = 0
    faces: int = 0
    detail: str = ""
    report: dict = field(default_factory=dict)

    @property
    def refused(self):
        return self.status in ("open", "unreasoned", "failed")

    def describe(self):
        """One line naming the file, the node and the counts."""
        where = f"{self.file}:{self.output.line} node {self.output.node}"
        counts = f"{self.boundary_edges} boundary edge(s), {self.non_manifold_edges} non-manifold edge(s)"
        if self.status == "closed":
            return f"closed   {where}: watertight ({self.vertices} vertices, {self.faces} faces)"
        if self.status == "exempt":
            return f"exempt   {where}: {counts}; marked open: {self.detail}"
        if self.status == "unreasoned":
            return (
                f"REFUSED  {where}: {counts}; the marker `# open` gives no reason, so the output is "
                f"not exempt. Write `# open: <why this output is a sheet or hollow on purpose>`"
            )
        if self.status == "failed":
            lines = [line for line in self.detail.splitlines() if line.strip()]
            shown = " | ".join(lines[:2])[:500] + (
                f" (+{len(lines) - 2} more line(s))" if len(lines) > 2 else ""
            )
            return f"REFUSED  {where}: the output could not be built and counted: {shown}"
        if self.status == "empty":
            return f"skipped  {where}: no faces to count ({self.detail})"
        return (
            f"REFUSED  {where}: not watertight, {counts}. Close the solid, or mark the output "
            f"`# open: <reason>` when it is open by design"
        )


def is_production(relative):
    """Whether a path inside the cromwell_movie repository is a production DSL.

    :param relative: the path from the repository (or worktree) root, forward slashes
    :return: True for a ``.dsl`` under ``assets/`` or ``dsl/`` outside tmp/, plans and ``.claude``
    """
    parts = Path(relative).parts
    return (
        relative.endswith(".dsl")
        and bool(parts)
        and parts[0] in PRODUCTION_ROOTS
        and not any(part in EXCLUDED_PARTS for part in parts)
    )


def split_comment(line):
    """Split a DSL line into its code and the comment after a ``#`` outside a string.

    :param line: one source line
    :return: (code, comment text from the ``#``, or "")
    """
    quoted = False
    index = 0
    while index < len(line):
        char = line[index]
        if char == "\\" and quoted:
            index += 2
            continue
        if char == '"':
            quoted = not quoted
        elif char == "#" and not quoted:
            return line[:index], line[index:]
        index += 1
    return line, ""


def marker_of(comment):
    """The marker in one comment.

    :param comment: a comment from its ``#``
    :return: None when it is not an ``# open`` marker, else the reason ("" when none is given)
    """
    found = MARKER.match(comment.strip())
    if not found:
        return None
    return (found.group(1) or "").strip()


def statements_of(source):
    """The top-level statements of a DSL file, each with the lines it spans and its comments.

    :param source: the file's text
    :return: dicts with ``id``, ``function``, ``first``, ``last`` (1-based lines), ``text`` (code) and ``comments``
    """
    lines = source.splitlines()
    found = []
    in_def = False
    index = 0
    while index < len(lines):
        code, _ = split_comment(lines[index])
        if in_def:
            if DEF_END.match(code):
                in_def = False
            index += 1
            continue
        if DEF_START.match(code):
            in_def = True
            index += 1
            continue
        start = STATEMENT.match(code)
        if not start:
            index += 1
            continue
        first = index
        depth = 0
        codes = []
        comments = []
        while index < len(lines):
            code, comment = split_comment(lines[index])
            codes.append(code)
            if comment:
                comments.append(comment)
            depth += code.count("(") - code.count(")")
            index += 1
            if depth <= 0:
                break
        above = []
        scan = first - 1
        while scan >= 0 and lines[scan].strip().startswith("#"):
            above.append(lines[scan].strip())
            scan -= 1
        found.append(
            {
                "id": start.group(1),
                "function": start.group(2),
                "first": first + 1,
                "last": index,
                "text": "\n".join(codes),
                "comments": comments + above,
            }
        )
    return found


def outputs_of(source):
    """The outputs of a DSL file, each with the marker its DSL gives it.

    :param source: the file's text
    :return: the Outputs in file order; none for a file with no top-level statement
    """
    statements = statements_of(source)
    by_id = {statement["id"]: statement for statement in statements}
    outputs = {}

    def add(node, line, kind, *marking):
        existing = outputs.get(node)
        markers = [marker_of(comment) for statement in marking for comment in statement["comments"]]
        markers = [one for one in markers if one is not None]
        if existing is None:
            existing = outputs[node] = Output(node, line, kind)
        if markers and existing.marker in (None, ""):
            existing.marker = next((one for one in markers if one), markers[0])

    final = by_id.get(FINAL)
    if final is not None:
        # A built file (the body plus its library, ending in ``final``) has the one output ``final``
        # is: the body's other ``out_`` nodes belong to the sibling files built for them.
        named = GEOMETRY_ARGUMENT.search(final["text"])
        source = by_id.get(named.group(1)) if named else None
        add(FINAL, final["first"], "final", *([final, source] if source else [final]))
    else:
        for statement in statements:
            if statement["id"].startswith(OUTPUT_PREFIX):
                add(statement["id"], statement["first"], "out_", statement)
    for statement in statements:
        if statement["function"].split(".")[-1] == EXPORT_FUNCTION:
            named = GEOMETRY_ARGUMENT.search(statement["text"])
            producer = by_id.get(named.group(1)) if named else None
            if producer is None:
                add(statement["id"], statement["first"], "export", statement)
            else:
                add(producer["id"], producer["first"], "export", producer, statement)
    if not outputs and statements:
        last = statements[-1]
        add(last["id"], last["first"], "last", last)
    return sorted(outputs.values(), key=lambda output: output.line)


def json_of(text):
    """The first JSON object in a command's output, or an empty dict."""
    start = text.find("{")
    if start < 0:
        return {}
    try:
        return json.JSONDecoder().raw_decode(text[start:])[0]
    except ValueError:
        return {}


def cli(checkout, *arguments, timeout=OUTPUT_TIMEOUT_SECONDS):
    """Run one ``ixdar-cli`` command in a checkout and read its JSON answer.

    :param checkout: the Ixdar checkout whose scene answers
    :param arguments: the command and its flags
    :param timeout: seconds before the call is abandoned
    :return: (parsed JSON or {}, the command's combined output)
    """
    result = subprocess.run(
        worktree.resolved(["uv", "run", "ixdar-cli", *arguments]),
        cwd=str(checkout),
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=timeout,
    )
    text = result.stdout + result.stderr
    return json_of(result.stdout), text


def live_scenes(checkout):
    """The scenes ixdar-cli started in a checkout that are still running.

    :param checkout: an Ixdar checkout
    :return: ``pid=<n> scene=<id>`` strings
    """
    alive = []
    for record in (checkout / "tmp" / "automation").glob("*.json"):
        try:
            data = json.loads(record.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        listing = subprocess.run(
            ["tasklist", "/FI", f"PID eq {data.get('pid')}"], capture_output=True, text=True
        )
        if str(data.get("pid")) in listing.stdout:
            alive.append(f"pid={data.get('pid')} scene={data.get('scene')}")
    return alive


def slot_path():
    """The scratch checkout of Ixdar's master the check runs scenes in."""
    return worktree.CODE_ROOT / "Ixdar" / ".claude" / "worktrees" / SLOT


def scene_checkout(path, branch):
    """Where the scene runs: the ticket's Ixdar worktree when it has one, else the master slot.

    :param path: the worktree ``wt done`` runs in (or None for a sweep)
    :param branch: its branch (or "")
    :return: (the checkout, whether it is the ixd-owned slot)
    """
    ixdar = worktree.CODE_ROOT / "Ixdar"
    candidates = [path] if path else []
    candidates += worktree.ticket_worktrees(branch) if branch else []
    for candidate in candidates:
        if candidate and candidate.parent.parent.parent == ixdar and (candidate / "pom.xml").exists():
            return candidate, False
    return slot_path(), True


def prepare_slot():
    """Create the master slot or move it to master's commit; call it holding the slot's lock."""
    main = worktree.CODE_ROOT / "Ixdar"
    commit = worktree.git(main, "rev-parse", worktree.main_branch_of(main))
    slot = slot_path()
    fresh = not (slot / ".git").exists()
    perf.prepare_baseline(main, commit, slot=slot)
    if fresh:
        worktree.seed_environment(slot)
    return slot


class Scene:
    """One headless ``mesh-viewer`` scene in an Ixdar checkout, started and stopped around the checks."""

    def __init__(self, checkout, owned):
        self.checkout = checkout
        self.owned = owned

    def __enter__(self):
        running = live_scenes(self.checkout)
        if running and self.owned:
            print(f"== watertight: stopping the leftover scene in {self.checkout.name}: {', '.join(running)}")
            cli(self.checkout, "shutdown", timeout=120)
        elif running:
            raise SystemExit(
                f"{self.checkout} already has a live scene ({', '.join(running)}); the watertight check "
                f"needs the checkout's one scene. Stop it with `uv run ixdar-cli shutdown` there and run again."
            )
        print(f"== watertight: starting the {SCENE} scene in {self.checkout} (builds when the code moved)")
        data, text = cli(
            self.checkout, "run-scene", "--scene", SCENE, "--keep-alive", timeout=SCENE_START_SECONDS
        )
        if data.get("ok") is False or "error" in data:
            raise SystemExit(f"the {SCENE} scene did not start in {self.checkout}:\n{text[-2000:]}")
        return self

    def __exit__(self, *_):
        cli(self.checkout, "shutdown", timeout=180)

    def count(self, file, output):
        """Build one output of one DSL file and count its edges with ``mesh-topology``.

        :param file: the DSL file, absolute
        :param output: the Output to read
        :return: a Finding with the counts, ``failed`` when it could not be built or counted
        """
        finding = Finding(file, output, "failed")
        arguments = ["mesh-dsl", "--name", str(file), "--node", output.node]
        try:
            loaded, text = cli(self.checkout, *arguments)
        except subprocess.TimeoutExpired:
            cli(self.checkout, "shutdown", timeout=180)
            finding.detail = f"timed out after {OUTPUT_TIMEOUT_SECONDS}s building it; the scene was stopped"
            raise SceneLost(finding)
        if not loaded.get("ok"):
            finding.detail = (loaded.get("error") or text.strip()[-600:] or "no answer").strip()
            return finding
        finding.vertices = int(loaded.get("vertices", 0) or 0)
        finding.faces = int(loaded.get("faces", 0) or 0)
        if finding.faces == 0:
            finding.status, finding.detail = "empty", "the output has no faces (a curve or point set)"
            return finding
        try:
            report, text = topology(self.checkout)
        except subprocess.TimeoutExpired:
            cli(self.checkout, "shutdown", timeout=180)
            finding.detail = f"mesh-topology took over {OUTPUT_TIMEOUT_SECONDS}s; the scene was stopped"
            raise SceneLost(finding)
        counts = topology_counts(report)
        if counts is None:
            finding.detail = f"mesh-topology gave no edge counts: {text.strip()[-400:]}"
            return finding
        finding.boundary_edges, finding.non_manifold_edges = counts
        finding.report = report
        return judge(finding)


TOPOLOGY_CALL = (
    "import json; from ixdar_automation_cli.automation_client import AutomationClient; "
    "print(json.dumps(AutomationClient().request_json('/mesh/topology', {{'duplicate_tolerance': 0}}, timeout={wait})))"
)


def topology(checkout):
    """The shown mesh's ``mesh-topology`` report, waiting as long as the count takes.

    ``ixdar-cli mesh-topology`` is this route (``POST /mesh/topology``, the one counter). The route
    now declares ``waitSeconds`` (TOOL-84), so the CLI waits as long as the gate, but a checkout
    built before that gives it ten seconds, and the film's whole-building meshes (millions of
    vertices) take longer than that to count. The checkout's own client is called with the long
    wait explicitly so either build works; the duplicate-position scan, which the gate does not read, is
    skipped (``duplicate_tolerance`` 0, as ``mesh-topology --duplicate-tolerance 0``).

    :param checkout: the Ixdar checkout whose scene holds the mesh
    :return: (the parsed report or {}, the raw output)
    """
    result = subprocess.run(
        worktree.resolved(["uv", "run", "python", "-c", TOPOLOGY_CALL.format(wait=OUTPUT_TIMEOUT_SECONDS)]),
        cwd=str(checkout),
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=OUTPUT_TIMEOUT_SECONDS + 60,
    )
    return json_of(result.stdout), result.stdout + result.stderr


class SceneLost(Exception):
    """The scene had to be stopped mid-run; the finding names the output that took too long."""

    def __init__(self, finding):
        super().__init__(finding.detail)
        self.finding = finding


def topology_counts(report):
    """The boundary and non-manifold edge counts out of a ``mesh-topology`` answer.

    :param report: the parsed JSON ``mesh-topology`` printed
    :return: (boundary edges, non-manifold edges), or None when the answer has neither
    """
    boundary = report.get("boundary_edge_count")
    non_manifold = report.get("non_manifold_edge_count")
    if boundary is None or non_manifold is None:
        return None
    return int(boundary), int(non_manifold)


def judge(finding):
    """Set a finding's status from its counts and its output's marker.

    :param finding: a Finding whose counts are filled
    :return: the same Finding
    """
    if finding.boundary_edges == 0 and finding.non_manifold_edges == 0:
        finding.status = "closed"
        return finding
    marker = finding.output.marker
    if marker is None:
        finding.status = "open"
    elif len(marker.split()) < MIN_REASON_WORDS:
        finding.status = "unreasoned"
        finding.detail = marker
    else:
        finding.status, finding.detail = "exempt", marker
    return finding


def built_sibling(file, output):
    """The built file that carries a body file's ``out_<material>`` output, when there is one.

    The film's body files (``abbey_nave.dsl``) call groups of a shared library that ``build.py``
    inlines, so a body alone does not run; ``abbey_nave.stone.dsl`` (this folder or ``built/``) is
    the runnable file whose ``final`` is the body's ``out_stone`` and is counted in its place.

    :param file: the DSL file
    :param output: one of its outputs
    :return: the built file's path, or None when the output is counted from this file
    """
    if output.kind != "out_" or "." in file.stem:
        return None
    material = output.node.removeprefix(OUTPUT_PREFIX)
    for folder in (file.parent, file.parent / "built"):
        candidate = folder / f"{file.stem}.{material}.dsl"
        if candidate.is_file():
            return candidate
    return None


def check_files(files, scene_host):
    """Count every output of the given DSL files and return the findings.

    :param files: absolute ``.dsl`` paths
    :param scene_host: (checkout, owned) from ``scene_checkout``
    :return: the Findings in file and output order
    """
    findings = []
    work = []
    queue = list(files)
    seen = set(queue)
    while queue:
        file = queue.pop(0)
        outputs = outputs_of(file.read_text(encoding="utf-8", errors="replace"))
        if not outputs:
            print(f"== watertight: {file}: no output statement (groups only), nothing to count")
        for output in outputs:
            built = built_sibling(file, output)
            if built is None:
                work.append((file, output))
                continue
            print(f"== watertight: {file.name} {output.node}: built into {built.name}, counted there")
            if built not in seen:
                seen.add(built)
                queue.append(built)
    if not work:
        return findings
    checkout, owned = scene_host
    lock = perf.BaselineLock(checkout) if owned else None
    if lock:
        lock.__enter__()
    try:
        if owned:
            prepare_slot()
        with Scene(checkout, owned) as scene:
            for file, output in work:
                started = time.time()
                try:
                    finding = scene.count(file, output)
                except SceneLost as lost:
                    findings.append(lost.finding)
                    for rest_file, rest_output in work[len(findings) :]:
                        findings.append(
                            Finding(rest_file, rest_output, "failed", detail="not run: the scene was stopped")
                        )
                    break
                findings.append(finding)
                print(f"   [{time.time() - started:5.1f}s] {finding.describe()}")
    finally:
        if lock:
            lock.__exit__()
    return findings


def changed_production_files(path, branch):
    """The production DSLs a ticket's change adds or edits, in every cromwell_movie worktree it has.

    :param path: the worktree ``wt done`` runs in
    :param branch: its branch, naming the ticket's other worktrees
    :return: absolute paths of existing ``.dsl`` files, sorted
    """
    roots = [path] + [other for other in worktree.ticket_worktrees(branch) if other != path]
    found = []
    for root in roots:
        if worktree.main_checkout_of(root).name != PRODUCTION_REPO:
            continue
        result = subprocess.run(
            ["git", "-C", str(root), "status", "--porcelain", "-z", "--untracked-files=all"],
            capture_output=True,
            text=True,
            encoding="utf-8",
        )
        entries = result.stdout.split("\0")
        skip_next = False
        for entry in entries:
            if skip_next:
                skip_next = False
                continue
            if len(entry) < 4:
                continue
            status, name = entry[:2], entry[3:]
            if "R" in status or "C" in status:
                skip_next = True
            if "D" in status.replace(" ", ""):
                continue
            if is_production(name.replace("\\", "/")) and (root / name).is_file():
                found.append((root / name).resolve())
    return sorted(set(found))


def summary(findings):
    """The closing lines of a check: counts, every exemption with its reason, then the refusals.

    :param findings: the Findings of one run
    :return: (text, refusals)
    """
    refused = [finding for finding in findings if finding.refused]
    exempt = [finding for finding in findings if finding.status == "exempt"]
    lines = [
        f"== watertight: {len(findings)} output(s): "
        f"{sum(1 for finding in findings if finding.status == 'closed')} closed, {len(exempt)} exempt, "
        f"{len(refused)} refused"
    ]
    for finding in exempt:
        lines.append(
            f"   exemption: {finding.file}:{finding.output.line} node {finding.output.node}: {finding.detail}"
        )
    return "\n".join(lines), refused


def require_watertight(path, branch):
    """The ``wt done`` gate: every output of every production DSL the ticket changes is closed or marked open.

    :param path: the worktree directory
    :param branch: its branch
    :return: the Findings, each carrying the ``mesh-topology`` report the acceptance sheet reads
    """
    files = changed_production_files(path, branch)
    if not files:
        print(
            f"== watertight: no .dsl under {PRODUCTION_REPO}/{'|'.join(PRODUCTION_ROOTS)} in the change, nothing to count"
        )
        return []
    waiver = ((worktree.ticket_for(branch) or {}).get("not-watertight") or "").strip()
    if waiver:
        print(
            f"== watertight: SKIPPED for {len(files)} production DSL(s): the user marked this ticket "
            f"not watertight: {waiver}"
        )
        return []
    print(
        f"== watertight: {len(files)} production DSL(s) in the change; counting each output with mesh-topology"
    )
    findings = check_files(files, scene_checkout(path, branch))
    text, refused = summary(findings)
    print(text)
    if refused:
        listing = "\n".join(f"  {finding.describe()}" for finding in refused)
        raise SystemExit(
            f"{len(refused)} production output(s) are not watertight; nothing marked.\n{listing}\n"
            f"A film asset is a closed solid. Close the holes (`ixdar-cli mesh-holes` lists them), or, "
            f"for an output that is a sheet by design (cloth, a hair card, a flag), mark its line "
            f"`# open: <reason>` in the DSL."
        )
    return findings


def sweep_report(roots, files, findings):
    """The sweep's Markdown report.

    :param roots: the checkouts swept
    :param files: every production DSL swept
    :param findings: the Findings of the run
    :return: the report text
    """

    def row(finding, last):
        return (
            f"| `{finding.file}` | {finding.output.line} | `{finding.output.node}` | "
            f"{finding.boundary_edges} | {finding.non_manifold_edges} | {last} |"
        )

    head = "| file | line | node | boundary edges | non-manifold edges | {} |\n| --- | --- | --- | --- | --- | --- |"
    by_status = {}
    for finding in findings:
        by_status.setdefault(finding.status, []).append(finding)
    lines = [
        "# Watertight sweep",
        "",
        f"Roots: {', '.join(f'`{root}`' for root in roots)}",
        f"{len(files)} production DSL(s), {len(findings)} output(s): "
        + ", ".join(f"{len(group)} {status}" for status, group in sorted(by_status.items())),
        "",
        "## Open outputs, no marker (to ticket)",
        "",
    ]
    open_ones = by_status.get("open", [])
    lines += (
        [head.format("marker")] + [row(finding, "none") for finding in open_ones] if open_ones else ["none"]
    )
    for title, status, last in (
        ("Marked open with a reason (exempt)", "exempt", lambda finding: finding.detail),
        ("Marked open with no reason (refused)", "unreasoned", lambda finding: finding.detail or "no reason"),
        ("Could not be built or counted", "failed", lambda finding: finding.detail.replace("\n", " ")[:300]),
        ("No faces to count", "empty", lambda finding: finding.detail),
    ):
        group = by_status.get(status, [])
        lines += ["", f"## {title}", ""]
        lines += (
            [head.format("reason")] + [row(finding, last(finding)) for finding in group]
            if group
            else ["none"]
        )
    lines += ["", "## Closed", "", f"{len(by_status.get('closed', []))} output(s) are watertight.", ""]
    return "\n".join(lines)


def all_production_files(root):
    """Every production DSL in a cromwell_movie checkout or worktree.

    :param root: the checkout directory
    :return: absolute paths, sorted
    """
    return sorted(
        file.resolve()
        for folder in PRODUCTION_ROOTS
        for file in (root / folder).rglob("*.dsl")
        if is_production(file.relative_to(root).as_posix())
    )
