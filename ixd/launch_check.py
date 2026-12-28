"""The launch gate of ``wt done``: the ticket's launch entry must run the thing the ticket changed.

A launch entry that exists, exits 0 and leaves an image somewhere under ``tmp/`` proves nothing
about the change: MESH-125's opened ring-tool's default mesh and MESH-127's opened a scene that
ignores ``-Dixdar.model``. This gate decides from the run itself, deterministically:

* Java: every method of the diff's ``src/main/java`` lines is probed by ``ChangedMethodProbe``
  (an agent ``ixdar-cli launch --probe-changes`` attaches; it instruments only those methods, one
  call at each entry) and each must be entered by the launch run, or be named by a definition of
  done line ``Launch does not run <Class.method>: <reason>`` (``<Class>`` alone covers the class).
  Code under ``ixdar/automation/`` (the routes ixdar-cli drives) is excused by itself; the engine
  code a route calls is not. For entries declaring ixdInteraction, a keyboard shortcut must
  activate the named tool and newly enter the specified changed method. Remaining methods
  stay visible in the report without requiring interaction coverage at startup.
* A diff with no changed method (DSL, assets) must have the entry open a ``.dsl`` the change adds
  or edits, in any of the ticket's worktrees, or one importing such a file.
* An entry that sets ``-Dixdar.model`` must run a scene that loads it: the scene's ``health``
  reports the model file it loaded, and an empty or different one refuses.
* The screenshot is the launch run's own ``tmp/<branch>-launch.png``, written by this run.

The verdict is written to ``tmp/<branch>-launch-check.txt``, which the review page shows beside
that screenshot.
"""

import json
import os
import re
import subprocess
import time
import uuid
from contextlib import nullcontext
from pathlib import Path

from . import film_contract, perf, reuse, watertight, worktree

JAVA_SOURCE = re.compile(r"^(?P<module>(?:.+/)?)src/main/java/(?P<source>.+\.java)$")
ACCEPTED = re.compile(r"launch does not run\s+(?P<name>[\w.$<>]+)\s*:\s*(?P<reason>\S.*)", re.IGNORECASE)
DSL_IMPORT = re.compile(
    r"^\s*(?:from\s+(?P<from>[\w.]+)\s+import\b|import\s+(?P<import>[\w.]+))", re.MULTILINE
)
SCENE_ANNOTATION = re.compile(r'@SceneAnnotation\(\s*id\s*=\s*"(?P<id>[^"]+)"')
CLASS_DECLARATION = re.compile(r"\bclass\s+(?P<name>\w+)(?:<[^>{]*>)?\s+extends\s+(?P<parent>\w+)")
MODEL_SCENE = "ModelScene"
# Routes and the rest of Ixdar's automation package run only when ixdar-cli calls them.
AUTOMATION_PACKAGE = "ixdar/automation/"
DSL_ROOT = "src/main/resources/dsl"
ENTRY_KEYS = ("name", "args", "vmArgs", "cwd", "ixdInteraction")
ENTRY_JSON = "entry-json: "
LAMBDA = re.compile(r"^lambda\$(?P<method>[^$]+)\$\d+$")
# javac names a lambda in a constructor or a static initializer after these words.
LAMBDA_HOSTS = {"new": "<init>", "static": "<clinit>"}


def changed_java_lines(path, base):
    """The changed line numbers of each ``src/main/java`` file of the worktree's diff.

    Added and modified lines count; a deletion counts as the lines on either side of it.

    :param path: the worktree directory
    :param base: the branch or commit the change is read against
    :return: ``{(module dir, package path of the source): sorted lines}``
    """
    _, diff = worktree.change_diff(path, base)
    lines = {}
    for header, hunks in worktree.sections_of(diff):
        target = next((line[6:] for line in header if line.startswith("+++ b/")), None)
        found = JAVA_SOURCE.match(target or "")
        if not found:
            continue
        touched = set()
        for hunk in hunks:
            start = worktree.HUNK_HEADER.match(hunk[0])
            first, count = int(start.group(3)), int(start.group(4) or 1)
            touched |= set(range(first, first + count)) if count else {first, first + 1}
        if touched:
            lines[(found.group("module").rstrip("/"), found.group("source"))] = sorted(touched)
    return lines


def accepted_methods(ticket):
    """The methods the definition of done lets the launch skip, with the reasons.

    :param ticket: the ticket record
    :return: ``{name: reason}``, names as written (``Class.method`` or ``Class``)
    """
    found = ACCEPTED.finditer(ticket.get("definition-of-done", "") or "")
    return {match.group("name"): match.group("reason").strip() for match in found}


def method_label(class_name, method):
    """A probed method as a reader names it: ``Simple.method``, a lambda by its enclosing method.

    :param class_name: binary class name, ``ixdar.a.Outer$Inner``
    :param method: the JVM method name
    :return: such as ``RidgeCurveExport.export`` or ``Outer$Inner.run (lambda)``
    """
    simple = class_name.rsplit(".", 1)[-1]
    lambda_match = LAMBDA.match(method)
    if not lambda_match:
        return f"{simple}.{method}"
    enclosing = lambda_match.group("method")
    return f"{simple}.{LAMBDA_HOSTS.get(enclosing, enclosing)} (lambda)"


def line_ranges(numbers):
    """Line numbers as ranges: ``3 4 5 9`` reads ``3-5, 9``.

    :param numbers: space-separated line numbers, ascending
    """
    ranges = []
    for number in map(int, numbers.split()):
        if ranges and number == ranges[-1][1] + 1:
            ranges[-1][1] = number
        else:
            ranges.append([number, number])
    return ", ".join(f"{low}-{high}" if high > low else str(low) for low, high in ranges)


def read_probe_report(report):
    """The probed methods of a run and the ones it entered.

    :param report: the report ``ChangedMethodProbe`` wrote
    :return: (methods as dicts, entered probe ids, unclaimed rows, instrumentation errors); a method
        whose class loaded before the probe could watch it (the probe's own) is marked ``preloaded``
    """
    methods, entered, unclaimed, errors, preloaded = [], set(), [], [], set()
    for row in report.read_text(encoding="utf-8").splitlines():
        fields = row.split("\t")
        if fields[0] == "method" and len(fields) >= 8:
            methods.append(
                {
                    "id": int(fields[1]),
                    "class": fields[2],
                    "method": fields[3],
                    "first": int(fields[4]),
                    "last": int(fields[5]),
                    "source": fields[6],
                    "lines": fields[7],
                }
            )
        elif fields[0] == "entered":
            entered.add(int(fields[1]))
        elif fields[0] == "preloaded":
            preloaded.add(int(fields[1]))
        elif fields[0] == "unclaimed":
            unclaimed.append(fields[1:])
        elif fields[0] == "error":
            errors.append("\t".join(fields[1:]))
    for method in methods:
        method["preloaded"] = method["id"] in preloaded
    return methods, entered, unclaimed, errors


def entry_model(entry, path):
    """The ``-Dixdar.model`` value of an entry, its workspace variable expanded, or None.

    :param entry: the launch configuration
    :param path: the worktree its launch.json sits in
    """
    found = film_contract.MODEL_PROPERTY.search(str(entry.get("vmArgs", "")))
    return found.group(1).replace(film_contract.WORKSPACE_VARIABLE, str(path)) if found else None


def same_file(first, second, cwd):
    """Whether two model paths name one file (relative ones read from ``cwd``), or one catalog name."""
    one, other = Path(cwd, first), Path(cwd, second)
    if one.exists() and other.exists():
        return os.path.samefile(one, other)
    return Path(first).stem == Path(second).stem


def scene_catalog(path):
    """Every scene id of a checkout, with whether its scene reads ``-Dixdar.model``.

    A scene reads the model when its class is ``ModelScene`` or extends it, read from the sources:
    ``ModelScene.resolveInitialModel`` is the one reader of the property.

    :param path: an Ixdar checkout or worktree
    :return: ``{scene id: (class name, reads the model)}``
    """
    parents, scenes = {}, {}
    for source in path.glob("*/src/main/java/**/*.java"):
        text = source.read_text(encoding="utf-8", errors="replace")
        declared = CLASS_DECLARATION.search(text)
        if declared:
            parents[declared.group("name")] = declared.group("parent")
        annotated = SCENE_ANNOTATION.search(text)
        if annotated:
            scenes[annotated.group("id")] = source.stem
    catalog = {}
    for scene_id, name in scenes.items():
        chain, current = [], name
        while current and current not in chain:
            chain.append(current)
            current = parents.get(current)
        catalog[scene_id] = (name, MODEL_SCENE in chain)
    return catalog


def dsl_closure(dsl, roots):
    """A ``.dsl`` file and every file its ``import`` and ``from ... import`` lines reach.

    :param dsl: the file the entry opens
    :param roots: directories a module name such as ``lib.cloth`` is looked up under
    :return: resolved paths
    """
    seen, pending = set(), [dsl.resolve()]
    while pending:
        current = pending.pop()
        if current in seen or not current.is_file():
            continue
        seen.add(current)
        text = current.read_text(encoding="utf-8", errors="replace")
        for match in DSL_IMPORT.finditer(text):
            module = (match.group("from") or match.group("import")).replace(".", "/") + ".dsl"
            for root in (current.parent, *roots):
                if (root / module).is_file():
                    pending.append((root / module).resolve())
                    break
    return seen


def require_dsl_from_change(entry, path, places):
    """Refuse a launch that opens no ``.dsl`` the change adds or edits, directly or by import.

    :param entry: the launch configuration
    :param path: the worktree its launch.json sits in
    :param places: every worktree of the ticket
    :return: the verdict line
    """
    changed = {dsl.resolve() for place in places for dsl in reuse.changed_dsl_files(place)}
    opened = film_contract.model_file(entry, path)
    if not changed:
        return "no changed method and no changed .dsl: nothing in the diff a launch can run"
    if opened is None or not opened.is_file():
        raise SystemExit(
            f"the diff changes no Java method and {len(changed)} .dsl file(s), and the entry "
            f"{entry.get('name')!r} opens {opened or 'no .dsl'}; nothing marked. Point it at the "
            f"changed DSL: ixd wt launch-add <ticket> --scene <id> --property ixdar.model=<file>, one of\n"
            + "\n".join(f"  {dsl}" for dsl in sorted(changed))
        )
    roots = [place / module / DSL_ROOT for place in places for module in ("ixdar-app", "ixdar-engine", "")]
    reached = dsl_closure(opened, [root for root in roots if root.is_dir()])
    if not reached & changed:
        raise SystemExit(
            f"the entry {entry.get('name')!r} opens {opened}, which neither is nor imports a .dsl "
            f"the change adds or edits; nothing marked. Changed DSLs:\n"
            + "\n".join(f"  {dsl}" for dsl in sorted(changed))
        )
    return f"the entry opens {opened.name}, which is or imports a .dsl the change edits"


def require_model_loaded(entry, path, payload):
    """Refuse an entry whose ``-Dixdar.model`` the scene did not load.

    :param entry: the launch configuration
    :param path: the worktree its launch.json sits in
    :param payload: the ``ixdar-cli launch`` result, whose ``modelPath`` the scene reported
    :return: the verdict line, or None when the entry sets no model
    """
    wanted = entry_model(entry, path)
    if wanted is None:
        return None
    loaded = payload.get("modelPath", "")
    scene = entry.get("args")
    if not loaded:
        raise SystemExit(
            f"the entry {entry.get('name')!r} sets -Dixdar.model={wanted}, and scene {scene} loaded no model "
            f"file: it ignores ixdar.model (it is no ModelScene), so F5 never shows that model; "
            f"nothing marked. Use a scene that loads it, such as mesh-viewer."
        )
    cwd = str(entry.get("cwd", "")).replace(film_contract.WORKSPACE_VARIABLE, str(path)) or str(path)
    if not same_file(wanted, loaded, cwd):
        raise SystemExit(
            f"the entry {entry.get('name')!r} sets -Dixdar.model={wanted}, and scene {scene} loaded "
            f"{loaded} instead; nothing marked."
        )
    return f"scene {scene} loaded the entry's model {loaded}"


def interaction_for(entry):
    """An opt-in shortcut, tool name and fully qualified changed method on the F5 entry."""
    if "ixdInteraction" not in entry:
        return None
    action = entry["ixdInteraction"]
    if not isinstance(action, dict) or not all(
        isinstance(action.get(field), str) and action[field].strip() for field in ("key", "tool", "method")
    ):
        raise SystemExit("ixdInteraction requires --key, --tool and --method together")
    return action


def judge_interaction(action, observed, methods, entered):
    """Require both an actual tool switch and a changed feature method first entered by that key."""
    key, tool, target = action["key"], action["tool"], action["method"]
    if not observed or observed.get("key") != key:
        raise SystemExit(f"no observed shortcut {key} for {tool}; check the entry and update ixdar-cli")
    startup = set(observed["startup"])
    during = set(observed["during"])
    before, after = observed["before"], observed["after"]
    detail = (
        f"action: {key} in {observed['sceneClass']}, active tool {before!r} -> {after!r}, "
        f"consumed={observed['consumed']}; expected {tool!r} and {target}\n"
        f"coverage: {len(startup)} method(s) before input, {len(during)} newly entered during the shortcut"
    )
    if not observed["consumed"] or before == after or after != tool:
        raise SystemExit(f"{detail}\nshortcut did not switch to {tool}; check the key, scene and model")
    newly_entered = (during & entered) - startup
    if not any(
        m["id"] in newly_entered
        and not m["source"].startswith(AUTOMATION_PACKAGE)
        and not m["preloaded"]
        and f"{m['class']}.{m['method']}" == target
        for m in methods
    ):
        raise SystemExit(
            f"{detail}\nshortcut did not newly enter changed method {target}; check the feature path"
        )
    return detail


def judge_probe(report, ticket, entry, observed=None):
    """Check the declared shortcut or require complete unexcused method coverage.

    :param report: the probe report of the run
    :param ticket: the ticket record
    :param entry: the launch configuration, named in the refusal
    :param observed: tool state and probe snapshots around the shortcut
    :return: verdict lines
    """
    methods, entered, unclaimed, errors = read_probe_report(report)
    if errors:
        raise SystemExit(
            "the changed-method probe could not instrument a class; nothing marked.\n"
            + "\n".join(f"  {error}" for error in errors[:10])
        )
    accepted = accepted_methods(ticket)
    run, excused, missing = [], [], []
    for method in methods:
        label = method_label(method["class"], method["method"])
        where = f"{method['source']}:{method['first']}"
        simple = label.split(".", 1)[0].split("$", 1)[0]
        reason = accepted.get(label.removesuffix(" (lambda)")) or accepted.get(simple)
        if method["source"].startswith(AUTOMATION_PACKAGE) and method["id"] not in entered:
            reason = "automation code: only ixdar-cli calls it, F5 never does"
        if method["preloaded"] and method["id"] not in entered:
            reason = "its class loaded before the probe could watch it (the probe's own code)"
        if method["id"] in entered:
            run.append(f"  ran      {label}  {where}")
        elif reason:
            excused.append(f"  excused  {label}  {where}: {reason}")
        else:
            missing.append(f"  not run  {label}  {where} (changed lines {line_ranges(method['lines'])})")
    lines = [
        f"probe: {len(methods)} changed method(s), {len(run)} entered by the launch run, "
        f"{len(excused)} excused (automation code, the probe's own, or the definition of done), "
        f"{len(missing)} not run"
    ]
    lines += run + excused + missing
    outside = sum(len(numbers.split()) for _, numbers in unclaimed)
    if outside:
        lines.append(
            f"  {outside} changed line(s) in {len(unclaimed)} file(s) sit in no method (imports, fields, comments)"
        )
    action = interaction_for(entry)
    if action:
        try:
            lines.insert(0, judge_interaction(action, observed, methods, entered))
        except SystemExit as error:
            raise SystemExit("\n".join([str(error), *lines])) from error
    elif missing:
        ticket_id = ticket.get("id", "<ID>")
        raise SystemExit(
            "\n".join(lines)
            + f"\nthe launch entry {entry.get('name')!r} never runs {len(missing)} method(s) "
            f"the change edits, so F5 does not show the change; nothing marked. Open a model that "
            f"exercises them (ixd wt launch-add {ticket_id.lower()} --scene <id> --property "
            f"ixdar.model=<the .dsl>), or, for code no scene can run (a CLI route, a test helper), "
            f"say why in the DoD: generate_board.py update {ticket_id} --append-definition-of-done "
            f'"Launch does not run <Class.method>: <reason>"'
        )
    return lines


def write_probe_request(path, changes, request, report):
    """Write the request ``ChangedMethodProbe.premain`` reads.

    :param path: the worktree directory
    :param changes: ``changed_java_lines`` of the worktree
    :param request: the request file
    :param report: the report file the probe writes
    """
    modules = sorted({module for module, _ in changes})
    rows = [f"report\t{report}"]
    rows += [
        f"classes\t{path / module / 'target' / 'classes' if module else path / 'target' / 'classes'}"
        for module in modules
    ]
    rows += [f"change\t{source}\t{' '.join(map(str, lines))}" for (_, source), lines in changes.items()]
    request.write_text("\n".join(rows) + "\n", encoding="utf-8")


def launch_payload(stdout):
    """The JSON object ``ixdar-cli launch`` printed, past any build output before it."""
    start = stdout.find("\n{")
    text = stdout if stdout.startswith("{") else stdout[start + 1 :] if start >= 0 else ""
    try:
        return json.loads(text)
    except json.JSONDecodeError:
        return {}


def check(path, branch, entry, ticket, base, places, project=None):
    """Run the entry once headless with the probe, and refuse unless it shows the change.

    :param path: the worktree directory
    :param branch: its branch, naming ``tmp/<branch>-launch.png`` and the other tmp files
    :param entry: the launch configuration to run
    :param ticket: the ticket record, for its definition of done
    :param base: the branch or commit the change is read against
    :param places: every worktree of the ticket, where changed DSLs may sit
    :param project: the Ixdar project whose ``ixdar-cli`` runs the entry, for a worktree that is
        not Ixdar's (``watertight.ixdar_cli_project``); None runs the worktree's own
    :return: the verdict lines, also written to ``tmp/<branch>-launch-check.txt``
    """
    tmp = path / "tmp"
    tmp.mkdir(parents=True, exist_ok=True)
    shot, verdict_file = tmp / f"{branch}-launch.png", tmp / f"{branch}-launch-check.txt"
    request, report = tmp / f"{branch}-probe-request.txt", tmp / f"{branch}-probe.tsv"
    for stale in (shot, verdict_file, report):
        stale.unlink(missing_ok=True)
    changes = changed_java_lines(path, base)
    try:
        action = interaction_for(entry)
    except SystemExit as refusal:
        write_verdict(verdict_file, "REFUSED", entry, [str(refusal)])
        raise
    runner = ["uv", "run", *(["--project", str(project)] if project else []), "ixdar-cli"]
    command = [*runner, "launch", str(entry.get("name")), "--screenshot", str(shot)]
    if changes:
        write_probe_request(path, changes, request, report)
        command += ["--probe-changes", str(request)]
    started = time.time()
    print(f"== launch run: {' '.join(command)}", flush=True)
    with perf.BaselineLock(path) if project is None else nullcontext():
        session = uuid.uuid4().hex
        try:
            result = subprocess.run(
                worktree.resolved(command),
                cwd=path,
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                env={
                    **{key: value for key, value in os.environ.items() if key != "VIRTUAL_ENV"},
                    "IXDAR_VERIFICATION": session,
                },
            )
        finally:
            watertight.stop_verification(project or path, session)
    seconds = time.time() - started
    payload = launch_payload(result.stdout)
    lines = [f"entry: {entry.get('name')} (scene {entry.get('args')}); launch run {seconds:.1f} s"]
    try:
        if result.returncode != 0 or not payload.get("ok"):
            output = (payload.get("error") or result.stderr or result.stdout).strip()
            raise SystemExit(f"launch run failed; nothing marked.\n{output[-3000:]}")
        model = require_model_loaded(entry, path, payload)
        lines += (
            [model]
            if model
            else [f"the entry sets no ixdar.model: scene {entry.get('args')} shows its default"]
        )
        if changes and not report.is_file():
            raise SystemExit(
                f"the changed-method probe wrote no report to {report}; nothing marked. Sync onto master "
                f"(ixdar-cli launch --probe-changes and ixdar.automation.ChangedMethodProbe come from TOOL-86)."
            )
        if not shot.is_file() or shot.stat().st_mtime < started:
            raise SystemExit(f"the launch run wrote no screenshot to {shot}; nothing marked.")
        lines.append(f"screenshot: {shot.relative_to(path)}, written by this run")
        if changes and (action or read_probe_report(report)[0]):
            if action and any(reuse.changed_dsl_files(place) for place in places):
                lines.append(require_dsl_from_change(entry, path, places))
            lines += judge_probe(report, ticket, entry, payload.get("interaction"))
        elif action:
            raise SystemExit("interactive verification needs a changed Java feature method")
        else:
            lines.append(require_dsl_from_change(entry, path, places))
    except SystemExit as refusal:
        write_verdict(verdict_file, "REFUSED", entry, lines + [str(refusal)])
        raise SystemExit("\n".join(lines) + f"\n{refusal}")
    write_verdict(verdict_file, "PASSED", entry, lines)
    return lines


def write_verdict(verdict_file, outcome, entry, lines):
    """Write the gate's verdict for the review page: the outcome, the entry as judged, the lines.

    :param verdict_file: ``tmp/<branch>-launch-check.txt``
    :param outcome: ``PASSED`` or ``REFUSED``
    :param entry: the launch configuration, recorded so the page can tell when it changed since
    :param lines: what the gate found
    """
    judged = json.dumps({key: entry.get(key) for key in ENTRY_KEYS})
    verdict_file.write_text(f"{outcome}\n{ENTRY_JSON}{judged}\n" + "\n".join(lines) + "\n", encoding="utf-8")


def read_verdict(path, branch):
    """The last verdict of the gate in a worktree, or None.

    :param path: the worktree directory
    :param branch: its branch
    :return: (outcome, the entry as judged, the remaining text)
    """
    verdict_file = path / "tmp" / f"{branch}-launch-check.txt"
    if not verdict_file.is_file():
        return None
    outcome, judged, *rest = verdict_file.read_text(encoding="utf-8").splitlines() + ["", ""]
    try:
        entry = json.loads(judged.removeprefix(ENTRY_JSON))
    except json.JSONDecodeError:
        entry = {}
    return outcome, entry, "\n".join(rest).strip()


def same_entry(judged, entry):
    """Whether a launch configuration is the one a verdict judged."""
    return all(judged.get(key) == entry.get(key) for key in ENTRY_KEYS)


def ticket_entry(ticket_id):
    """The worktree and launch entry the review page's "Open in Ixdar" runs, or None.

    The first entry named ``<ID>: ...`` in the ticket's worktrees of every repository, Ixdar's
    first.

    :param ticket_id: the ticket id
    :return: (worktree, launch configuration)
    """
    for place in sorted(
        {
            slot.resolve()
            for folder in worktree.WORKTREE_DIRS
            for slot in worktree.CODE_ROOT.glob(f"*/{folder.as_posix()}/{ticket_id.lower()}")
        }
    ):
        if not (place / ".vscode" / "launch.json").is_file():
            continue
        try:
            entry = worktree.entry_for_ticket(place, ticket_id)
        except SystemExit:
            continue
        if entry:
            return place, entry
    return None


def entry_state(place, entry, ticket_id):
    """Whether the ticket's entry can be opened in Ixdar and whether ``wt done``'s check passed it.

    :param place: the worktree holding the entry
    :param entry: the launch configuration
    :param ticket_id: the ticket id, naming the verdict file
    :return: (whether ``ixdar-cli launch`` can run it, whether a check PASSED it as it stands, the
        state in words)
    """
    if not entry.get("mainClass"):
        kind = entry.get("type") or "non-java"
        return (
            False,
            False,
            f"a {kind} entry with no mainClass, not an Ixdar scene: ixdar-cli launch cannot run it",
        )
    verdict = read_verdict(place, ticket_id.lower())
    if verdict is None:
        return True, False, "not yet through wt done's launch check"
    if not same_entry(verdict[1], entry):
        return True, False, f"changed since wt done's launch check ({verdict[0]})"
    return True, verdict[0] == "PASSED", f"wt done's launch check: {verdict[0]}"
