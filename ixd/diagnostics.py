"""Find the debugging scaffolding a worktree's diff adds, so it never lands by accident.

Agents chasing a bug add log lines, public counters, ``describe``/``dump`` helpers, sample limits
and throwaway ``*Probe.java`` classes, and then leave them in the change they hand over. Each one
found here must either be stripped or be named in the ticket's definition of done, which makes
keeping it a decision the user sees instead of an accident.

Only added lines of ``.java`` files count: a line the diff removes or leaves alone is master's
business, not this change's. Images, videos and meshes the change adds outside ``tmp/`` are
found the same way (:func:`added_media`) and land only when the definition of done names their path.
"""

import os
import re
import subprocess
import tempfile
from dataclasses import dataclass
from pathlib import Path

from .worktree import proposal_start

LOG_CALL = re.compile(r"\bPlatforms\.(?:get\(\)\.)?log\(|\bSystem\.(?:out|err)\.print|\.printStackTrace\(")
STRING_LITERAL = re.compile(r'"((?:[^"\\]|\\.)*)"')
COUNTER_FIELD = re.compile(r"^\s*public\s+(?:int|long|float|double)\s+(\w*(?:Count|Ulps|Gap)|worst\w+)\s*;")
DESCRIBE_METHOD = re.compile(r"\b(?:String|void)\s+((?:describe|dump)\w*)\s*\(")
SAMPLE_LIMIT = re.compile(r"\b(\w*SAMPLE_LIMIT\w*)\s*=")
PROBE_FILE = re.compile(r"(?:^|/)test/benchmark/(\w*Probe)\.java$")
HUNK_HEADER = re.compile(r"^@@ -\d+(?:,\d+)? \+(\d+)(?:,\d+)? @@")
MEDIA_EXTENSIONS = (".png", ".jpg", ".jpeg", ".glb", ".obj", ".blend", ".mp4")
# Kept out of git history altogether (the user's ruling on TOOL-88): git-ignore it, never name it in a DoD.
NEVER_TRACKED_EXTENSIONS = (".glb",)
MEDIA_KINDS = ("media", "glb")
MEDIA_FOLDER_DEPTH = 2
NAMED_FOLDER = re.compile(r"[\w.\-/]+/")
LITERAL_LOOKAHEAD = 3
IDENTIFIER_WIDTH = 60


@dataclass(frozen=True)
class Finding:
    """One piece of scaffolding: where it is, what kind, and the name the DoD must mention."""

    path: str
    line: int
    kind: str
    identifier: str

    def describe(self):
        if self.kind in MEDIA_KINDS:
            return f"{self.path}  {self.kind}"
        return f"{self.path}:{self.line}  {self.kind:<9} {self.identifier}"


def added_java_lines(worktree):
    """Every line the change adds to a ``.java`` file, as {path: [(line number, text), ...]}.

    The whole working tree, untracked files included, is staged into a scratch index and diffed
    against the proposal fork with rename detection. A file moved to a
    new package is untracked until it lands, and would otherwise count as added in full, reporting
    every log line it already had; as a rename only the lines the move changed count.

    :param worktree: the worktree directory
    :return: the added lines per repository-relative path
    """
    with tempfile.TemporaryDirectory() as scratch:
        env = {**os.environ, "GIT_INDEX_FILE": str(Path(scratch) / "index")}
        subprocess.run(
            ["git", "-C", str(worktree), "read-tree", "HEAD"], env=env, capture_output=True, check=True
        )
        # No check: in a repository with no .java file git refuses the pathspec (exit 128), and
        # there is then nothing to add and nothing to diff.
        subprocess.run(
            ["git", "-C", str(worktree), "add", "-A", "--", "*.java"], env=env, capture_output=True
        )
        diff = subprocess.run(
            [
                "git",
                "-C",
                str(worktree),
                "diff",
                "--cached",
                "-M",
                "--no-prefix",
                "--no-color",
                "-U0",
                proposal_start(worktree),
            ]
            + ["--", "*.java"],
            env=env,
            capture_output=True,
            encoding="utf-8",
            errors="replace",
        ).stdout
    return parse_added_lines(diff)


def parse_added_lines(diff):
    """The added lines of a ``--no-prefix -U0`` unified diff, per path.

    :param diff: the diff text
    :return: {path: [(new-file line number, text), ...]}
    """
    added = {}
    path = None
    line_number = 0
    for raw in diff.splitlines():
        if raw.startswith("+++ "):
            target = raw[len("+++ ") :]
            path = None if target == "/dev/null" else target
            continue
        header = HUNK_HEADER.match(raw)
        if header:
            line_number = int(header.group(1))
            continue
        if path and raw.startswith("+"):
            added.setdefault(path, []).append((line_number, raw[1:]))
            line_number += 1
    return added


def log_identifier(lines, index):
    """The words a log call prints before its first format specifier, read from its literal.

    The literal often sits on the line after the call, so a few following added lines are read.

    :param lines: the file's added lines
    :param index: position of the line holding the call
    :return: the printed prefix, or the call line itself when no literal is found
    """
    for _, text in lines[index : index + LITERAL_LOOKAHEAD]:
        literal = STRING_LITERAL.search(text)
        if literal:
            prefix = literal.group(1).split("%")[0].rstrip(" :=(,")
            if prefix:
                return prefix[:IDENTIFIER_WIDTH]
    return lines[index][1].strip()[:IDENTIFIER_WIDTH]


def scan(worktree):
    """Every piece of scaffolding the worktree's change adds.

    :param worktree: the worktree directory
    :return: the findings, ordered by path and line
    """
    return scan_added(added_java_lines(worktree))


def scan_added(added):
    """The scaffolding among already-collected added lines.

    :param added: output of :func:`added_java_lines` or :func:`parse_added_lines`
    :return: the findings, ordered by path and line
    """
    findings = []
    for path, lines in sorted(added.items()):
        probe = PROBE_FILE.search(path)
        if probe:
            findings.append(Finding(path, 1, "probe", probe.group(1)))
        for index, (number, text) in enumerate(lines):
            if text.lstrip().startswith(("*", "/*", "//")):
                continue
            if LOG_CALL.search(text):
                findings.append(Finding(path, number, "log", log_identifier(lines, index)))
            for pattern, kind in (
                (COUNTER_FIELD, "counter"),
                (DESCRIBE_METHOD, "describe"),
                (SAMPLE_LIMIT, "sample"),
            ):
                match = pattern.search(text)
                if match:
                    findings.append(Finding(path, number, kind, match.group(1)))
    return findings


def added_media(worktree):
    """Every image, video or mesh file the change adds outside a ``tmp/`` directory.

    A screenshot or a scratch mesh written beside the code lands with the diff unless something
    stops it (TOOL-84 reached REVIEW holding fifteen automation screenshots). The added files are
    the untracked ones git does not ignore plus any tracked file new against the fork; a git-ignored
    file never reaches the diff and never counts, and neither does a path with a ``tmp`` directory
    anywhere in it, which is scratch output. A ``.glb`` is a ``glb`` finding, which no definition of
    done accepts, and a tracked one the change edits counts too: the user keeps GLBs out of git
    history entirely, so they are git-ignored instead.

    :param worktree: the worktree directory
    :return: one ``media`` or ``glb`` finding per file, its identifier the repository-relative path
    """

    start = proposal_start(worktree)

    def names(*arguments):
        listing = subprocess.run(
            ["git", "-C", str(worktree), *arguments, "-z"],
            capture_output=True,
            encoding="utf-8",
            errors="replace",
        ).stdout
        return {path for path in listing.split("\0") if path}

    added = names("ls-files", "--others", "--exclude-standard") | names(
        "diff", "--name-only", "--diff-filter=A", start
    )
    edited_meshes = {
        path
        for path in names("diff", "--name-only", "--diff-filter=MR", start)
        if path.lower().endswith(NEVER_TRACKED_EXTENSIONS)
    }
    return [
        Finding(path, 1, "glb" if path.lower().endswith(NEVER_TRACKED_EXTENSIONS) else "media", path)
        for path in sorted(added | edited_meshes)
        if path.lower().endswith(MEDIA_EXTENSIONS) and "tmp" not in Path(path).parts[:-1]
    ]


def unaccounted(findings, definition_of_done):
    """The findings whose identifier the ticket's definition of done does not mention.

    A ``media`` finding is also accounted for when the DoD names a folder holding it at least two
    levels deep, written with its trailing slash (``assets/parts/chair/``), so a film part or a
    fixture set names its folder once instead of every file; a bare top folder (``assets/``) is
    too broad to count. A ``glb`` finding is never accounted for, whatever the DoD says.

    :param findings: output of :func:`scan` or :func:`added_media`
    :param definition_of_done: the ticket's DoD text, possibly empty
    :return: the findings still to strip or to name in the DoD
    """
    text = (definition_of_done or "").lower().replace("\\", "/")
    named_folders = set(NAMED_FOLDER.findall(text))

    def named(finding):
        if finding.kind == "glb":
            return False
        if finding.identifier.lower() in text:
            return True
        if finding.kind != "media":
            return False
        folders = Path(finding.path.lower()).parts[:-1]
        return any(
            "/".join(folders[:depth]) + "/" in named_folders
            for depth in range(MEDIA_FOLDER_DEPTH, len(folders) + 1)
        )

    return [finding for finding in findings if not named(finding)]
