"""Prepare a machine: clone every repository, install the tools, record REPO_HOME."""

from ... import hyprland_key, machine
from ...registry import cli_command


@cli_command
def setup(
    repo_home: str = "",
    dry_run: bool = False,
    no_shell: bool = False,
    no_tools: bool = False,
    no_maven: bool = False,
    no_blender: bool = False,
    no_desktop: bool = False,
    repo_key: str = hyprland_key.DEFAULT_KEY,
    scene_host: str = "",
) -> int:
    """Clone the repositories, install the commands and difftastic, record REPO_HOME, put Blender on PATH, install autofix, bind the repository key.

    Every step is idempotent, so rerunning after a partial failure is safe. REPO_HOME defaults to the
    directory holding this checkout, because the other repositories are its siblings. It is written to
    .claude/settings.local.json for Claude sessions and to the shell profile for terminals.

    On an Omarchy desktop ``--repo-key`` opens the ``ixd repo`` list, from ~/.config/hypr/ixd.lua.

    ``--scene-host user@machine`` runs only its own step: it records where Ixdar scene JVMs run in
    ~/.config/ixd/machine.json, and ``ixd wt new`` hands it to every new Ixdar worktree.

    :param repo_home: where the repositories live, defaulting to the parent of this checkout
    :param dry_run: print every step without running it
    :param no_shell: do not touch the shell profile or the user environment
    :param no_tools: skip installing the commands and difftastic, and syncing the environment
    :param no_maven: skip installing the autofix artifact into ~/.m2
    :param no_blender: skip finding Blender, putting its folder on PATH and recording BLENDER
    :param no_desktop: skip binding the repository key in Hyprland
    :param repo_key: the Hyprland key that opens the repository list; setup prints what it replaces, and backs up hyprland.lua before adding the line that loads the binding
    :param scene_host: ssh destination (or ``local`` to clear) that scenes run on; checked with one ssh call, which also lists its Java runtimes against this machine's; does nothing else
    """
    if scene_host:
        return machine.record_scene_host(scene_host.strip(), dry_run)
    return machine.prepare(
        given_home=repo_home,
        dry_run=dry_run,
        no_shell=no_shell,
        no_tools=no_tools,
        no_maven=no_maven,
        no_blender=no_blender,
        no_desktop=no_desktop,
        repo_key=repo_key,
    )
