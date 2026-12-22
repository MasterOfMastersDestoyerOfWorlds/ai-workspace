"""Go to a repository's main checkout in VS Code, picked from a list."""

import json
import shutil
import subprocess
from pathlib import Path
from typing import Annotated

from ... import editor
from ...hyprland_key import PICKER
from ...machine import load_manifest
from ...paths import main_workspace, repo_home
from ...registry import CliOption, cli_command
from ..review import _desktop as desktop

NOTIFY = "notify-send"
FIRST = "Ixdar"
MINIMIZED = "special:minimized"
ROW_ICON = "\uf401"  # Nerd Font: repository


def checkouts():
    """Every main checkout to offer, in a fixed order: Ixdar, ai-workspace, the rest of repos.json, then others.

    A linked worktree's ``.git`` is a file, so only a ``.git`` directory counts.
    """
    home = repo_home()
    managed = [home / FIRST, main_workspace(), *(home / name for name in load_manifest())]
    others = sorted(home.iterdir(), key=lambda path: path.name.lower()) if home.is_dir() else []
    return [path for path in dict.fromkeys(managed + others) if (path / ".git").is_dir()]


def branch_of(checkout):
    """The branch a checkout is on, or its short commit when detached; read from HEAD, without git."""
    head = (checkout / ".git" / "HEAD").read_text(encoding="utf-8").strip()
    return head.removeprefix("ref: refs/heads/") if head.startswith("ref: ") else f"detached {head[:8]}"


def open_places(folders):
    """Where each folder's VS Code window is: folder to workspace name, for the open ones."""
    windows = [client for client in desktop.clients() if client["class"].lower() in desktop.CODE_CLASSES]
    return {
        folder: window["workspace"]["name"]
        for folder in folders
        for window in windows
        if editor.shows_folder(window["title"], folder)
    }


def describe(checkout, places):
    """A row's second line: the branch, and where the checkout is open."""
    place = places.get(checkout)
    if place is None:
        return branch_of(checkout)
    where = "minimized" if place == MINIMIZED else f"open on workspace {place}"
    return f"{branch_of(checkout)} · {where}"


def pick(folders):
    """Ask for one of the folders in Omarchy's menu; None when the menu was closed."""
    places = open_places(folders)
    rows = [f"{ROW_ICON}\t{folder.name}\t{describe(folder, places)}" for folder in folders]
    answer = subprocess.run([PICKER, "Repositories", *rows], stdout=subprocess.PIPE, text=True)
    name = answer.stdout.split("\t")[0].strip()
    return next((folder for folder in folders if folder.name == name), None)


def focus(folder):
    """Focus the VS Code window on the folder.

    A window minimized to Omarchy's dock is first brought to the current workspace: focusing it
    where it is would open the hidden workspace over the screen.

    :return: whether a window showed the folder and took the focus
    """
    address = desktop.editor_window(folder, editor.shows_folder)
    if address is None:
        return False
    if open_places([folder]).get(folder) == MINIMIZED:
        here = json.loads(desktop.hyprctl("activeworkspace", "-j") or "{}").get("id", 1)
        desktop.dispatch(
            f'hl.dsp.window.move({{ workspace = "{here}", follow = false, window = "address:{address}" }})',
            ["movetoworkspacesilent", f"{here},address:{address}"],
        )
    desktop.dispatch(
        f'hl.dsp.focus({{ window = "address:{address}" }})', ["focuswindow", f"address:{address}"]
    )
    return desktop.active_address() == address


def fail(message):
    """Report a failure on the terminal and, since a key press has none, as a notification."""
    print(message)
    if desktop.available() and shutil.which(NOTIFY):
        subprocess.run([NOTIFY, "ixd repo", message])
    return 1


@cli_command
def repo(name: Annotated[str, CliOption(positional=True)] = "", list: bool = False) -> int:
    """Go to a repository in VS Code: focus the window on its main checkout, or open one.

    With no name, a searchable list opens in Omarchy's menu: Ixdar, ai-workspace, the other
    repositories of repos.json, then every other git checkout under REPO_HOME. Each row shows the
    branch and where the checkout is already open. ``ixd setup`` puts the list on SUPER+SHIFT+N.

    Only main checkouts are offered, never worktrees, and the branch is never switched. Away from
    Hyprland there is no list to pick from, so a name is needed.

    :param name: the repository's folder name, in any case; omit it to pick from the list
    :param list: print the repositories and open nothing
    """
    folders = checkouts()
    if list:
        places = open_places(folders)
        for folder in folders:
            print(f"{folder.name:<28} {describe(folder, places)}")
        return 0
    if name:
        chosen = next((folder for folder in folders if folder.name.lower() == name.lower()), None)
        if chosen is None:
            return fail(f"no repository {name!r}; one of: {', '.join(folder.name for folder in folders)}")
    elif desktop.available() and shutil.which(PICKER):
        chosen = pick(folders)
        if chosen is None:
            return 0
    else:
        return fail("no Omarchy menu here; name a repository (`ixd repo --list` prints them)")
    if focus(chosen):
        print(f"== VS Code: focused the window on {chosen}")
        return 0
    # `--new-window` keeps every other window's folder; VS Code still reuses one already on this
    # folder. From home, so a VS Code started here never runs inside a folder that may be deleted.
    if not shutil.which(editor.CODE) or not editor.start_code(["--new-window", str(chosen)], Path.home()):
        return fail(f"could not start `{editor.CODE}` for {chosen}")
    print(f"== VS Code: opening {chosen}")
    return 0
