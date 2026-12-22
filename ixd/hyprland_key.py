"""Install the Hyprland key that opens the `ixd repo` list, for `ixd setup`.

The binding lives in a file of its own, ``~/.config/hypr/ixd.lua``, loaded by one marked line at the
end of the user's ``hyprland.lua``. It loads after the user's bindings and uses Omarchy's
``o.rebind``, so it replaces whatever the key did before without editing the file that bound it.
"""

import json
import shlex
import shutil
import time
from pathlib import Path

from .commands.review import _desktop
from .paths import REPO_HOME_VARIABLE, main_workspace

DEFAULT_KEY = "SUPER + SHIFT + N"
DESCRIPTION = "Repositories in VS Code"
PICKER = "omarchy-menu-select"
HYPR_DIR = Path.home() / ".config" / "hypr"
MODULE = "ixd"
LOAD_MARK = "-- ai-workspace: ixd repo key"
MODIFIER_BITS = {"SHIFT": 1, "CTRL": 4, "ALT": 8, "SUPER": 64}


def split_key(key):
    """A key such as ``SUPER + SHIFT + N`` as Hyprland's modifier mask and key name.

    :param key: modifiers and one key, joined by ``+``
    :return: (mask, key name)
    """
    *modifiers, name = [part.strip().upper() for part in key.split("+")]
    unknown = [modifier for modifier in modifiers if modifier not in MODIFIER_BITS]
    if unknown or not name:
        raise SystemExit(
            f"--repo-key {key!r}: write it like {DEFAULT_KEY!r}, from {', '.join(MODIFIER_BITS)}"
        )
    return sum(MODIFIER_BITS[modifier] for modifier in set(modifiers)), name


def bound_to(key):
    """What the running Hyprland has on the key: the description of each binding.

    :param key: the key, as given to ``--repo-key``
    """
    mask, name = split_key(key)
    try:
        binds = json.loads(_desktop.hyprctl("binds", "-j") or "[]")
    except ValueError:
        return []
    return [
        bind.get("description") or bind.get("dispatcher", "")
        for bind in binds
        if bind["modmask"] == mask and bind["key"].upper() == name
    ]


def binding_file(key, home):
    """The text of ``ixd.lua``.

    Hyprland does not see REPO_HOME, which only shells and Claude sessions get, so the command
    carries it when the repositories are not beside this checkout.

    :param key: the key to bind
    :param home: where the repositories live
    """
    command = "uwsm-app -- ixd repo" if shutil.which("uwsm-app") else "ixd repo"
    if home != main_workspace().parent:
        command = f"env {REPO_HOME_VARIABLE}={shlex.quote(str(home))} {command}"
    arguments = ", ".join(json.dumps(text, ensure_ascii=False) for text in (key, DESCRIPTION, command))
    return f"-- Written by `ixd setup`; change the key with `ixd setup --repo-key`.\no.rebind({arguments})\n"


def install(home, key, dry_run, hypr_dir=HYPR_DIR):
    """Bind the key to ``ixd repo``, or say why this machine does not take it.

    :param home: where the repositories live
    :param key: the key to bind
    :param dry_run: print the change without making it
    :param hypr_dir: Hyprland's configuration folder
    """
    print("== repository key")
    split_key(key)
    config = hypr_dir / "hyprland.lua"
    if not shutil.which(_desktop.HYPRCTL) or not shutil.which(PICKER) or not config.is_file():
        print("  no Omarchy desktop with a Lua Hyprland configuration here; skipped")
        return
    module = hypr_dir / f"{MODULE}.lua"
    wanted = binding_file(key, home)
    load = f'require("hypr.{MODULE}") {LOAD_MARK}'
    text = config.read_text(encoding="utf-8")
    loaded = load in text.splitlines()
    if loaded and module.is_file() and module.read_text(encoding="utf-8") == wanted:
        print(f"  {key}: already opens the repository list")
        return
    running = _desktop.available()
    replaced = [name for name in bound_to(key) if name != DESCRIPTION] if running else []
    print(f"  {module}: {key} opens the repository list")
    if replaced:
        print(f"  {key} was: {', '.join(replaced)}")
    if not loaded:
        print(f"  {config}: {load}")
    if dry_run:
        return
    module.write_text(wanted, encoding="utf-8")
    if not loaded:
        backup = config.with_name(f"{config.name}.bak.{int(time.time())}")
        shutil.copy2(config, backup)
        print(f"  backup: {backup}")
        config.write_text(text.rstrip("\n") + f"\n\n{load}\n", encoding="utf-8")
    if not running:
        print("  Hyprland is not running in this session; the key works from the next login")
        return
    _desktop.hyprctl("reload")
    errors = _desktop.hyprctl("configerrors").strip()
    if errors and errors != "no errors":
        print(f"  Hyprland reports configuration errors:\n{errors}")
