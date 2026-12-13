#!/usr/bin/env python3
"""PreToolUse hook on Bash, Edit, Write and MultiEdit: a JVM heap may only be 4 GB or 8 GB.

On 2026-12-13 an agent started an Ixdar scene with a 12 GB heap and the user had to stop it by
hand before it froze the machine; an earlier agent had sized the watertight gate's scene at 75% of
physical memory. The user: "the only allowable memory sizes are 4 and 8". This hook refuses any
other maximum heap in a shell command or in text written to a file: ``-Xmx``, ``-XX:MaxHeapSize``,
``-XX:MaxRAMPercentage``/``MaxRAMFraction`` (a share of RAM is never a fixed 4 or 8 GB), and the
``--heap`` option of ``ixd wt launch-add``.
"""

import os
import re
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from hook_common import block, command_of, program_name, read_event, split_segments, tokenize  # noqa: E402

ALLOWED_BYTES = frozenset({4 << 30, 8 << 30})
UNIT_SHIFT = {"": 0, "k": 10, "m": 20, "g": 30, "t": 40}

# A size given to the JVM as its maximum heap, or to `ixd wt launch-add --heap`.
HEAP_SIZE = re.compile(
    r"(?:-Xmx|-XX:MaxHeapSize=|--heap[= ]+[\"']?)(\d+)([kKmMgGtT]?)(?![\w.])",
)
# A heap given as a share of physical memory.
HEAP_SHARE = re.compile(r"-XX:(?:Max|Initial|Min)RAM(?:Percentage|Fraction)=\S+")

# Programs whose arguments only mention a heap flag, so a search for it is not a launch.
SEARCH_PROGRAMS = frozenset({"grep", "egrep", "fgrep", "rg", "ag"})

ADVICE = (
    "The only allowed JVM heap sizes are 4 GB and 8 GB (the user, 2026-12-13, after a 12 GB scene "
    "nearly froze the machine): use -Xmx4g, the launch.json default, or -Xmx8g. A build that does "
    "not fit is a memory bug to find (a heap histogram with `jcmd <pid> GC.class_histogram`, copies "
    "kept alive, a mesh denser than it needs to be), not a reason for a bigger heap."
)


def violation(text):
    """The first heap setting in the text that is not 4 or 8 GB, or None."""
    share = HEAP_SHARE.search(text)
    if share:
        return share.group(0)
    for match in HEAP_SIZE.finditer(text):
        size = int(match.group(1)) << UNIT_SHIFT[match.group(2).lower()]
        if size not in ALLOWED_BYTES:
            return match.group(0).strip("\"' ")
    return None


def command_violation(command):
    """The first disallowed heap setting a command launches with, skipping searches for one."""
    for segment in split_segments(command):
        if program_name(tokenize(segment)) in SEARCH_PROGRAMS:
            continue
        found = violation(segment)
        if found:
            return found
    return None


def written_text(event):
    """The text an Edit, Write or MultiEdit call puts into a file."""
    tool_input = event.get("tool_input") or {}
    parts = [tool_input.get("content"), tool_input.get("new_string")]
    parts += [edit.get("new_string") for edit in tool_input.get("edits") or [] if isinstance(edit, dict)]
    return "\n".join(part for part in parts if isinstance(part, str))


def main():
    """Reads one tool event and blocks it when it sets a heap other than 4 or 8 GB."""
    event = read_event()
    if event.get("tool_name") == "Bash":
        found = command_violation(command_of(event))
    else:
        found = violation(written_text(event))
    if found:
        block(
            f"Blocked by the ai-workspace heap_guard hook: `{found}` sets a JVM heap other than 4 or 8 GB.\n\n{ADVICE}"
        )
    return 0


if __name__ == "__main__":
    sys.exit(main())
