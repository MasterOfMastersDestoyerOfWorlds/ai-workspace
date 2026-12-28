"""Add a VS Code launch entry so the user can verify with F5."""

from typing import Annotated

from ... import launch_check, worktree
from ...registry import CliOption, cli_command

EMPTY_LAUNCH_FILE = '{\n  "version": "0.2.0",\n  "configurations": []\n}\n'
# The only JVM heaps allowed (hooks/heap_guard.py): the user, after a 12 GB scene nearly froze the machine.
ALLOWED_HEAPS = ("4g", "8g")


@cli_command(name="launch-add")
def launch_add(
    scene: str,
    worktree_name: Annotated[str, CliOption(positional=True)] = "",
    property: Annotated[list[str], CliOption(multiple=True)] = (),
    name: str = "",
    heap: str = "4g",
    key: str = "",
    tool: str = "",
    method: str = "",
) -> int:
    """Add one entry to the Ixdar worktree's .vscode/launch.json, keeping the file's comments.

    The file is edited as JSONC and parsed before it is written. `ixd land` strips these entries:
    they are verification aids. From a ticket's cromwell_movie or ai-workspace worktree the entry
    goes to its Ixdar worktree. Refuses an undeclared scene id, and ``ixdar.model`` for a scene that
    is no ``ModelScene``; warns when a model scene gets no model.

    :param scene: scene id passed to IxdarWindow
    :param worktree_name: worktree path or bare name, defaulting to the one holding the current directory
    :param property: JVM system property written as -DKEY=VALUE, repeatable
    :param name: entry name, defaulting to "TICKET: scene"
    :param key: shortcut to send after the scene opens, for example CTRL+P
    :param tool: expected active tool after that key, for example mesh-review
    :param method: changed feature method the key must newly enter, for example ixdar.tools.review.MeshReview.start
    :param heap: maximum JVM heap written as -Xmx<heap>: 4g (the default) or 8g, the only sizes allowed
    """
    path, branch, _ = worktree.resolve_worktree(worktree_name)
    if worktree.module_holding(path, worktree.LAUNCH_MAIN_SOURCE) is None:
        ixdar = [
            other
            for other in worktree.ticket_worktrees(branch)
            if worktree.module_holding(other, worktree.LAUNCH_MAIN_SOURCE)
        ]
        if not ixdar:
            raise SystemExit(
                f"{path} holds no Ixdar scenes and {branch.upper()} has no Ixdar worktree; create one with "
                f"`ixd wt new {branch}` in Ixdar (the ticket must name Ixdar in its repo field)"
            )
        print(f"{path} holds no Ixdar scenes; the entry goes to the ticket's Ixdar worktree {ixdar[0]}")
        path = ixdar[0]
    if heap not in ALLOWED_HEAPS:
        raise SystemExit(f"--heap {heap!r}: the only allowed heaps are {' and '.join(ALLOWED_HEAPS)}")
    scenes = launch_check.scene_catalog(path)
    if scene not in scenes:
        raise SystemExit(f"no scene {scene!r} in {path}; scene ids: {', '.join(sorted(scenes))}")
    scene_class, reads_model = scenes[scene]
    models = [prop for prop in property if prop.startswith("ixdar.model=")]
    if models and not reads_model:
        raise SystemExit(
            f"scene {scene} ({scene_class}) is no ModelScene and ignores -Dixdar.model, so F5 would never show "
            f"{models[0].split('=', 1)[1]}; use a model scene such as mesh-viewer. Nothing written."
        )
    if reads_model and not models:
        print(
            f"warning: scene {scene} ({scene_class}) shows its default model when no ixdar.model is given; "
            "choose a compatible model explicitly when the change depends on one"
        )
    entry_name = name or f"{branch.upper()}: {scene}"
    launch_file = path / ".vscode" / "launch.json"
    if not launch_file.exists():
        launch_file.parent.mkdir(parents=True, exist_ok=True)
        launch_file.write_text(EMPTY_LAUNCH_FILE, encoding="utf-8")
        print(f"created {launch_file}")
    text = launch_file.read_text(encoding="utf-8")
    for entry in worktree.launch_entries(path):
        if str(entry.get("name")) == entry_name:
            raise SystemExit(f"{launch_file} already has an entry named {entry_name!r}; nothing written")
    configuration = worktree.launch_entry(path, entry_name, scene, list(property), heap)
    if key or tool or method:
        configuration["ixdInteraction"] = {"key": key, "tool": tool, "method": method}
        launch_check.interaction_for(configuration)
    updated = worktree.insert_launch_entry(text, configuration)
    try:
        worktree.parse_jsonc(updated)
    except ValueError as error:
        raise SystemExit(f"refusing to write: the result would not parse ({error})")
    launch_file.write_text(updated, encoding="utf-8")
    print(f"{launch_file}: added {entry_name!r} (scene {scene})")
    print("the user runs it with F5; `ixd land` strips these entries before merging")
    return 0
