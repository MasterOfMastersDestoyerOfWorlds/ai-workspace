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
* in either case the geometry an ``export_mesh`` statement writes (the node ``geometry=`` names).

Exports. Building an output runs the file's ``export_mesh`` lines, so the scene rewrites
``source.glb``, perhaps from master's build in the shared slot. The check writes no file: every
export target is copied aside first and put back, bytes and times, when it ends (a target the
scene created is removed), and a rewrite with different bytes is reported. The review gates
that want ``preview.png`` and the comparisons newer than ``source.glb`` see what the agent
exported, and still refuse a preview older than it.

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
reason, and the sweep lists them all. An output marked open with a reason is still counted, but
when the count fails (a terrain of a hundred thousand grass shells outlasts the scene's
main-thread limit) it stays exempt, marked "not counted", instead of refusing.
"""

import hashlib
import json
import os
import re
import shutil
import subprocess
import tempfile
import time
from contextlib import contextmanager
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
EXPORT_PATH = re.compile(r'\bexport_mesh\s*\([^)]*?\bpath\s*=\s*"([^"]+)"', re.DOTALL)
DATA_ROOT_VARIABLE = "IXDAR_DATA_ROOT"
DATA_ROOT_PLACEHOLDER = "${" + DATA_ROOT_VARIABLE + "}"
DEATH = re.compile(r"OutOfMemoryError|Exception in thread \"main\"|fatal error", re.IGNORECASE)
FRESH_SCENE_VERTICES = 2_000_000
# The user's rule: a JVM heap is 4g or 8g, nothing else. Every check scene gets the 8g.
SCENE_HEAP_GIB = 8
# Outputs known to outgrow the scene, and the ticket that shrinks them.
OVERSIZED = {"abbey_whole": "abbey_whole out_stone is DSL-163's overproduction problem"}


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
        if self.status == "exempt" and not self.report:
            return f"exempt   {where}: built, not counted; marked open: {self.detail}"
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


def cli(checkout, *arguments, timeout=OUTPUT_TIMEOUT_SECONDS, heap_gib=None):
    """Run one ``ixdar-cli`` command in a checkout and read its JSON answer.

    :param checkout: the Ixdar checkout whose scene answers
    :param arguments: the command and its flags
    :param timeout: seconds before the call is abandoned
    :param heap_gib: the maximum heap of a JVM the command starts (``JAVA_TOOL_OPTIONS -Xmx``), or
        None for the JVM's default (a quarter of the machine's memory)
    :return: (parsed JSON or {}, the command's combined output)
    """
    environment = None
    if heap_gib:
        environment = dict(os.environ)
        environment["JAVA_TOOL_OPTIONS"] = (
            f"{environment.get('JAVA_TOOL_OPTIONS', '')} -Xmx{heap_gib}g".strip()
        )
    result = subprocess.run(
        worktree.resolved(["uv", "run", "ixdar-cli", *arguments]),
        cwd=str(checkout),
        env=environment,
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

    The Ixdar worktree of the branch's name counts even when the ticket's repo field leaves Ixdar
    out, as ``ixdar-cli`` itself pairs a film worktree with it (``checkout_root``).

    :param path: the worktree ``wt done`` runs in (or None for a sweep)
    :param branch: its branch (or "")
    :return: (the checkout, whether it is the ixd-owned slot)
    """
    ixdar = worktree.CODE_ROOT / "Ixdar"
    candidates = [path] if path else []
    candidates += (
        [*worktree.ticket_worktrees(branch), ixdar / ".claude" / "worktrees" / branch] if branch else []
    )
    for candidate in candidates:
        if candidate and candidate.parent.parent.parent == ixdar and (candidate / "pom.xml").exists():
            return candidate, False
    return slot_path(), True


@contextmanager
def ixdar_cli_project(path, branch):
    """The Ixdar project whose ``ixdar-cli`` runs a launch entry of a worktree that is not Ixdar's.

    The CLI reads the entry from the working directory's launch.json and builds the Ixdar
    worktree of the same name when there is one, so master's CLI (the main checkout's) is used for
    that; with none it builds its own checkout, so the master slot is used, held under its lock.

    :param path: a film worktree
    :param branch: its branch
    :return: a context yielding (the directory to pass as ``uv run --project``, the checkout the
        scene runs in and writes its ``tmp/logs`` to)
    """
    checkout, owned = scene_checkout(path, branch)
    if not owned:
        yield worktree.CODE_ROOT / "Ixdar", checkout
        return
    with perf.BaselineLock(checkout):
        prepare_slot()
        yield checkout, checkout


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

    def __init__(self, checkout, owned, heap_gib=None):
        self.checkout = checkout
        self.owned = owned
        self.heap_gib = heap_gib
        self.built = 0

    def alive(self):
        """Whether the scene's process still runs."""
        return bool(live_scenes(self.checkout))

    def cause(self):
        """The line of the scene's log that says why it stopped (an ``OutOfMemoryError``), or ""."""
        log = self.checkout / "tmp" / "logs" / f"latest-{SCENE}.log"
        try:
            lines = log.read_text(encoding="utf-8", errors="replace").splitlines()
        except OSError:
            return ""
        fatal = [line.strip() for line in lines if DEATH.search(line)]
        return fatal[-1] if fatal else ""

    def died(self, finding):
        """Raise SceneDied when the scene's process is gone, naming the cause in the finding."""
        if self.alive():
            return
        cause = self.cause() or "the process exited"
        finding.detail = f"the {SCENE} scene died building it: {cause}"
        raise SceneDied(finding, cause)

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
        heap = f", heap {self.heap_gib} GiB" if self.heap_gib else ""
        print(
            f"== watertight: starting the {SCENE} scene in {self.checkout} (builds when the code moved{heap})"
        )
        data, text = cli(
            self.checkout,
            "run-scene",
            "--scene",
            SCENE,
            "--keep-alive",
            timeout=SCENE_START_SECONDS,
            heap_gib=self.heap_gib,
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
            self.died(finding)
            finding.detail = (loaded.get("error") or text.strip()[-600:] or "no answer").strip()
            return finding
        finding.vertices = int(loaded.get("vertices", 0) or 0)
        self.built += finding.vertices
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
            self.died(finding)
            failure = f"mesh-topology gave no edge counts: {text.strip()[-400:]}"
            if reasoned(output.marker):
                # Built, and open on purpose: the edge count would only confirm the mark.
                finding.status = "exempt"
                why = str(report.get("error") or (text.strip().splitlines() or ["no answer"])[-1])[:300]
                finding.detail = f"{output.marker} (not counted: mesh-topology: {why})"
            else:
                finding.detail = failure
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


class SceneDied(SceneLost):
    """The scene's process died under an output (out of memory); a fresh scene may build it."""

    def __init__(self, finding, cause):
        super().__init__(finding)
        self.cause = cause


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


def reasoned(marker):
    """Whether an ``# open`` marker gives a reason long enough to exempt its output."""
    return marker is not None and len(marker.split()) >= MIN_REASON_WORDS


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
    elif not reasoned(marker):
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


def export_targets(file):
    """The files a DSL's ``export_mesh`` lines write, as the scene resolves them.

    A path is forward from the DSL file's folder, or below ``${IXDAR_DATA_ROOT}`` (skipped when the
    variable is unset, as the scene then writes elsewhere); a path given by a group parameter is
    not a literal and is not found.

    :param file: the DSL file, absolute
    :return: absolute paths
    """
    targets = []
    for path in EXPORT_PATH.findall(file.read_text(encoding="utf-8", errors="replace")):
        if path.startswith(DATA_ROOT_PLACEHOLDER):
            root = os.environ.get(DATA_ROOT_VARIABLE)
            if root:
                targets.append(Path(root) / path[len(DATA_ROOT_PLACEHOLDER) :].lstrip("/\\"))
        else:
            targets.append(file.parent / path)
    return targets


def digest(path):
    """The SHA-256 of a file's bytes."""
    hasher = hashlib.sha256()
    with open(path, "rb") as stream:
        for block in iter(lambda: stream.read(1 << 20), b""):
            hasher.update(block)
    return hasher.hexdigest()


class KeptExports:
    """Put every export the check's scene writes back as it was: same bytes, same times.

    Building an output reruns the file's ``export_mesh`` lines, and the scene that does it may be
    master's build in the shared slot, whose mesh can differ from the ticket's (DSL-157's chair
    lost its labels that way). The check counts; it never writes the ticket's files. So each
    export target is copied aside before the scene starts and copied back, times included, when
    the check ends; a target that did not exist before is removed. The review gates that want
    ``preview.png`` newer than ``source.glb`` then see the file the agent exported.
    """

    def __init__(self, files):
        self.targets = list(
            dict.fromkeys(target.resolve() for file in files for target in export_targets(file))
        )
        self.aside = None
        self.saved = {}

    def __enter__(self):
        self.aside = Path(tempfile.mkdtemp(prefix="ixd-watertight-exports-"))
        for number, target in enumerate(self.targets):
            if target.is_file():
                copy = self.aside / f"{number}{target.suffix}"
                shutil.copy2(target, copy)
                self.saved[target] = (copy, digest(copy))
        return self

    def __exit__(self, *_):
        for target in self.targets:
            if target not in self.saved:
                if target.is_file():
                    target.unlink()
                    print(f"== watertight: removed {target}, which the scene's export_mesh wrote")
                continue
            copy, sha = self.saved[target]
            if target.is_file() and target.stat().st_mtime_ns == copy.stat().st_mtime_ns:
                continue
            changed = not target.is_file() or digest(target) != sha
            shutil.copy2(copy, target)
            print(
                f"== watertight: {target} put back as exported"
                + (
                    " (the scene's export_mesh wrote different bytes: the DSL, built here, no longer "
                    "makes the mesh on disk)"
                    if changed
                    else " (the scene rewrote the same bytes)"
                )
            )
        shutil.rmtree(self.aside, ignore_errors=True)


def out_of_memory(finding, cause):
    """The one infrastructure refusal of an output that killed a fresh scene too."""
    known = OVERSIZED.get(finding.file.stem)
    finding.detail = (
        f"INFRASTRUCTURE: out of memory at {SCENE_HEAP_GIB}g, twice (the second time in a fresh "
        f"scene): {cause or 'the scene exited'}" + (f"; {known}" if known else "")
    )
    return finding


def count_all(work, checkout, owned):
    """Count each output in a scene, starting a fresh scene when one dies or has built a lot.

    One scene builds output after output, and the heap an earlier file's graph left behind can
    take a scene down on a whole-building mesh. So a new file starts a fresh scene once the old
    one has built ``FRESH_SCENE_VERTICES``, and a scene that dies under an output (an
    ``OutOfMemoryError``) is replaced by a fresh one, at the same ``SCENE_HEAP_GIB`` heap, and the
    output built once more; an output that kills that scene too is one infrastructure refusal,
    "out of memory", and the rest carry on.

    :param work: (file, Output) pairs in order
    :param checkout: the Ixdar checkout the scenes run in
    :param owned: whether it is the ixd-owned slot
    :return: the Findings in order
    """
    findings = []
    scene = None
    last_file = None
    try:
        for file, output in work:
            if scene is not None and file != last_file and scene.built > FRESH_SCENE_VERTICES:
                print(f"== watertight: the scene built {scene.built} vertices; a fresh one for {file.name}")
                scene.__exit__()
                scene = None
            last_file = file
            started = time.time()
            for attempt in (1, 2):
                if scene is None:
                    scene = Scene(checkout, owned, heap_gib=SCENE_HEAP_GIB).__enter__()
                try:
                    finding = scene.count(file, output)
                    break
                except SceneDied as died:
                    finding, cause, scene = died.finding, died.cause, None
                    if attempt == 1:
                        print(
                            f"== watertight: INFRASTRUCTURE: {finding.detail}; building it again in a fresh scene"
                        )
                    else:
                        out_of_memory(finding, cause)
                except SceneLost as lost:
                    finding, scene = lost.finding, None
                    break
            findings.append(finding)
            print(f"   [{time.time() - started:5.1f}s] {finding.describe()}")
    finally:
        if scene is not None:
            scene.__exit__()
    return findings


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
    # One run per checkout at a time, the shared slot and a ticket's own worktree alike: a second
    # run would stop or reload the first one's scene. The lock is held until the holder exits.
    with perf.BaselineLock(checkout):
        if owned:
            prepare_slot()
        with KeptExports(dict.fromkeys(file for file, _ in work)):
            return count_all(work, checkout, owned)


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
