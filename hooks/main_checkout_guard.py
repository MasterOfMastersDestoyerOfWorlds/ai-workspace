#!/usr/bin/env python3
"""Block agent writes to main checkouts and report stray renders after tool calls.

This is a preflight for explicit paths, not a shell sandbox. Arbitrary programs, computed
filenames, shell functions, substitutions and nested interpreters can hide writes.
"""

import json
import os
import re
import sys
import time
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from hook_common import (
    HEREDOC_START,
    PATCH_HEADER,
    block,
    command_of,
    program_name,
    read_event,
    split_segments,
    strip_heredoc_bodies,
    strip_quoted_spans,
    tokenize,
)  # noqa: E402
from shell_edit_guard import arguments_after_program, in_place_editor_targets, tee_targets  # noqa: E402
from ixd import checkout_guard, paths  # noqa: E402

STATE_FILE = Path.home() / ".cache" / "ai-workspace-hooks" / "main-checkout-leaks.json"
MIN_SECONDS_BETWEEN_SCANS = 20
OUTPUT_FLAGS = (
    "-o",
    "--out",
    "--output",
    "--screenshot",
    "--export",
    "--save",
    "--out-file",
    "--output-file",
)
WRITE_REPOS = ("Ixdar", "cromwell_movie", "ai-workspace", "autofix")
SUBAGENT_WRITE_REPOS = WRITE_REPOS + ("ixdar-tickets", "obsidian")
SUBAGENT_CWD_REPOS = ("Ixdar", "cromwell_movie", "autofix")
ADVICE = (
    "Use ixd wt status <ticket> to find the linked checkout for this repository. "
    "If it has none, create a ticket worktree with ixd wt new <ticket>. "
    "Change tickets through generate_board.py."
)
VARIABLE = re.compile(r"\$(?:\{(\w+)\}|(\w+))")
REDIRECT = re.compile(r"(?<![\\>])(?:(?<!\S)\d+|&)?>>?(?![>&(])")
REDIRECT_WORD = "\0"


def windows_path(raw, base):
    """Resolve shell paths, including Git Bash drive names."""
    text = os.path.expanduser(raw.replace("\\", "/"))
    msys = re.match(r"^/([A-Za-z])/(.*)$", text)
    path = Path(f"{msys.group(1)}:/{msys.group(2)}") if msys else Path(text)
    return path if path.is_absolute() else base / path


def main_checkout_of(path, repos):
    """Recognize linked checkouts by their Git file, not just a worktrees directory name."""
    for repo in repos:
        main = paths.repo_path(repo).resolve()
        if not path.is_relative_to(main):
            continue
        for folder in paths.WORKTREE_DIRS:
            root = main / folder
            if path.is_relative_to(root):
                parts = path.relative_to(root).parts
                if parts and (root / parts[0] / ".git").is_file():
                    return None
        return repo
    return None


def check_target(path, repos):
    # A write can follow a symlink, while a rename or deletion changes the link itself.
    for target in (path.parent.resolve() / path.name, path.resolve()):
        repo = main_checkout_of(target, repos)
        if repo:
            block(f"Blocked by main_checkout_guard: {target} is in the main checkout of {repo}. {ADVICE}")


def shell_words(segment):
    """Separate redirections even without whitespace, keeping quoted operators literal."""
    masked = strip_quoted_spans(segment)
    for match in reversed(list(REDIRECT.finditer(masked))):
        start, end = match.span()
        segment = segment[:start] + f" {REDIRECT_WORD} " + segment[end:]
    return tokenize(segment)


VALUE_OPTIONS = {
    "touch": ("-r", "--reference", "-t", "-d", "--date"),
    "mkdir": ("-m", "--mode"),
    "truncate": ("-r", "--reference", "-s", "--size"),
    "install": ("-m", "--mode", "-o", "--owner", "-g", "--group"),
}
COPY_COMMANDS = ("cp", "mv", "ln", "install")
FILE_COMMANDS = ("touch", "mkdir", "rmdir", "rm", "unlink", "truncate", "chmod", "chown")
POWERSHELL = (
    "set-content",
    "add-content",
    "out-file",
    "tee-object",
    "remove-item",
    "new-item",
    "move-item",
    "copy-item",
    "rename-item",
)


def file_targets(program, args):
    """Moves mutate both ends. Copies only write their destination."""
    operands = []
    destination = None
    arguments = iter(args)
    for arg in arguments:
        if arg == "--":
            operands.extend(arguments)
            break
        if program in COPY_COMMANDS and arg in ("-t", "--target-directory"):
            destination = next(arguments, None)
        elif program in COPY_COMMANDS and arg.startswith("--target-directory="):
            destination = arg.split("=", 1)[1]
        elif program in COPY_COMMANDS and arg.startswith("-t") and len(arg) > 2:
            destination = arg[2:]
        elif arg in VALUE_OPTIONS.get(program, ()) or arg in ("-S", "--suffix"):
            next(arguments, None)
        elif not arg.startswith("-"):
            operands.append(arg)
    if destination:
        yield destination
    if program in ("chmod", "chown"):
        yield from operands[1:]
    elif program in FILE_COMMANDS or program == "mv" or (program == "install" and "-d" in args):
        yield from operands
    elif operands and not destination:
        yield "." if program == "ln" and len(operands) == 1 else operands[-1]


def command_targets(words):
    """Recognize file operations and explicit tool output switches."""
    program = program_name(words).lower().removesuffix(".exe")
    args = arguments_after_program(words)
    if program in COPY_COMMANDS or program in FILE_COMMANDS:
        yield from file_targets(program, args)
        return
    if program in POWERSHELL:
        paths = (
            ("-destination",)
            if program == "copy-item"
            else ("-path", "-literalpath", "-filepath", "-destination", "-newname")
        )
        for flag, value in zip(args, args[1:]):
            if flag.lower() in paths:
                yield value
        if args and not args[0].startswith("-"):
            if program != "copy-item":
                yield args[0]
            if (
                program in ("move-item", "copy-item", "rename-item")
                and len(args) > 1
                and not args[1].startswith("-")
            ):
                yield args[1]
        return
    yield from in_place_editor_targets(words) or ()
    yield from tee_targets(words) or ()
    for index, token in enumerate(args):
        if token == "--":
            break
        flag, equal, value = token.partition("=")
        if flag == "-o" and program in ("rg", "grep", "egrep", "git", "ps", "find", "ls", "ssh", "test"):
            continue
        if flag in OUTPUT_FLAGS:
            if equal:
                yield value
            elif index + 1 < len(args):
                yield args[index + 1]


def refuse_write(event):
    """Check edit paths and statically visible shell targets before the tool runs."""
    subagent = event.get("agent_id")
    repos = SUBAGENT_WRITE_REPOS if subagent else WRITE_REPOS
    cwd = Path(event.get("cwd") or ".").resolve()
    data = event.get("tool_input") or {}
    for key in ("file_path", "notebook_path"):
        if isinstance(data.get(key), str):
            check_target(windows_path(data[key], cwd), repos)
    for raw in data.get("file_paths", ()):
        check_target(windows_path(raw, cwd), repos)

    variables = {"HOME": str(Path.home()), "REPO_HOME": str(paths.repo_home())}
    stack = []
    command, bodies = strip_heredoc_bodies(command_of(event))
    pending = iter(bodies)
    for segment in split_segments(command):
        variables["PWD"] = str(cwd)
        words = []
        redirect = False
        for word in shell_words(segment):
            word = VARIABLE.sub(lambda m: variables.get(m[1] or m[2], m[0]), word)
            if redirect:
                check_target(windows_path(word, cwd), repos)
                redirect = False
            elif word == REDIRECT_WORD:
                redirect = True
            elif not words and re.match(r"^\w+=", word):
                key, value = word.split("=", 1)
                variables[key] = value
            else:
                words.append(word)
        if not words:
            continue
        program = program_name(words)
        for _ in HEREDOC_START.finditer(segment):
            _, body = next(pending, ("", ""))
            if program in ("bash", "sh", "zsh"):
                refuse_write({**event, "cwd": str(cwd), "tool_input": {"command": body}})
            elif program == "apply_patch":
                for line in body.splitlines():
                    if header := PATCH_HEADER.match(line):
                        check_target(windows_path(header[1].strip(), cwd), repos)
        if words[0].lower() in ("cd", "pushd", "set-location"):
            if words[0] == "pushd":
                stack.append(cwd)
            destination = words[-1] if len(words) > 1 else "~"
            if destination == "-":
                destination = variables.get("OLDPWD", os.environ.get("OLDPWD", "."))
            variables["OLDPWD"] = str(cwd)
            cwd = windows_path(destination, cwd).resolve()
            continue
        if words[0] == "popd" and stack:
            cwd = stack.pop()
            continue
        if subagent and (repo := main_checkout_of(cwd, SUBAGENT_CWD_REPOS)):
            block(f"Blocked by main_checkout_guard: subagent command in {repo} main checkout {cwd}. {ADVICE}")
        if program in ("bash", "sh", "zsh"):
            args = arguments_after_program(words)
            for option, text in zip(args, args[1:]):
                if option.startswith("-") and "c" in option:
                    refuse_write({**event, "cwd": str(cwd), "tool_input": {"command": text}})
                    break
        for raw in command_targets(words):
            check_target(windows_path(raw, cwd), repos)


def report_leaks():
    """PostToolUse: print the files that appeared in a main checkout, once per change of the list."""
    try:
        state = json.loads(STATE_FILE.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        state = {}
    now = time.time()
    if now - state.get("scanned", 0) < MIN_SECONDS_BETWEEN_SCANS:
        return
    found = [leak.describe() for leak in checkout_guard.split_leaks(checkout_guard.leaks())[0]]
    reported = state.get("reported", [])
    state = {"scanned": now, "reported": found}
    STATE_FILE.parent.mkdir(parents=True, exist_ok=True)
    STATE_FILE.write_text(json.dumps(state), encoding="utf-8")
    if found and found != reported:
        listing = "\n".join(f"  {line}" for line in found[:20])
        block(
            f"main_checkout_guard: {len(found)} file(s) appeared in a main checkout of Ixdar or "
            f"cromwell_movie since the oldest open worktree began; `ixd wt done` refuses until they are "
            f"gone.\n{listing}\n\n{ADVICE}"
        )


def main():
    """Dispatch on the event's name."""
    event = read_event()
    if event.get("hook_event_name") == "PostToolUse":
        report_leaks()
    else:
        refuse_write(event)
    return 0


if __name__ == "__main__":
    sys.exit(main())
