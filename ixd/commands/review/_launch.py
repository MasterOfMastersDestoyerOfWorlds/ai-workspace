"""Open a reviewed Ixdar scene from a local review page."""

import json
import os
import plistlib
import re
import secrets
import shutil
import subprocess
import sys
from datetime import datetime
from functools import cache
from pathlib import Path

from ... import launch_check, paths
from . import _store

SCHEME = "ixd-review"
LABEL = "URL:Ixdar ticket review"
TICKET = r"[a-z][a-z0-9-]*-[0-9]+"
LINK = re.compile(rf"{SCHEME}://open/({TICKET})/([0-9a-f]{{48}})")


def run_tool(*args):
    """Surface desktop registration errors on the review page."""
    result = subprocess.run(args, capture_output=True, text=True)
    if result.returncode:
        raise OSError(result.stderr.strip() or f"{args[0]} exited {result.returncode}")
    return result.stdout.strip()


def register_linux():
    """Install the per-user desktop entry. %u is one URL argument, never shell input."""
    mime = f"x-scheme-handler/{SCHEME}"
    data = Path(os.environ.get("XDG_DATA_HOME") or Path.home() / ".local/share")
    desktop = data / "applications" / f"{SCHEME}.desktop"
    owner = run_tool("xdg-mime", "query", "default", mime)
    if owner and owner != desktop.name:
        raise OSError(f"{SCHEME} already belongs to {owner}")
    # Generic xdg-open looks up the first word literally, including any quotes.
    python = sys.executable
    if not re.fullmatch(r"[a-zA-Z0-9_./+-]+", python):
        escaped = re.sub(r'(["\x60$\\])', r"\\\1", python).replace("\\", "\\\\").replace("%", "%%")
        python = f'"{escaped}"'
    content = (
        "[Desktop Entry]\nType=Application\nName=Open in Ixdar\nNoDisplay=true\n"
        f"Exec={python} -I -m ixd.commands.review._launch %u\nMimeType={mime};\n"
    )
    if not desktop.exists() or desktop.read_text() != content:
        desktop.parent.mkdir(parents=True, exist_ok=True)
        desktop.write_text(content)
    if not owner:
        run_tool("xdg-mime", "default", desktop.name, mime)


def register_mac():
    """Launch Services needs a signed app bundle to receive URL events."""
    app = Path.home() / "Applications" / "Ixdar Review.app"
    info = app / "Contents/Info.plist"
    identifier = "local.ixd.review"
    # Launch Services does not inherit the terminal's search path for uv, Maven and Java.
    search_path = os.environ.get("PATH", os.defpath)
    if app.exists():
        if not info.is_file():
            raise OSError(f"Cannot register over {app}")
        metadata = plistlib.loads(info.read_bytes())
        if metadata.get("CFBundleIdentifier") != identifier:
            raise OSError(f"{app} belongs to another application")
        if metadata.get("IxdPython") == sys.executable and metadata.get("IxdPath") == search_path:
            return
    app.parent.mkdir(parents=True, exist_ok=True)
    script = """
    ObjC.import('Foundation')
    function openLocation(url) {
        const task = $.NSTask.alloc.init
        const env = $.NSProcessInfo.processInfo.environment.mutableCopy
        env.setObjectForKey($.NSBundle.mainBundle.objectForInfoDictionaryKey('IxdPath'), 'PATH')
        task.environment = env
        task.launchPath = $.NSBundle.mainBundle.objectForInfoDictionaryKey('IxdPython')
        task.arguments = ['-I', '-m', 'ixd.commands.review._launch', url]
        task.launch
    }
    """
    run_tool("osacompile", "-l", "JavaScript", "-o", str(app), "-e", script)
    metadata = plistlib.loads(info.read_bytes())
    metadata.update(
        CFBundleIdentifier=identifier,
        CFBundleURLTypes=[{"CFBundleURLName": identifier, "CFBundleURLSchemes": [SCHEME]}],
        LSUIElement=True,
        IxdPython=sys.executable,
        IxdPath=search_path,
    )
    info.write_bytes(plistlib.dumps(metadata))
    run_tool("codesign", "--force", "--sign", "-", str(app))
    run_tool(
        "/System/Library/Frameworks/CoreServices.framework/Frameworks/LaunchServices.framework/Support/lsregister",
        "-f",
        str(app),
    )


@cache
def register():
    """Register once when rendering a batch of ticket pages."""
    if sys.platform == "darwin":
        return register_mac()
    if os.name != "nt":
        return register_linux()
    return register_windows()


def register_windows():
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
    error_log(ticket).open("a", encoding="utf-8").close()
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


def error_log(ticket):
    """Per-ticket history served as plain text beside the review page."""
    return _store.cache_dir() / f"{ticket.lower()}.launch-errors.txt"


def launch(url):
    """Keep the CLI output even if compilation fails before a viewer log exists."""
    match = LINK.fullmatch(url)
    if not match:
        raise ValueError("Invalid Ixdar review link.")
    ticket = match.group(1)
    try:
        _start(url)
    except (OSError, ValueError, RuntimeError, subprocess.TimeoutExpired) as error:
        detail = str(error)
        if isinstance(error, subprocess.TimeoutExpired):
            detail += "\n" + ((error.stdout or b"") + (error.stderr or b"")).decode(errors="replace")
        log = error_log(ticket)
        stamp = datetime.now().astimezone().isoformat(timespec="seconds")
        try:
            log.parent.mkdir(parents=True, exist_ok=True)
            with log.open("a", encoding="utf-8") as history:
                history.write(f"\n--- {stamp} {ticket.upper()} ---\n{detail.strip()}\n")
        except OSError as failure:
            raise RuntimeError(f"{detail[-2000:]}\nCould not save launch history: {failure}") from error
        raise RuntimeError(f"{detail[-2000:]}\nLaunch history: {log}") from error


def _start(url):
    """Use the launcher's paired CLI during development, otherwise the installed checkout's CLI."""
    checkout, name = resolve(url)
    project = paths.repo_home() / "Ixdar"
    if paths.WORKSPACE_ROOT != paths.main_workspace() and checkout.is_relative_to(project):
        paired = paths.worktree_slot(project, paths.WORKSPACE_ROOT.name)
        if (paired / ".git").is_file() and (paired / "pyproject.toml").is_file():
            project = paired
    uv = shutil.which("uv") or str(Path.home() / ".local" / "bin" / ("uv.exe" if os.name == "nt" else "uv"))
    result = subprocess.run(
        [uv, "run", "--project", str(project), "ixdar-cli", "launch", name, "--window"],
        cwd=checkout,
        env={k: v for k, v in os.environ.items() if k != "VIRTUAL_ENV"},
        stdin=subprocess.DEVNULL,
        capture_output=True,
        text=True,
        errors="replace",
        timeout=900,
        creationflags=subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0,
    )
    if result.returncode:
        raise RuntimeError(
            f"{name} could not start (exit {result.returncode}).\n{result.stdout}\n{result.stderr}"
        )


if __name__ == "__main__":
    if len(sys.argv) != 2 or not LINK.fullmatch(sys.argv[1]):
        sys.exit(2)
    try:
        launch(sys.argv[1])
    except (OSError, ValueError, RuntimeError, subprocess.TimeoutExpired) as error:
        if os.name == "nt":
            import ctypes

            ctypes.windll.user32.MessageBoxW(None, str(error), "Open in Ixdar", 0x10)
        elif sys.platform == "darwin":
            subprocess.run(
                [
                    "osascript",
                    "-e",
                    "on run argv",
                    "-e",
                    'display alert "Open in Ixdar" message (item 1 of argv)',
                    "-e",
                    "end run",
                    "--",
                    str(error),
                ]
            )
        elif shutil.which("notify-send"):
            subprocess.run(["notify-send", "--", "Open in Ixdar", str(error)])
        else:
            print(error, file=sys.stderr)
        sys.exit(1)
