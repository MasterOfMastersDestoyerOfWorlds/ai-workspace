"""Open a reviewed Ixdar scene from a local Windows review page, without a web server."""

import json
import os
import re
import secrets
import shutil
import subprocess
import sys
from pathlib import Path

from ... import launch_check, paths
from . import _store

SCHEME = "ixd-review"
LABEL = "URL:Ixdar ticket review"
TICKET = r"[a-z][a-z0-9-]*-[0-9]+"
LINK = re.compile(rf"{SCHEME}://open/({TICKET})/([0-9a-f]{{48}})")


def register():
    """Register only this user's protocol. Never send a browser argument through a shell."""
    import winreg

    python = Path(sys.executable).with_name("pythonw.exe")
    if not python.is_file():
        raise OSError(f"Missing {python}")
    command = f'"{python}" -I -m ixd.commands.review._launch "%1"'
    key = rf"Software\Classes\{SCHEME}"
    with winreg.CreateKey(winreg.HKEY_CURRENT_USER, key) as root:
        try:
            owner = winreg.QueryValueEx(root, "")[0]
        except FileNotFoundError:
            owner = None
        if owner not in (None, LABEL):
            raise OSError(f"{SCHEME} already belongs to another application")
        if owner is None:
            winreg.SetValueEx(root, "", 0, winreg.REG_SZ, LABEL)
            winreg.SetValueEx(root, "URL Protocol", 0, winreg.REG_SZ, "")
        with winreg.CreateKey(root, r"shell\open\command") as target:
            if winreg.QueryValue(target, "") != command:
                winreg.SetValueEx(target, "", 0, winreg.REG_SZ, command)


def link(ticket, checkout, entry):
    """Issue a random link scoped to the exact worktree and launch configuration."""
    ticket = ticket.lower()
    if not re.fullmatch(TICKET, ticket):
        raise ValueError("Invalid ticket ID")
    register()
    path = _store.cache_dir() / f"{ticket}.launch.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    current = [str(checkout), entry]
    try:
        saved = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        saved = {}
    if not isinstance(saved, dict) or saved.get("target") != current or not saved.get("token"):
        saved = {"target": current, "token": secrets.token_hex(24)}
        path.write_text(json.dumps(saved), encoding="utf-8")
    return f"{SCHEME}://open/{ticket}/{saved['token']}"


def resolve(url):
    """A web page cannot supply a command, path, arguments or even an arbitrary entry name."""
    match = LINK.fullmatch(url)
    if not match:
        raise ValueError("Invalid Ixdar review link.")
    ticket, token = match.groups()
    stale = f"Review link expired. Run ixd review {ticket.upper()} again."
    try:
        saved = json.loads((_store.cache_dir() / f"{ticket}.launch.json").read_text(encoding="utf-8"))
    except (OSError, ValueError) as error:
        raise ValueError(stale) from error
    if not isinstance(saved, dict) or saved.get("token") != token:
        raise ValueError(stale)
    found = launch_check.ticket_entry(ticket.upper())
    if not found:
        raise ValueError(stale)
    checkout, entry = found
    if saved.get("target") != [str(checkout), entry] or not entry.get("mainClass"):
        raise ValueError(stale)
    return checkout, entry["name"]


def launch(url):
    """Use the main checkout's current CLI, with the reviewed worktree as working directory."""
    checkout, name = resolve(url)
    uv = shutil.which("uv") or str(Path.home() / ".local" / "bin" / "uv.exe")
    result = subprocess.run(
        [uv, "run", "--project", str(paths.repo_home() / "Ixdar"), "ixdar-cli", "launch", name, "--window"],
        cwd=checkout,
        env={k: v for k, v in os.environ.items() if k != "VIRTUAL_ENV"},
        stdin=subprocess.DEVNULL,
        capture_output=True,
        text=True,
        errors="replace",
        timeout=900,
        creationflags=subprocess.CREATE_NO_WINDOW,
    )
    if result.returncode:
        raise RuntimeError(f"{name} could not start.\n{(result.stdout + result.stderr)[-2400:]}")


if __name__ == "__main__":
    if len(sys.argv) != 2 or not LINK.fullmatch(sys.argv[1]):
        sys.exit(2)
    try:
        launch(sys.argv[1])
    except (OSError, ValueError, RuntimeError, subprocess.TimeoutExpired) as error:
        import ctypes

        ctypes.windll.user32.MessageBoxW(None, str(error), "Open in Ixdar", 0x10)
        sys.exit(1)
