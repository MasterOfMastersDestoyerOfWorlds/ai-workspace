"""Refresh generated skill metadata."""

from ... import agents
from ...registry import cli_command


@cli_command
def sync() -> int:
    """Refresh Claude and Codex skill entry points from skills/.

    Only generated entries can be replaced. Edit the shared sources first.
    """
    changes = agents.stale()
    for path, _ in changes:
        if (
            path.is_symlink()
            or not path.resolve().is_relative_to(agents.ROOT)
            or (path.exists() and agents.MARK not in path.read_text(encoding="utf-8"))
        ):
            raise SystemExit(f"Refusing to replace a non-generated entry: {path}")
    for path, text in changes:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
    print(f"Updated {len(changes)} skill entries.")
    return 0
