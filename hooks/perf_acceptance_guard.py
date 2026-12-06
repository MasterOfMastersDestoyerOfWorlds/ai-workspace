#!/usr/bin/env python3
"""PreToolUse hook on Bash, Edit, Write and MultiEdit: no Claude tool call writes a perf acceptance.

A definition-of-done line ``Accepts perf regression <Selector>: <reason>`` lets ``ixd wt done``
pass a benchmark that got slower. An agent that wrote the line itself decided, on a reading taken
at another moment under other load, that its own slowdown was fine (DSL-68 did, arguing machine
noise). The decision is not an agent's: when a benchmark looks regressed, ``ixd wt perf``
measures master and the worktree in turn and decides from those pairs. Only the user adds the
line, from their own terminal, and ``wt done`` still honours it.

What is refused, anywhere the phrase appears in what is written:
- a Bash command that is not a plain search for it: ``generate_board.py create`` or ``update``
  with the text in any argument (or in a file an ``@path`` argument names), a redirection, a
  heredoc, an inline python write, ``sed -i``, and so on;
- Edit, Write or MultiEdit whose target is a ticket JSON under an ``ixdar-tickets`` checkout.

Reading stays allowed: ``grep``, ``rg``, Read and ``generate_board.py show`` never trip it.
"""

import os
import re
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from hook_common import (  # noqa: E402
    block,
    command_of,
    program_name,
    read_event,
    resolve_path,
    split_segments,
    strip_heredoc_bodies,
    tokenize,
    working_directory,
)

PHRASE = re.compile(r"accepts[\s_-]*perf[\s_-]*regression", re.IGNORECASE)

AT_FILE = re.compile(r"(?:^|\s)@(\S+)")

SEARCH_PROGRAMS = frozenset({"grep", "egrep", "fgrep", "rg", "ag", "findstr", "ack"})

TICKET_STORE = "ixdar-tickets"

MESSAGE = (
    "Blocked by the ai-workspace perf_acceptance_guard hook: {reason}.\n\n"
    "An agent cannot accept a perf regression. When a benchmark looks regressed, `ixd wt perf` "
    "(and `ixd wt done`) re-measure master and the worktree in turn, and the paired runs decide: "
    "if the worktree is not consistently slower, there is no regression to accept; if it is, "
    "make the code fast again and say what you tried. Only the user adds an 'Accepts perf "
    "regression' line, from their own terminal. Searching for the phrase (grep, rg, Read) is fine."
)


def mentions(text):
    return isinstance(text, str) and PHRASE.search(text) is not None


def referenced_files_mention(segment, cwd):
    """Whether an ``@path`` argument names a file that holds the phrase."""
    for name in AT_FILE.findall(segment):
        try:
            with open(resolve_path(name.strip("'\""), cwd), encoding="utf-8", errors="replace") as handle:
                if mentions(handle.read()):
                    return True
        except OSError:
            continue
    return False


def bash_violation(command, cwd):
    """Returns the reason a Bash command writes the phrase, or None."""
    stripped, bodies = strip_heredoc_bodies(command)
    for opening_line, body in bodies:
        if mentions(body):
            return f"a heredoc ({opening_line.strip()[:60]}) carries the phrase"
    for segment in split_segments(stripped):
        tokens = tokenize(segment)
        program = program_name(tokens)
        if "generate_board" in segment and any(token in ("create", "update") for token in tokens):
            if mentions(segment) or referenced_files_mention(segment, cwd):
                return "generate_board.py create/update is given the phrase"
            continue
        if mentions(segment) and program not in SEARCH_PROGRAMS:
            return f"`{program or segment[:20]}` is given the phrase and is not a plain search"
    return None


def edit_texts(tool_input):
    """Every text an Edit, Write or MultiEdit call would put into the file."""
    texts = [tool_input.get("content"), tool_input.get("new_string")]
    for edit in tool_input.get("edits") or []:
        texts.append((edit or {}).get("new_string"))
    return texts


def edit_violation(tool_input, cwd):
    """Returns the reason an edit writes the phrase into a ticket JSON, or None."""
    target = tool_input.get("file_path")
    if not isinstance(target, str) or not target.lower().endswith(".json"):
        return None
    parts = resolve_path(target, cwd).replace("\\", "/").lower().split("/")
    if TICKET_STORE not in parts:
        return None
    if any(mentions(text) for text in edit_texts(tool_input)):
        return f"the edit writes the phrase into the ticket file {target}"
    return None


def main():
    event = read_event()
    tool_input = event.get("tool_input") or {}
    cwd = working_directory(event)
    if event.get("tool_name") == "Bash":
        reason = bash_violation(command_of(event), cwd)
    else:
        reason = edit_violation(tool_input, cwd)
    if reason:
        block(MESSAGE.format(reason=reason))
    return 0


if __name__ == "__main__":
    sys.exit(main())
