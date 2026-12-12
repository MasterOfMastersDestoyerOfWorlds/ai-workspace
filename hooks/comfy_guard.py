#!/usr/bin/env python3
"""PreToolUse hook on Bash: refuses starting a bare ComfyUI and points at ComfyUI Desktop.

The user, 2026-12-12: "comfy ui doesnt work needs comfy desktop", then "ban the comfy ui startup
with a hook and repoint to comfy desktop". The film's Krea and Trellis workflows run on ComfyUI
Desktop's server (http://127.0.0.1:8000), whose custom nodes and models are set up; a ComfyUI
started by hand (`python main.py`, `comfy launch`, `comfyui`) is not.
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
    split_segments,
    tokenize,
)

# ComfyUI's entry script run by any Python, with or without a path in front of it.
MAIN_SCRIPT = re.compile(r"(?:^|[\s\"'/\\])main\.py\b")

# The ComfyUI CLI's launch verb and the pip-installed `comfyui` command.
COMFY_PROGRAMS = frozenset({"comfy", "comfyui", "comfy-cli"})

# Programs whose arguments only mention ComfyUI, so a search is not a startup.
SEARCH_PROGRAMS = frozenset({"grep", "egrep", "fgrep", "rg", "ag", "ls", "cat", "head", "tail", "find"})

DESKTOP_ADVICE = (
    "Use ComfyUI Desktop, the only ComfyUI the film uses. Its server is http://127.0.0.1:8000. "
    "`uv run python tools/comfy_run.py krea|trellis ...` in cromwell_movie starts the Desktop app "
    "(%LOCALAPPDATA%\\Programs\\@comfyorgcomfyui-electron\\ComfyUI.exe) when the server does not "
    "answer and waits for it. To wait on it yourself, use the Monitor tool on "
    "`curl -s http://127.0.0.1:8000/system_stats`. If Desktop will not come up, stop and report "
    "what you saw; do not start a ComfyUI by hand."
)


def find_violation(command):
    """Returns the reason this command must be refused, or None when it may run."""
    # `cd ~/Documents/ComfyUI && python main.py` names ComfyUI in one segment and runs it in another
    mentions_comfy = "comfy" in command.lower()
    for segment in split_segments(command):
        program = program_name(tokenize(segment))
        if program in SEARCH_PROGRAMS:
            continue
        if program in COMFY_PROGRAMS:
            return f"the command starts ComfyUI through `{program}`"
        runs_python = program and re.match(r"(python[\d.]*|py|uv)(\.exe)?$", program, re.IGNORECASE)
        if mentions_comfy and runs_python and MAIN_SCRIPT.search(segment):
            return "the command runs ComfyUI's main.py"
    return None


def main():
    """Reads the Bash event and blocks the call when it starts a bare ComfyUI."""
    event = read_event()
    command = command_of(event)
    if not command:
        return 0
    reason = find_violation(command)
    if reason is None:
        return 0
    block(f"Blocked by the ai-workspace comfy_guard hook: {reason}.\n\n{DESKTOP_ADVICE}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
