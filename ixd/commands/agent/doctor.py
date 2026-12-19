"""Read-only checks of the workspace adapters."""

import json
import shutil

from ... import agents, paths
from ...registry import cli_command


@cli_command
def doctor() -> int:
    """Check skill entry points, hook files and local prerequisites without running hooks.

    This cannot verify client trust, sandbox grants or live event delivery.
    """
    root = agents.ROOT
    problems = [f"stale: {path}" for path, _ in agents.stale()]
    for tool in ("git", "uv"):
        if not shutil.which(tool):
            problems.append(f"missing executable: {tool}")
    for path in [
        root / "AGENTS.md",
        root / "CLAUDE.md",
        root / ".venv/pyvenv.cfg",
        root / ".claude/skills/reference-curves/SKILL.md",
        paths.repo_path("Ixdar") / "CLAUDE.md",
        paths.repo_path("Ixdar") / ".claude/skills/dsl-modelling/SKILL.md",
    ]:
        if not path.is_file():
            problems.append(f"missing: {path}")
    for client, config in (("codex", ".codex/hooks.json"), ("claude", ".claude/settings.json")):
        hooks = json.loads((root / config).read_text(encoding="utf-8"))["hooks"]
        for event in ("PreToolUse", "PostToolUse", "UserPromptSubmit"):
            if not hooks.get(event):
                problems.append(f"{client}: missing {event}")
        print(f"{client}: {', '.join(hooks)}")
    for path in (root / "hooks/codex.py", root / "hooks/land_events.py"):
        if not path.is_file():
            problems.append(f"missing: {path}")
    print(f"REPO_HOME: {paths.repo_home()}")
    print(
        f"{len(list(agents.entries()))} skill entries checked. Live hook trust and permissions require client verification."
    )
    for problem in problems:
        print(problem)
    return int(bool(problems))
