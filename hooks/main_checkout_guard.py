#!/usr/bin/env python3
"""Keeps agent output out of the main checkouts of Ixdar and cromwell_movie.

Two events, one rule (the scan is ``ixd/checkout_guard.py``):

* PreToolUse on Edit, Write, MultiEdit and Bash refuses a write of a ``.glb``, ``.obj``,
  ``.blend``, ``.png`` or ``.mp4``, or of anything under ``screenshots/``, into a main checkout
  (a Write's path, or the target of a shell redirection or an output flag such as ``-o``,
  ``--out`` and ``--screenshot``). Renders and exports go under the worktree's ``tmp/``.
* PostToolUse on the same tools reports the files that appeared in a main checkout after the oldest
  open worktree began. It reports rather than blocks the work, says each path once until the list
  changes, and looks at most every 20 seconds, so a clean session costs nothing.

The user's own files are never blamed: only files newer than the oldest open worktree count.
"""

import json
import os
import re
import sys
import time
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from hook_common import block, command_of, read_event, split_segments, tokenize  # noqa: E402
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
REDIRECTIONS = (">", ">>", "1>", "2>")
# Subagents edit no file here outside a worktree; ixdar-tickets changes go through generate_board.py.
SUBAGENT_WRITE_REPOS = ("Ixdar", "cromwell_movie", "ai-workspace", "autofix", "ixdar-tickets", "obsidian")
# Repos a subagent may not run commands from (ai-workspace and ixdar-tickets host ixd and generate_board).
SUBAGENT_CWD_REPOS = ("Ixdar", "cromwell_movie", "autofix")
SUBAGENT_REFUSAL = "Blocked by the ai-workspace main_checkout_guard hook: only the coordinating session changes a main checkout; "
SUBAGENT_ADVICE = (
    "Work in the ticket's worktree (`ixd wt status <ticket>` names it) and cd into it before running "
    "anything; tickets change through generate_board.py. If the change belongs in a main checkout, report it "
    "to the coordinator instead."
)
ADVICE = (
    "Agents work in the ticket's worktree: put a render, screenshot or export under its tmp/ "
    "(and an asset in the part's folder there). A main checkout holds only the user's own work."
)


def written_paths(event):
    """The paths a tool call is about to write, as far as they can be read.

    :param event: the hook event
    :return: path strings: a Write's ``file_path``, or a shell command's redirection and output-flag targets
    """
    tool_input = event.get("tool_input") or {}
    if isinstance(tool_input.get("file_path"), str):
        return [tool_input["file_path"]]
    found = []
    for segment in split_segments(command_of(event)):
        tokens = tokenize(segment)
        for index, token in enumerate(tokens[:-1]):
            if token in REDIRECTIONS or token in OUTPUT_FLAGS:
                found.append(tokens[index + 1])
            elif token.startswith("--") and "=" in token and token.split("=")[0] in OUTPUT_FLAGS:
                found.append(token.split("=", 1)[1])
    return found


def windows_path(raw, base):
    """An absolute path for a raw path string, reading Git Bash's /c/... form."""
    text = str(raw).replace("\\", "/")
    msys = re.match(r"^/([A-Za-z])/(.*)$", text)
    path = Path(f"{msys.group(1)}:/{msys.group(2)}") if msys else Path(text)
    return path if path.is_absolute() else Path(base) / path


def main_checkout_of(path, repos):
    """The repo among ``repos`` whose main checkout holds ``path`` (outside its worktrees), or None."""
    resolved = path.resolve()
    for repo in repos:
        main = paths.repo_path(repo).resolve()
        if resolved == main or main in resolved.parents:
            if not any(resolved.is_relative_to(main / folder) for folder in paths.WORKTREE_DIRS):
                return repo
    return None


def refuse_subagent(event):
    """PreToolUse: a subagent never writes into, or runs commands from, a main checkout.

    Only the coordinating session changes the main checkouts. A subagent (an event carrying
    ``agent_id``) is refused an edit of any file in a main checkout, a shell redirection or output
    flag aimed into one, and any command whose working directory is the main checkout of Ixdar or
    cromwell_movie, where a relative output path would land.
    """
    if not event.get("agent_id"):
        return
    cwd = Path(event.get("cwd") or ".")
    tool_input = event.get("tool_input") or {}
    for key in ("file_path", "notebook_path"):
        if isinstance(tool_input.get(key), str):
            repo = main_checkout_of(windows_path(tool_input[key], cwd), SUBAGENT_WRITE_REPOS)
            if repo:
                block(
                    f"{SUBAGENT_REFUSAL}{tool_input[key]} is in the main checkout of {repo}.\n\n{SUBAGENT_ADVICE}"
                )
    for segment in split_segments(command_of(event)):
        tokens = tokenize(segment)
        if len(tokens) >= 2 and tokens[0] in ("cd", "pushd"):
            cwd = windows_path(tokens[1], cwd)
        elif tokens:
            repo = main_checkout_of(cwd, SUBAGENT_CWD_REPOS)
            if repo:
                block(
                    f"{SUBAGENT_REFUSAL}`{segment.strip()}` runs in the main checkout of {repo}.\n\n{SUBAGENT_ADVICE}"
                )
        for raw in written_paths({"tool_input": {"command": segment}}):
            repo = main_checkout_of(windows_path(raw, cwd), SUBAGENT_WRITE_REPOS)
            if repo:
                block(f"{SUBAGENT_REFUSAL}{raw} is in the main checkout of {repo}.\n\n{SUBAGENT_ADVICE}")


def refuse_write(event):
    """PreToolUse: block a write of an artifact into a main checkout."""
    refuse_subagent(event)
    base = Path(event.get("cwd") or ".")
    for raw in written_paths(event):
        candidate = Path(raw.replace("\\", "/"))
        target = candidate if candidate.is_absolute() else base / candidate
        repo = checkout_guard.main_checkout_target(target)
        if repo is not None:
            block(
                f"Blocked by the ai-workspace main_checkout_guard hook: {raw} is a render or export inside "
                f"the main checkout of {repo}.\n\n{ADVICE}"
            )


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
