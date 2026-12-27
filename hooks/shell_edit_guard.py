#!/usr/bin/env python3
"""Shared Bash PreToolUse hook for Claude and Codex.

Keep Git read-only, reserve landing and archiving for the user, and run Ixdar headlessly.
Check executable positions so searching for a command in the repository stays possible.

Shell edits fail quietly. A drifted anchor in a `sed -i` or a python heredoc rewrites nothing
and still reports success, and the change never reaches the diff the user reviews; the
2026-09-08 tool review counted 137 heredoc edits across four agents, 102 of 148 without an
`assert old in s`. Published numbers agree: bash-only editing scored 28 percent on SWE-bench
Pro against 51 percent with a string-replace tool.

The Edit and Write tools fail loudly instead, so this hook sends the model to them. They are
also the only edits `checkstyle_edit.py` sees: a shell edit skips the edit-time audit, and with
it SingleCallerHelperCheck, which the build leaves off. Writing to a tmp or scratchpad path
through the shell stays allowed.
"""

import ast
import json
import os
from pathlib import Path
import re
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from hook_common import (  # noqa: E402
    PROTECTED,
    UNKNOWN,
    block,
    classify_path,
    command_of,
    looks_like_source,
    program_name,
    read_event,
    split_segments,
    strip_heredoc_bodies,
    strip_quoted_spans,
    tokenize,
    working_directory,
)

# Redirections that create or truncate a file, ignoring `2>&1` and `>&2`.
REDIRECTION = re.compile(r"(?<![0-9<>&])(?:[0-9]*&?>>?|>\|)\s*(?P<target>[^\s;|&<>()]+)")

# Python fragments that write a file. A bare `.write(` is left out: it also matches stdout.
PYTHON_WRITE_PATTERNS = (
    re.compile(r"\bopen\s*\([^)]*,\s*['\"][^'\"]*[wax]"),
    re.compile(r"\.open\s*\(\s*['\"][^'\"]*[wax]"),
    re.compile(r"\.write_text\s*\("),
    re.compile(r"\.write_bytes\s*\("),
    re.compile(r"\.writelines\s*\("),
    re.compile(r"\bfileinput\.[a-z_]*\([^)]*inplace"),
    re.compile(r"\bshutil\.(?:copy|copyfile|copy2|move)\s*\("),
    re.compile(r"\bos\.(?:rename|replace)\s*\("),
    re.compile(r"\bjson\.dump\s*\("),
)

PYTHON_PROGRAMS = ("python", "python3", "python2")

IN_PLACE_SED = re.compile(r"-[a-zA-Z]*i[a-zA-Z.]*|--in-place(=.*)?")

QUOTED_LITERAL = re.compile(r"['\"]([^'\"\n]{2,})['\"]")

# Reading many files in one Bash call overflows the harness output file; the review counted
# twenty such overflows. At or above this many operands the call belongs to Read.
CAT_ARGUMENT_LIMIT = 4

EDIT_ADVICE = (
    "Use the Edit tool for an exact string replacement, or Write for a whole file. Both appear "
    "in the diff the user reviews and both fail loudly when the anchor has drifted, which a "
    "shell edit does not: it reports success and changes nothing. Shell writes under a tmp or "
    "scratchpad path are still fine."
)

READ_ADVICE = (
    "Use the Read tool, one call per file. Reading many files through Bash in one call "
    "overflows the harness output file and loses the content you asked for."
)


GIT_WRITES = frozenset(
    "add am apply bisect branch checkout cherry-pick clean clone commit config fetch filter-branch "
    "gc init merge mv notes prune pull push rebase remote reset restore revert rm sparse-checkout "
    "stash submodule switch symbolic-ref tag update-index update-ref".split()
)
GIT_VALUE_OPTIONS = {"-c", "--git-dir", "--work-tree", "--namespace", "--super-prefix", "--config-env"}
WRAPPERS = {
    "env",
    "sudo",
    "time",
    "nice",
    "exec",
    "command",
    "uv",
    "uvx",
    "timeout",
    "start-process",
    "nohup",
    "setsid",
    "xargs",
}
WRAPPER_VALUES = {
    "--directory",
    "--project",
    "--python",
    "--with",
    "--with-editable",
    "--from",
    "--group",
    "--extra",
    "--env-file",
    "--config-file",
    "--cache-dir",
    "--package",
    "--index",
    "--default-index",
    "--user",
    "-u",
    "-n",
    "-p",
    "-c",
    "--chdir",
    "--unset",
    "--max-procs",
    "-k",
    "--kill-after",
    "--signal",
    "-workingdirectory",
}
CLI_NAMES = {"ixdar", "ixdar-cli", "ixdar_cli", "ixdar_automation_cli", "ixdar_automation_cli.ixdar_cli"}
USER_ADVICE = "Use ixd wt for ticket changes. Only the user lands or archives work."
HEADLESS_ADVICE = "Use ixdar-cli launch without --window, or ixdar-cli run-scene."
SCENE_ADVICE = (
    "From the linked Ixdar worktree use uv run ixdar-cli run-scene --scene <name> "
    "and the existing ixdar-cli automation commands. Use the configured Mac scene host "
    "and target your own scene PID. If a probe is missing, add tracked automation. "
    "Do not start a local JVM or a scratch runner."
)


def scene_violation(cwd, tokens):
    """Check the same checkout the CLI selects. A missing setting silently launches locally."""
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    from ixd.machine import configured_scene_host
    from ixd.paths import WORKTREE_DIRS, repo_path
    from ixd.worktree import SCENE_HOST_FILE, SCENE_HOST_MODULE, SCENE_HOST_PARENT

    directory = Path(cwd)
    for pos, token in enumerate(tokens):
        if token == "--directory" and pos + 1 < len(tokens):
            directory = directory / tokens[pos + 1]
        elif token.startswith("--directory="):
            directory = directory / token.split("=", 1)[1]
    directory = directory.resolve()
    base = repo_path("Ixdar").resolve()
    for root in (directory, *directory.parents):
        if root.parent in [base / folder for folder in WORKTREE_DIRS]:
            break
    else:
        return (
            "cannot verify the scene checkout. Use uv run --directory <absolute-worktree> ixdar-cli",
            SCENE_ADVICE,
        )
    try:
        host = configured_scene_host()
        setting = json.loads((root / SCENE_HOST_FILE).read_text(encoding="utf-8"))
    except (OSError, ValueError, SystemExit):
        return f"cannot read the scene host for {root.name}", SCENE_ADVICE
    if not (
        host
        and isinstance(setting, dict)
        and setting.get("host") == host
        and setting.get("directory") == f"{SCENE_HOST_PARENT}/{root.name}"
        and (root / SCENE_HOST_MODULE).is_file()
        and (root / ".git").is_file()
    ):
        return f"{root.name} needs its own directory on the configured scene host", SCENE_ADVICE
    return None


def executable(token):
    """Normalize a quoted Windows or Unix executable without discarding dotted module names."""
    name = token.replace("\\", "/").rsplit("/", 1)[-1].lower()
    return re.sub(r"\.(exe|cmd|bat|ps1|py)$", "", name)


def skip_options(tokens, index, values):
    """Return the next operand after options and their separately supplied values."""
    while index < len(tokens) and tokens[index].startswith("-"):
        option = tokens[index]
        index += 2 if option in values else 1
        if option == "--":
            break
    return index


def denied_invocation(segment, cwd):
    """Inspect executable positions only, so documentation searches and literal output stay readable."""
    # shlex consumes bare Windows path separators as escapes.
    original = tokenize(re.sub(r"\\(?=[\w.])", "/", segment))
    tokens = [token.lower() for token in original]
    index = 0
    while index < len(tokens):
        token = tokens[index]
        index += 1
        if token in {
            "&",
            "(",
            "{",
            "=",
            "then",
            "do",
            "if",
            "else",
            "elif",
            "while",
            "until",
            "!",
            "-filepath",
        } or re.match(r"^\$?\w+=", token):
            continue
        if token.startswith("$") and tokens[index : index + 1] == ["="]:
            continue
        program = executable(token.lstrip("&({").rstrip(")}"))
        if program in {"java", "javaw", "javac", "jshell"}:
            return f"direct {program} launches are disabled", SCENE_ADVICE
        if program in {"mvn", "mvnw", "mvnd"} and any(
            re.search(r"^(?:exec|(?:[^:]+:)?exec-maven-plugin(?::[^:]+)?):(?:java|exec)\b", arg)
            for arg in tokens[index:]
        ):
            return "Maven exec starts a separate JVM workload", SCENE_ADVICE
        if program == "start-process" and "-argumentlist" in tokens[index:]:
            start = tokens.index("-argumentlist", index) + 1
            # PowerShell accepts one argument string or a comma-separated array.
            arguments = " ".join(tokens[start:]).replace("@(", "").rstrip(")")
            tokens[start - 1 :] = arguments.replace(",", " ").split()
        if program in WRAPPERS:
            index = skip_options(tokens, index, WRAPPER_VALUES)
            if program == "uv" and tokens[index : index + 1] == ["run"]:
                index = skip_options(tokens, index + 1, WRAPPER_VALUES)
            elif program == "timeout":
                index += 1
            continue
        if program in PYTHON_PROGRAMS:
            if tokens[index : index + 1] == ["-c"]:
                return python_launch(original[index + 1], cwd) if index + 1 < len(original) else None
            index = skip_options(tokens, index, set())
            continue
        if program in {"sh", "bash", "zsh", "powershell", "pwsh", "cmd"}:
            for position in range(index, len(tokens) - 1):
                if tokens[position] in {"-c", "-lc", "/c", "-command"}:
                    return denied_command(" ".join(original[position + 1 :]), cwd)
            return None
        args = tokens[index:]
        paths = token.replace("\\", "/")
        if program == "git":
            verbs = args[skip_options(args, 0, GIT_VALUE_OPTIONS) :]
            if verbs and (
                verbs[0] in GIT_WRITES or verbs[:2] in (["reflog", "delete"], ["reflog", "expire"])
            ):
                return "Git changes belong to the worktree tools", USER_ADVICE
        if program in {"land", "worktree_land"} or re.search(r"(?:^|/)commands/(?:land|wt/archive)\b", paths):
            return "landing and archiving belong to the user", USER_ADVICE
        if program in {"ixd", "ixd.cli", "wt"}:
            if (
                args[:1] == ["land"]
                or args[:2] == ["wt", "archive"]
                or (program == "wt" and args[:1] == ["archive"])
            ):
                return "landing and archiving belong to the user", USER_ADVICE
        if program == "gh" and args[:1] == ["api"]:
            return "gh api is restricted", "Use the repository's supported read-only commands."
        if program in CLI_NAMES or (token.startswith("$") and {"launch", "run-scene"}.intersection(args)):
            if any(arg.rstrip(")}").split("=")[0] == "--window" for arg in args):
                return "Ixdar scenes must be headless", HEADLESS_ADVICE
            if not {"--help", "-h", "--list-entries"}.intersection(args):
                if args[:1] in (["mesh-viewer"], ["dsl-optimize"]):
                    return "this command starts a local JVM", SCENE_ADVICE
                if {"launch", "run-scene"}.intersection(args):
                    return scene_violation(cwd, original[: index - 1])
        return None
    return None


def python_launch(script, cwd):
    """Check literal subprocess commands without treating arbitrary strings as launches."""
    try:
        tree = ast.parse(script)
    except SyntaxError:
        return None
    for call in ast.walk(tree):
        if not isinstance(call, ast.Call) or not call.args:
            continue
        name = getattr(call.func, "attr", None) or getattr(call.func, "id", None)
        if name not in {"run", "Popen", "call", "check_call", "check_output", "system", "popen"}:
            continue
        arg = call.args[0]
        if isinstance(arg, (ast.List, ast.Tuple)) and arg.elts:
            arg = arg.elts[0]
        if isinstance(arg, ast.Constant) and isinstance(arg.value, str):
            violation = denied_command(arg.value, cwd)
            if violation:
                return violation
    return None


def denied_command(command, cwd):
    """Check each invocation separately, leaving quoted literals and here-document contents alone."""
    command = re.sub(r"[\\`]\r?\n", "", command)
    for match in re.finditer(r"'[^']*'|\$\(([^()]+)\)|`([^`]+)`", command):
        nested = match[1] or match[2]
        if nested:
            violation = denied_command(nested, cwd)
            if violation:
                return violation
    # A single & starts a command in PowerShell and separates commands in Bash.
    masked = strip_quoted_spans(command)
    separated = "".join(";" if masked[index] == "&" else char for index, char in enumerate(command))
    for segment in split_segments(separated):
        words = tokenize(segment)
        if len(words) == 2 and words[0] == "cd":
            cwd = os.path.join(cwd, words[1])
        violation = denied_invocation(segment, cwd)
        if violation:
            return violation
    return None


def arguments_after_program(tokens):
    """Returns the tokens that follow the program name, skipping env, sudo and uv run."""
    program = program_name(tokens)
    for index, token in enumerate(tokens):
        if os.path.basename(token) == program:
            return tokens[index + 1 :]
    return tokens[1:]


def operand_files(arguments, script_options, script_is_positional=True):
    """Picks the file operands out of an editor invocation's arguments.

    The first positional argument is the editing script unless a script option supplied it.
    """
    files = []
    script_taken = not script_is_positional
    index = 0
    while index < len(arguments):
        token = arguments[index]
        if token.startswith("-") and token != "-":
            if token in script_options:
                script_taken = True
                index += 2
                continue
            index += 1
            continue
        if not script_taken:
            script_taken = True
            index += 1
            continue
        files.append(token)
        index += 1
    return files


def in_place_editor_targets(tokens):
    """Returns the files an in-place editor rewrites, or None when this is not one.

    An empty list means the invocation edits in place but the hook could not name its targets.
    """
    program = program_name(tokens)
    arguments = arguments_after_program(tokens)
    if program in ("sed", "gsed"):
        if not any(IN_PLACE_SED.fullmatch(token) for token in arguments):
            return None
        return operand_files(arguments, ("-e", "-f", "--expression", "--file"))
    if program == "perl":
        if not any(re.fullmatch(r"-[a-zA-Z]*i[a-zA-Z.]*", token) for token in arguments):
            return None
        return operand_files(arguments, ("-e", "-E"), script_is_positional=False)
    if program in ("awk", "gawk", "mawk"):
        if "inplace" not in " ".join(arguments):
            return None
        return operand_files(arguments, ("-f", "-v", "-i"))
    return None


def redirection_targets(command):
    """Returns every path a redirection in this command writes to."""
    masked = strip_quoted_spans(command)
    targets = []
    for match in REDIRECTION.finditer(masked):
        start, end = match.span("target")
        targets.append(command[start:end])
    return targets


def tee_targets(tokens):
    """Returns the files a tee invocation writes to, or None when this is not tee."""
    if program_name(tokens) != "tee":
        return None
    return [token for token in arguments_after_program(tokens) if not token.startswith("-")]


def python_script_texts(command, bodies):
    """Collects the python source a command runs inline, from heredocs and from -c arguments."""
    scripts = []
    for opening_line, body in bodies:
        if any(program in opening_line for program in PYTHON_PROGRAMS):
            scripts.append(body)
    for segment in split_segments(command):
        tokens = tokenize(segment)
        if not tokens or program_name(tokens).lower().removesuffix(".exe") not in PYTHON_PROGRAMS:
            continue
        for index, token in enumerate(tokens):
            if token == "-c" and index + 1 < len(tokens):
                scripts.append(tokens[index + 1])
    return scripts


def script_writes_files(script):
    """Says whether an inline python script writes to the filesystem."""
    return any(pattern.search(script) for pattern in PYTHON_WRITE_PATTERNS)


def script_path_literals(script):
    """Returns the quoted strings in a script that look like paths."""
    return [
        literal for literal in QUOTED_LITERAL.findall(script) if "/" in literal or looks_like_source(literal)
    ]


def find_violation(command, cwd):
    """Returns a reason and the advice to print, or None when the command may run."""
    stripped, bodies = strip_heredoc_bodies(command)
    denied = denied_command(stripped, cwd)
    if denied:
        return denied
    for opening, body in bodies:
        interpreter = executable(program_name(tokenize(opening)))
        if interpreter in {"bash", "sh", "zsh"}:
            denied = denied_command(body, cwd)
            if denied:
                return denied
        elif interpreter in PYTHON_PROGRAMS:
            denied = python_launch(body, cwd)
            if denied:
                return denied

    for match in re.finditer(
        r"""(?ix)(?:^|[;|\n&{])\s*(?:set-content|add-content|out-file|tee-object)\b"""
        r"""\s+(?:-(?:literalpath|filepath|path)\s+)?("[^"]+"|'[^']+'|[^\s;|]+)""",
        stripped,
    ):
        target = match.group(1).strip("'\"")
        if classify_path(target, cwd) in (PROTECTED, UNKNOWN) and (
            looks_like_source(target) or target.startswith("$")
        ):
            return (f"PowerShell writes {target} through the shell", EDIT_ADVICE)

    for script in python_script_texts(stripped, bodies):
        if not script_writes_files(script):
            continue
        literals = script_path_literals(script)
        if not literals:
            return (
                "an inline python script writes files through the shell, and the hook cannot "
                "see which ones",
                EDIT_ADVICE,
            )
        offenders = [literal for literal in literals if classify_path(literal, cwd) in (PROTECTED, UNKNOWN)]
        if offenders:
            return (f"an inline python script writes {offenders[0]} through the shell", EDIT_ADVICE)

    for segment in split_segments(stripped):
        tokens = tokenize(segment)
        if not tokens:
            continue
        program = program_name(tokens)

        targets = in_place_editor_targets(tokens)
        if targets is not None:
            if not targets:
                return (f"{program} edits in place and the hook cannot name its targets", EDIT_ADVICE)
            offenders = [target for target in targets if classify_path(target, cwd) in (PROTECTED, UNKNOWN)]
            if offenders:
                return (f"{program} edits {offenders[0]} in place", EDIT_ADVICE)

        piped = tee_targets(tokens)
        if piped:
            offenders = [
                target
                for target in piped
                if classify_path(target, cwd) == PROTECTED and looks_like_source(target)
            ]
            if offenders:
                return (f"tee writes {offenders[0]}, a tracked source file", EDIT_ADVICE)

        if program == "cat" and ">" not in segment:
            operands = [token for token in arguments_after_program(tokens) if not token.startswith("-")]
            protected = [token for token in operands if classify_path(token, cwd) == PROTECTED]
            if len(operands) >= CAT_ARGUMENT_LIMIT and len(protected) >= 2:
                return (f"cat reads {len(operands)} files in one call", READ_ADVICE)

    for target in redirection_targets(stripped):
        if classify_path(target, cwd) == PROTECTED and looks_like_source(target):
            return (f"a shell redirection writes {target}, a tracked source file", EDIT_ADVICE)

    return None


def main():
    """Reads the Bash event and blocks the call when it edits source through the shell."""
    event = read_event()
    command = command_of(event)
    if not command:
        return 0
    violation = find_violation(command, working_directory(event))
    if violation is None:
        return 0
    reason, advice = violation
    block(f"Blocked by the ai-workspace shell_edit_guard hook: {reason}.\n\n{advice}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
