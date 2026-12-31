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
its boundary loops and non-manifold edges. The scene runs in ``<Ixdar>/.ixd/worktrees/.watertight``,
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

Winding (TOOL-99). The user's rule: the DSL must not be able to produce output we do not want. So
every output, a production one or one of Ixdar's bundled DSLs a ticket changes, must have no
closed shell turned inside out (negative signed volume with most faces inward by ray parity, so a
cavity is not one), no face folded through its own shell (a closed shell's face whose ray parity
over that shell alone disagrees with its volume's sign, as where a press pushes the skin through
itself; other shells overlapping it do not count) and no edge two faces wind the same way along.
The same ``mesh-topology`` answer says so (``inward_shell_count``, ``folded_face_count``,
``unoriented_edge_count``), so a sound output costs nothing. A faulty one is rebuilt by
``ixdar-cli mesh-dsl-winding``, which names each node whose output has more of any of them than
its inputs; the refusal names the first. A transform the
change adds whose scale may mirror is rerun undone by the same route, and refused when undoing it
turns shells inward: a mirror may not hide a node's winding. Nothing exempts a winding fault, not
``# open`` and not the ticket's ``not-watertight`` waiver: the fix is in the node.
"""

import hashlib
import json
import os
import re
import shutil
import subprocess
import tempfile
import time
import uuid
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
    :param production: False for a DSL whose winding is checked but whose closure is not (Ixdar's bundled DSLs)
    :param mirror_lines: ``file:line`` of the mirroring transforms the change adds, spelled from this file's folder
    """

    node: str
    line: int
    kind: str
    marker: str | None = None
    production: bool = True
    mirror_lines: tuple = ()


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
    winding: dict = field(default_factory=dict)

    @property
    def refused(self):
        return self.status in ("open", "unreasoned", "failed") or bool(winding_faults(self))

    def describe(self):
        """The watertight line, then a line per winding fault, naming the file, the node and the counts."""
        return "\n".join([self.describe_closure(), *winding_faults(self)])

    def describe_closure(self):
        """One line naming the file, the node and the edge counts."""
        where = f"{self.file}:{self.output.line} node {self.output.node}"
        if self.status == "unjudged":
            return f"built    {where}: not production, closure not judged ({self.vertices} vertices, {self.faces} faces)"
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


def ixdar_glb(path):
    """Identify a copied Ixdar export by the GLB JSON chunk, without reading its mesh buffers."""
    if path.suffix.lower() != ".glb" or not path.is_file():
        return False
    with path.open("rb") as stream:
        header = stream.read(20)
        if header[:4] != b"glTF" or header[16:20] != b"JSON":
            return False
        length = int.from_bytes(header[12:16], "little")
        if length > path.stat().st_size - len(header):
            return False
        try:
            metadata = json.loads(stream.read(length))
        except (ValueError, UnicodeError):
            return False
        return metadata.get("asset", {}).get("generator") == "ixdar GltfMeshWriter"


def generated_import(file, name):
    """Recognize a reloaded part by its export target, including a DSL under the data root."""
    if name.startswith(DATA_ROOT_PLACEHOLDER):
        checkout = next((p for p in file.parents if (p / ".git").exists()), file.parent)
        roots = {checkout, Path(os.environ.get(DATA_ROOT_VARIABLE) or checkout)}
        name = name[len(DATA_ROOT_PLACEHOLDER) :].lstrip("/\\")
    else:
        roots = {file.parent}
    for root in roots:
        target = (root / name).resolve()
        if ixdar_glb(target):
            return True
        producers = {file, target.parent.with_suffix(".dsl")}
        info = target.parent / "part.json"
        if info.is_file():
            part = json.loads(info.read_text(encoding="utf-8-sig"))
            if part.get("dsl"):
                producers.update(parent / part["dsl"] for parent in info.parents)
        for producer in producers:
            if producer.is_file() and target in (p.resolve() for p in export_targets(producer)):
                return True
    return False


def require_imported_repairs(files):
    """Check repair inputs before the scene can hide a defect by dropping faces or shells.

    Check group bodies as well as outputs. Only a load (optionally triangulated) establishes
    an import. A group parameter could just as easily carry a generated mesh.
    """
    refusals = []
    for file in files:
        source = file.read_text(encoding="utf-8-sig")
        if "repair_mesh" not in source:
            continue
        imports = {}
        strings = []

        def literal(match):
            strings.append(match.group()[1:-1])
            return f'"{len(strings) - 1}"'

        code = "\n".join(split_comment(line)[0] for line in source.splitlines())
        code = re.sub(r'"(?:\\.|[^"\\])*"', literal, code)
        events = (
            r"(?m)^[ \t]*(?P<scope>def\s+|end\b)|^[ \t]*(?P<node>\w+)\s*=\s*(?=\w+\s*\()|\brepair_mesh\s*\("
        )
        for match in re.finditer(events, code):
            if match["scope"]:
                imports.clear()
                continue
            expression = code[match.end() :]
            if not match["node"]:
                depth = 1
                stop = len(expression)
                for stop, char in enumerate(expression):
                    depth += (char == "(") - (char == ")")
                    if not depth:
                        break
                geometry = re.search(r"(?:^|,)\s*geometry\s*=\s*", expression[:stop])
                expression = expression[geometry.end() : stop] if geometry else ""
            expression = re.sub(r"^\s*(?:triangulate_mesh\s*\(\s*geometry\s*=\s*)?", "", expression)
            load = re.match(r'load_mesh\s*\([^()]*?\bpath\s*=\s*"(\d+)"', expression)
            # Older checkouts expose load_mesh.geometry, newer ones expose load_mesh.mesh.
            ref = re.match(r"(\w+)\s*\.\s*(?:geometry|mesh)\b", expression)
            name = strings[int(load[1])] if load else imports.get(ref[1]) if ref else None
            if match["node"]:
                imports[match["node"]] = name
            elif not name or generated_import(file, name):
                line = code.count("\n", 0, match.start()) + 1
                refusals.append(f"{file}:{line}  repair_mesh on {name or 'unverified geometry'}")
    if refusals:
        raise SystemExit(
            "repair_mesh is for external inputs such as scans. Fix generated geometry at its source. "
            "For an import, repair the load_mesh output before modelling.\n" + "\n".join(refusals)
        )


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


def cli(checkout, *arguments, session, timeout=OUTPUT_TIMEOUT_SECONDS, heap_gib=None):
    """Run one ``ixdar-cli`` command in a checkout and read its JSON answer.

    :param checkout: the Ixdar checkout whose scene answers
    :param arguments: the command and its flags
    :param timeout: seconds before the call is abandoned
    :param heap_gib: the maximum heap of a JVM the command starts (``JAVA_TOOL_OPTIONS -Xmx``), or
        None for the JVM's default (a quarter of the machine's memory)
    :return: (parsed JSON or {}, the command's combined output)
    """
    environment = dict(os.environ, IXDAR_VERIFICATION=session)
    environment.pop("VIRTUAL_ENV", None)
    if heap_gib:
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


def verification_records(checkout, session):
    """Only records published by this invocation, including a scene still starting."""
    for record in (checkout / "tmp" / "automation").glob("*.json"):
        try:
            data = json.loads(record.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        if data.get("launcher") == "ixdar-cli:" + session:
            yield data


def stop_verification(checkout, session):
    if any(verification_records(checkout, session)):
        data, text = cli(checkout, "stop-scene", "--all", session=session, timeout=180)
        if not data.get("ok"):
            raise SystemExit(f"Could not stop verification in {checkout}: {text[-1000:]}")


def slot_path():
    """The scratch checkout of Ixdar's master the check runs scenes in."""
    return worktree.worktree_slot(worktree.CODE_ROOT / "Ixdar", SLOT)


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
        [*worktree.ticket_worktrees(branch), worktree.worktree_slot(ixdar, branch)] if branch else []
    )
    for candidate in candidates:
        if candidate and candidate.parent.parent.parent == ixdar and (candidate / "pom.xml").exists():
            return candidate, False
    return slot_path(), True


@contextmanager
def ixdar_cli_project(path, branch):
    """The Ixdar project whose ``ixdar-cli`` runs a launch entry of a worktree that is not Ixdar's.

    The CLI reads the entry from the working directory's launch.json. Use the same
    checkout for its session registry, CLI and build.

    :param path: a film worktree
    :param branch: its branch
    :return: a context yielding (the directory to pass as ``uv run --project``, the checkout the
        scene runs in and writes its ``tmp/logs`` to)
    """
    checkout, owned = scene_checkout(path, branch)
    with perf.BaselineLock(checkout):
        if owned:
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

    def __init__(self, checkout, owned, heap_gib=None, timeout=OUTPUT_TIMEOUT_SECONDS):
        self.checkout = checkout
        self.session = uuid.uuid4().hex
        self.log = None
        self.heap_gib = heap_gib
        self.timeout = timeout
        self.built = 0

    def alive(self):
        """Whether the scene's process still runs."""
        return any(
            perf.process_alive(record["pid"]) for record in verification_records(self.checkout, self.session)
        )

    def cause(self):
        """The line of the scene's log that says why it stopped (an ``OutOfMemoryError``), or ""."""
        log = self.log or self.checkout / "tmp" / "logs" / f"latest-{SCENE}.log"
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
        heap = f", heap {self.heap_gib} GiB" if self.heap_gib else ""
        print(
            f"== watertight: starting the {SCENE} scene in {self.checkout} (builds when the code moved{heap})"
        )
        support = subprocess.run(
            worktree.resolved(["uv", "run", "ixdar-cli", "stop-scene", "--help"]),
            cwd=self.checkout,
            capture_output=True,
            timeout=60,
        )
        if support.returncode:
            raise SystemExit(
                "Update the Ixdar checkout to support isolated verification before checking DSL files."
            )
        try:
            data, text = cli(
                self.checkout,
                "run-scene",
                "--scene",
                SCENE,
                "--keep-alive",
                session=self.session,
                timeout=SCENE_START_SECONDS,
                heap_gib=self.heap_gib,
            )
            if data.get("log"):
                self.log = Path(data["log"])
            if not data.get("ok") or not any(verification_records(self.checkout, self.session)):
                raise SystemExit(
                    f"the {SCENE} verification scene did not start in {self.checkout}:\n{text[-2000:]}"
                )
        except BaseException:
            self.__exit__()
            raise
        return self

    def __exit__(self, *_):
        stop_verification(self.checkout, self.session)

    def count(self, file, output):
        """Build one output of one DSL file and count its edges with ``mesh-topology``.

        :param file: the DSL file, absolute
        :param output: the Output to read
        :return: a Finding with the counts, ``failed`` when it could not be built or counted
        """
        finding = Finding(file, output, "failed")
        arguments = ["mesh-dsl", "--name", str(file), "--node", output.node]
        try:
            loaded, text = cli(self.checkout, *arguments, session=self.session, timeout=self.timeout)
        except subprocess.TimeoutExpired:
            stop_verification(self.checkout, self.session)
            finding.detail = f"timed out after {self.timeout}s building it; the scene was stopped"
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
            report, text = topology(self.checkout, self.session)
        except subprocess.TimeoutExpired:
            stop_verification(self.checkout, self.session)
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
        judge(finding)
        if not output.production:
            finding.status = "unjudged"
        return self.wind(finding)

    def wind(self, finding):
        """Name the nodes behind an output's inward or inconsistent winding, and what a mirror hides.

        The topology report already says whether the output has an inside-out shell or an
        unoriented edge, so a clean output with no mirror in the change costs nothing more. Else
        ``mesh-dsl-winding`` rebuilds the output keeping every intermediate and names each node
        whose output winds more shells inward than its inputs, and reruns each added mirror undone.

        :param finding: a Finding with its topology report
        :return: the same Finding, its ``winding`` filled when the audit ran
        """
        report, output = finding.report, finding.output
        if "inward_shell_count" not in report:
            finding.winding = {
                "unchecked": "the scene's Ixdar build reports no inward_shell_count (before TOOL-99)"
            }
            return finding
        if not (
            report["inward_shell_count"]
            or report.get("unoriented_edge_count")
            or report.get("folded_face_count")
            or output.mirror_lines
        ):
            return finding
        arguments = ["mesh-dsl-winding", "--name", str(finding.file), "--node", output.node]
        for line in output.mirror_lines:
            arguments += ["--mirror-lines", line]
        started = time.time()
        try:
            answer, text = cli(self.checkout, *arguments, session=self.session, timeout=self.timeout)
        except subprocess.TimeoutExpired:
            stop_verification(self.checkout, self.session)
            finding.winding = {"error": f"mesh-dsl-winding took over {self.timeout}s"}
            raise SceneLost(finding)
        if not answer.get("ok"):
            self.died(finding)
            answer = {"error": (answer.get("error") or text.strip()[-600:] or "no answer").strip()}
        answer.setdefault("inward_shells", report["inward_shell_count"])
        answer.setdefault("unoriented_edges", report.get("unoriented_edge_count", 0))
        answer["seconds"] = round(time.time() - started, 1)
        finding.winding = answer
        return finding


TOPOLOGY_CALL = (
    "import json; from ixdar_automation_cli.automation_client import AutomationClient; "
    "print(json.dumps(AutomationClient().request_json('/mesh/topology', {{'duplicate_tolerance': 0}}, timeout={wait})))"
)


def topology(checkout, session):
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
        env=dict(os.environ, IXDAR_VERIFICATION=session),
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


CALL_PREFIX = re.compile(r"^(?:in [^,]+, )+")
SHELLS_SHOWN = 4


def winding_origins(winding):
    """The audit's origin nodes, one entry per statement however many calls ran it, first first.

    :param winding: the ``mesh-dsl-winding`` answer
    :return: (statement as ``id = type (line N of file)``, calls, the first call's full location) in evaluation order
    """
    grouped = {}
    for origin in winding.get("origins", []):
        location = origin.get("location", origin.get("path", "?"))
        statement = CALL_PREFIX.sub("", location)
        if statement in grouped:
            grouped[statement][1] += 1
        else:
            grouped[statement] = [statement, 1, location]
    return [tuple(entry) for entry in grouped.values()]


def shell_fault(shell):
    """What is wrong with one shell of a ``mesh-topology`` report, or "" when nothing is.

    :param shell: one entry of the report's ``shells``
    :return: "wound inward", "normals against its winding", "N faces folded through itself" or ""
    """
    if shell.get("wound_inward"):
        return "wound inward"
    if shell.get("shaded_inward"):
        return "normals against its winding"
    if shell.get("folded_faces"):
        return f"{shell['folded_faces']} faces folded through itself"
    return ""


def winding_faults(finding):
    """The refusal lines of an output wound inward or inconsistently, or hiding that behind a mirror.

    No ``# open`` marker or ticket waiver exempts these: a node that winds faces inward is a bug in
    that node, and the DSL may not undo it (the user's rule: the DSL must not be able to produce
    output we do not want).

    :param finding: a Finding whose ``winding`` the audit filled, or empty
    :return: the lines, empty when the winding is sound or was not checked
    """
    winding, report = finding.winding, finding.report
    if not winding or "unchecked" in winding:
        return []
    where = f"{finding.file}:{finding.output.line} node {finding.output.node}"
    inward = int(report.get("inward_shell_count") or 0)
    unoriented = int(report.get("unoriented_edge_count") or 0)
    folded = int(report.get("folded_face_count") or 0)
    lines = []
    if inward or unoriented or folded:
        shells = [
            f"shell {index} ({shell_fault(shell)}, "
            f"{shell.get('faces')} faces, signed volume {shell.get('signed_volume', 0):.3g}, "
            f"from ({shell.get('min_x', 0):.3g}, {shell.get('min_y', 0):.3g}, {shell.get('min_z', 0):.3g}) "
            f"size ({shell.get('extent_x', 0):.3g}, {shell.get('extent_y', 0):.3g}, {shell.get('extent_z', 0):.3g}))"
            for index, shell in enumerate(report.get("shells", []))
            if shell_fault(shell)
        ]
        shown = "; ".join(shells[:SHELLS_SHOWN]) + (
            f"; +{len(shells) - SHELLS_SHOWN} more" if len(shells) > SHELLS_SHOWN else ""
        )
        origins = winding_origins(winding)
        if origins:
            statement, calls, location = origins[0]
            blame = f"the first node where the winding turned: {statement}" + (
                f", {calls} calls, the first {location}" if calls > 1 else ""
            )
            blame += "".join(f"; then {other} ({count} call(s))" for other, count, _ in origins[1:])
        else:
            blame = "no node was named: " + (winding.get("error") or "the audit found no node that added it")
        lines.append(
            f"REFUSED  {where}: {inward} shell(s) wound inward, {folded} face(s) folded through their own "
            f"shell"
            + (f" [{shown}]" if shown else "")
            + f", {unoriented} edge(s) wound inconsistently; {blame}. Fix that node: no node may emit "
            f"inward, folded or inconsistent faces. Never undo it in the DSL (a mirror or negative scale)"
        )
    for mirror in winding.get("mirrors", []):
        hidden = int(mirror.get("inward_shells_unmirrored", 0)) - inward
        if hidden > 0:
            lines.append(
                f"REFUSED  {where}: the mirror {mirror.get('location')} (scale {mirror.get('scale')}) only turns "
                f"{hidden} inward shell(s) outward; remove it and fix the node that winds them "
                f"(`ixdar-cli mesh-dsl-winding` names it), never the DSL"
            )
    return lines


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


def count_all(work, checkout, owned, timeout=OUTPUT_TIMEOUT_SECONDS):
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
    :param timeout: seconds one output may take to build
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
                    scene = Scene(checkout, owned, heap_gib=SCENE_HEAP_GIB, timeout=timeout).__enter__()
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


TRANSFORM_START = re.compile(r"^\s*[A-Za-z_]\w*\s*=\s*(?:[\w]+\.)*transform_geometry\s*\(")
SCALE_ARGUMENT = re.compile(r"\bscale\s*=\s*(<[^>]*>|[^,)]+)")


def mirror_candidates(file, added):
    """The ``transform_geometry`` statements among a file's added lines whose scale may mirror.

    A literal scale with no minus sign cannot mirror and is passed over; any other scale (a minus
    sign, a parameter, a node's vector) is a candidate, and ``mesh-dsl-winding`` decides from the
    value the run resolved.

    :param file: the DSL file
    :param added: its added 1-based line numbers, or None when the whole file is new
    :return: the 1-based start lines of the candidate statements
    """
    lines = file.read_text(encoding="utf-8", errors="replace").splitlines()
    found = []
    for index, line in enumerate(lines):
        code, _ = split_comment(line)
        if not TRANSFORM_START.match(code) or (added is not None and index + 1 not in added):
            continue
        text, depth, scan = "", 0, index
        while scan < len(lines):
            part, _ = split_comment(lines[scan])
            text += part
            depth += part.count("(") - part.count(")")
            scan += 1
            if depth <= 0:
                break
        scale = SCALE_ARGUMENT.search(text)
        if scale and (not scale.group(1).startswith("<") or "-" in scale.group(1)):
            found.append(index + 1)
    return found


def added_lines(root, file):
    """The lines a worktree's proposal adds to a file.

    :param root: the worktree
    :param file: a file inside it
    :return: 1-based line numbers, or None when the file is untracked (all of it is new)
    """
    tracked = subprocess.run(
        ["git", "-C", str(root), "ls-files", "--error-unmatch", str(file)], capture_output=True, text=True
    )
    if tracked.returncode != 0:
        return None
    diff = subprocess.run(
        ["git", "-C", str(root), "diff", "-U0", worktree.proposal_start(root), "--", str(file)],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
    ).stdout
    added = set()
    for hunk in re.finditer(r"^@@ -\S+ \+(\d+)(?:,(\d+))? @@", diff, re.MULTILINE):
        start, count = int(hunk.group(1)), int(hunk.group(2) or 1)
        added.update(range(start, start + count))
    return added


def change_mirrors(roots_and_files):
    """Every possibly mirroring transform a change adds, by file.

    :param roots_and_files: (worktree, DSL file) pairs of the change
    :return: {file: [start line, ...]} for the files that add one
    """
    found = {}
    for root, file in roots_and_files:
        lines = mirror_candidates(file, added_lines(root, file))
        if lines:
            found[file] = lines
    return found


def spelled_from(file, root_file):
    """A file as the DSL runtime names an included file: from the root DSL's folder, forward slashes."""
    try:
        return file.relative_to(root_file.parent).as_posix()
    except ValueError:
        return file.as_posix()


def check_files(files, scene_host, mirrors=None, unjudged=(), timeout=OUTPUT_TIMEOUT_SECONDS):
    """Count every output of the given DSL files and return the findings.

    :param files: absolute ``.dsl`` paths
    :param scene_host: (checkout, owned) from ``scene_checkout``
    :param mirrors: {file: [line, ...]} of possibly mirroring transforms the change adds, which every
        output is audited against (``change_mirrors``)
    :param unjudged: files whose winding is checked but whose closure is not (not production)
    :param timeout: seconds one output may take to build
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
            output.production = file not in unjudged
            output.mirror_lines = tuple(
                f"{spelled_from(changed, file)}:{line}"
                for changed, lines in (mirrors or {}).items()
                for line in lines
            )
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
            return count_all(work, checkout, owned, timeout)


def changed_production_files(path, branch):
    """The production DSLs a ticket's change adds or edits, in every cromwell_movie worktree it has.

    :param path: the worktree ``wt done`` runs in
    :param branch: its branch, naming the ticket's other worktrees
    :return: absolute paths of existing ``.dsl`` files, sorted
    """
    return sorted(
        file
        for root, file in changed_dsl_files(path, branch)
        if worktree.main_checkout_of(root).name == PRODUCTION_REPO
        and is_production(file.relative_to(root.resolve()).as_posix())
    )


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
    wound = sum(1 for finding in findings if winding_faults(finding))
    unchecked = sum(1 for finding in findings if "unchecked" in finding.winding)
    audited = [finding.winding["seconds"] for finding in findings if "seconds" in finding.winding]
    lines.append(
        f"== winding: {wound} output(s) wound inward, folded or hiding it behind a mirror"
        + (f", {len(audited)} audited in {sum(audited):.1f}s" if audited else "")
        + (f"; {unchecked} not checked (the scene's Ixdar predates TOOL-99)" if unchecked else "")
    )
    return "\n".join(lines), refused


def require_watertight(path, branch):
    """The ``wt done`` gate: every output of every production DSL the ticket changes is closed or marked open.

    :param path: the worktree directory
    :param branch: its branch
    :return: the Findings, each carrying the ``mesh-topology`` report the acceptance sheet reads
    """
    changed = changed_dsl_files(path, branch)
    files = changed_production_files(path, branch)
    bundled = [file for _, file in changed if is_bundled(file)]
    if not files and not bundled:
        print(
            f"== watertight: no .dsl under {PRODUCTION_REPO}/{'|'.join(PRODUCTION_ROOTS)} or Ixdar's "
            f"{BUNDLED_ROOT} in the change, nothing to count"
        )
        return []
    require_imported_repairs(files + bundled)
    waiver = ((worktree.ticket_for(branch) or {}).get("not-watertight") or "").strip()
    if waiver:
        print(
            f"== watertight: closure not judged for {len(files)} production DSL(s): the user marked this "
            f"ticket not watertight: {waiver}. Their winding is still checked: nothing waives that"
        )
    print(
        f"== watertight: {len(files)} production and {len(bundled)} bundled DSL(s) in the change; counting "
        f"each output with mesh-topology, closure for production, winding for all"
    )
    mirrors = change_mirrors(changed)
    for file, lines in mirrors.items():
        print(f"== winding: {file} adds a transform that may mirror on line(s) {', '.join(map(str, lines))}")
    unjudged = set(bundled) | (set(files) if waiver else set())
    findings = check_files(files + bundled, scene_checkout(path, branch), mirrors, unjudged)
    text, refused = summary(findings)
    print(text)
    if refused:
        listing = "\n".join(f"  {finding.describe()}" for finding in refused)
        raise SystemExit(
            f"{len(refused)} output(s) are not watertight or not wound outward; nothing marked.\n{listing}\n"
            f"A film asset is a closed solid. Close the holes (`ixdar-cli mesh-holes` lists them), or, "
            f"for an output that is a sheet by design (cloth, a hair card, a flag), mark its line "
            f"`# open: <reason>` in the DSL. A shell wound inward or a face folded through its shell is "
            f"never exempt: fix the node named, not the DSL."
        )
    return findings


BUNDLED_ROOT = "ixdar-app/src/main/resources/dsl"


def is_bundled(file):
    """Whether a file is one of Ixdar's bundled DSLs, in a checkout or worktree of Ixdar."""
    return file.suffix == ".dsl" and BUNDLED_ROOT in file.as_posix()


def changed_dsl_files(path, branch):
    """Every ``.dsl`` a ticket's change adds or edits, in each of its worktrees, with the worktree.

    :param path: the worktree ``wt done`` runs in
    :param branch: its branch, naming the ticket's other worktrees
    :return: (worktree, absolute file) pairs, sorted
    """
    roots = [path] + [other for other in worktree.ticket_worktrees(branch) if other != path]
    found = set()
    for root in roots:
        result = subprocess.run(
            ["git", "-C", str(root), "status", "--porcelain", "-z", "--untracked-files=all"],
            capture_output=True,
            text=True,
            encoding="utf-8",
        )
        skip_next = False
        for entry in result.stdout.split("\0"):
            if skip_next:
                skip_next = False
                continue
            if len(entry) < 4:
                continue
            status, name = entry[:2], entry[3:]
            skip_next = "R" in status or "C" in status
            if "D" in status.replace(" ", "") or not name.endswith(".dsl") or name.startswith("tmp/"):
                continue
            if (root / name).is_file():
                found.add((root, (root / name).resolve()))
    return sorted(found)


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
        f"{len(files)} DSL(s) (production, and bundled ones whose closure is not judged), {len(findings)} output(s): "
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
    return "\n".join(lines + winding_report(findings))


def winding_report(findings):
    """The sweep report's winding sections: each output wound inward, and the nodes to ticket.

    :param findings: the Findings of the run
    :return: Markdown lines
    """
    wound = [finding for finding in findings if winding_faults(finding)]
    lines = ["## Wound inward or inconsistently (to ticket)", ""]
    if wound:
        lines += [
            "| file | line | output | inward shells | folded faces | inconsistent edges | first node where the winding turned |",
            "| --- | --- | --- | --- | --- | --- | --- |",
        ]
        for finding in wound:
            origins = winding_origins(finding.winding)
            first = (
                f"`{origins[0][0]}`" + (f" ({origins[0][1]} calls)" if origins[0][1] > 1 else "")
                if origins
                else finding.winding.get("error", "none named")
            )
            lines.append(
                f"| `{finding.file}` | {finding.output.line} | `{finding.output.node}` | "
                f"{finding.report.get('inward_shell_count', 0)} | {finding.report.get('folded_face_count', 0)} | "
                f"{finding.report.get('unoriented_edge_count', 0)} | {first} |"
            )
    else:
        lines.append("none")
    nodes = {}
    for finding in wound:
        for statement, calls, _ in winding_origins(finding.winding):
            node_type = statement.split(" = ", 1)[-1].split(" (", 1)[0]
            nodes.setdefault(node_type, []).append(
                f"`{statement}` in `{finding.file.name}` ({calls} call(s))"
            )
    lines += ["", "## Nodes that wind inward (one bug ticket each)", ""]
    lines += [f"- **{node}**: " + "; ".join(where) for node, where in sorted(nodes.items())] or ["none"]
    unchecked = [finding for finding in findings if "unchecked" in finding.winding]
    if unchecked:
        lines += ["", f"{len(unchecked)} output(s) not checked: {unchecked[0].winding['unchecked']}"]
    return lines + [""]


def all_bundled_files(checkout):
    """Every bundled DSL of an Ixdar checkout that has an output (library and group files have none).

    :param checkout: the Ixdar checkout or worktree
    :return: absolute paths, sorted
    """
    return sorted(file.resolve() for file in (checkout / BUNDLED_ROOT).rglob("*.dsl"))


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
