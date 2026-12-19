"""Close the VS Code windows on a worktree that is about to disappear, then delete its folder.

The windows are closed through the window system (Win32 ``WM_CLOSE`` on Windows, ``hyprctl`` under
Hyprland), found by the title VS Code gives them (``... - <folder> - Visual Studio Code``). Where
neither is available the older fallback is used: VS Code's command line cannot address one window
by name, ``code -r <folder>`` reuses the last active window, so the window is switched to the main
checkout only when ``-r`` will land on it, and otherwise the user is told which window to switch.

``land`` normally runs in the terminal of the very window it closes, which would kill it; so from a
VS Code terminal the close and the deletion are handed to a detached process (``ixd.editor`` run
as a script, by an interpreter and from a source that outlive every worktree) that waits for
``land`` to exit first and logs to ``<event log dir>/land-cleanup.log``. Its event says "window
closed" only once the window is confirmed gone; a process that fails to start is recorded too.
"""

import json
import os
import platform
import re
import shutil
import subprocess
import sys
import time
from pathlib import Path

CODE = "code"
CODE_TIMEOUT_SECONDS = 10
WORKSPACE_EXIT_TIMEOUT_SECONDS = 60
WINDOW_CLOSE_TIMEOUT_SECONDS = 30
FOLDER_REMOVE_TIMEOUT_SECONDS = 60
PARENT_EXIT_TIMEOUT_SECONDS = 600
POLL_SECONDS = 0.5
WINDOW_LINE = re.compile(r"\bwindow \[\d+\] \((.*)\)\s*$")
APP_SUFFIX = " - Visual Studio Code"
WM_CLOSE = 0x0010
SYNCHRONIZE = 0x00100000
CREATE_NO_WINDOW = 0x08000000
CREATE_NEW_PROCESS_GROUP = 0x00000200
CREATE_BREAKAWAY_FROM_JOB = 0x01000000
CLEANUP_LOG = "land-cleanup.log"
DETACHED_START_SECONDS = 1.0
WINDOW_OUTCOMES = {
    None: "windows not listable here, `code -r` fallback used",
    "none": "no window was open",
    "closed": "window closed",
    "open": "window still open",
}
# The detached process imports ixd from an explicit directory, never from the interpreter's
# environment: that environment may be the landed worktree's own .venv, already deleted.
DETACHED_BOOTSTRAP = "import runpy, sys; sys.path.insert(0, sys.argv.pop(1)); runpy.run_module('ixd.editor', run_name='__main__')"


def storage_path():
    """VS Code's global ``storage.json`` for this platform."""
    system = platform.system()
    if system == "Darwin":
        base = Path.home() / "Library" / "Application Support"
    elif system == "Windows":
        base = Path(os.environ.get("APPDATA", Path.home()))
    else:
        base = Path(os.environ.get("XDG_CONFIG_HOME", Path.home() / ".config"))
    return base / "Code" / "User" / "globalStorage" / "storage.json"


def run_code(arguments, cwd):
    """Run the ``code`` command line from an existing directory, giving up after a few seconds.

    ``code`` started from a deleted current directory, which is where a shell is left after
    ``land`` removes the worktree it sat in, never returns; so every call names its directory.

    :param arguments: arguments after ``code``
    :param cwd: an existing directory to run it from
    :return: the completed process, or None when it could not start or did not answer in time
    """
    # On Windows ``code`` is ``code.cmd``, which subprocess finds without a shell only by its
    # full path; on PATH lookup failure the bare name is tried as before.
    program = shutil.which(CODE) or CODE
    try:
        return subprocess.run(
            [program, *arguments], cwd=str(cwd), capture_output=True, text=True, timeout=CODE_TIMEOUT_SECONDS
        )
    except (OSError, subprocess.SubprocessError):
        return None


def start_code(arguments, cwd):
    """Start the ``code`` command line without waiting for it, from an existing directory.

    :param arguments: arguments after ``code``
    :param cwd: an existing directory to run it from (see :func:`run_code`)
    :return: whether it started
    """
    program = shutil.which(CODE) or CODE
    options = {
        "cwd": str(cwd),
        "stdin": subprocess.DEVNULL,
        "stdout": subprocess.DEVNULL,
        "stderr": subprocess.DEVNULL,
    }
    if os.name == "nt":
        options["creationflags"] = CREATE_NO_WINDOW
    try:
        subprocess.Popen([program, *arguments], **options)
    except OSError:
        return False
    return True


def window_titles(cwd):
    """The title of every open VS Code window, [] when none is open, None when VS Code did not answer.

    :param cwd: an existing directory to run ``code`` from
    """
    status = run_code(["--status"], cwd)
    if status is None:
        return None
    return [match.group(1) for match in map(WINDOW_LINE.search, status.stdout.splitlines()) if match]


def shows_folder(title, folder):
    """Whether a window title names this folder as its workspace (``... - <name> - Visual Studio Code``)."""
    body = title.removesuffix(APP_SUFFIX)
    return body == folder.name or body.endswith(f" - {folder.name}")


def last_active_folder():
    """The folder of the window VS Code last recorded as active, as a path, or None."""
    try:
        state = json.loads(storage_path().read_text(encoding="utf-8")).get("windowsState", {})
    except (OSError, ValueError):
        return None
    uri = (state.get("lastActiveWindow") or {}).get("folder", "")
    if not uri.startswith("file://"):
        return None
    return Path(uri.removeprefix("file://"))


def plan_return(worktree, cwd):
    """What to do about VS Code windows showing the worktree.

    :param worktree: the worktree directory
    :param cwd: an existing directory to run ``code`` from
    :return: ("none", why) when no window shows it or VS Code is absent, ("reuse", why) when
        ``code -r`` will land on that window, ("manual", why) when it would land elsewhere or
        VS Code did not answer
    """
    if not shutil.which(CODE):
        return "none", f"no `{CODE}` on PATH"
    titles = window_titles(cwd)
    if titles is None:
        return "manual", f"`{CODE} --status` did not answer within {CODE_TIMEOUT_SECONDS}s"
    showing = [title for title in titles if shows_folder(title, worktree)]
    if not showing:
        return "none", f"no VS Code window shows {worktree.name}"
    if len(titles) == 1:
        return "reuse", "the only VS Code window shows it"
    if last_active_folder() == worktree:
        return "reuse", "it is VS Code's last active window"
    return "manual", f"{len(titles)} windows are open and another one was active last"


def workspace_storage_dirs(folder):
    """VS Code's per-workspace storage directories for this folder, from their ``workspace.json``.

    :param folder: the workspace folder
    :return: the storage directories, usually one
    """
    root = storage_path().parent.parent / "workspaceStorage"
    uri = folder.absolute().as_uri()
    found = []
    for record in root.glob("*/workspace.json"):
        try:
            if json.loads(record.read_text(encoding="utf-8")).get("folder") == uri:
                found.append(record.parent)
        except (OSError, ValueError):
            continue
    return found


def processes_mentioning(markers):
    """Command lines of running processes, other than this one, that contain any marker.

    :param markers: strings to look for, such as a workspace storage directory
    :return: the matching command lines
    """
    if os.name == "nt":
        # Each line "<pid> <command line>"; the Java server names its workspace storage in -data.
        command = [
            "powershell",
            "-NoProfile",
            "-Command",
            'Get-CimInstance Win32_Process | ForEach-Object { "$($_.ProcessId) $($_.CommandLine)" }',
        ]
    else:
        command = ["ps", "-eo", "pid=,args="]
    try:
        listing = subprocess.run(
            command, capture_output=True, text=True, timeout=CODE_TIMEOUT_SECONDS * 3
        ).stdout
    except (OSError, subprocess.SubprocessError):
        return []
    own = {str(os.getpid()), str(os.getppid())}
    matches = []
    for line in listing.splitlines():
        pid, _, command = line.strip().partition(" ")
        if pid not in own and any(marker in command for marker in markers):
            matches.append(command)
    return matches


def wait_for_workspace_to_close(folder):
    """Wait until no process still works on the folder's VS Code workspace, such as its Java server.

    The Java language server saves each project's ``.project`` as it shuts down, which happens
    after the window has already switched; deleting the folder before it exits only has it
    written back.

    :param folder: the folder the window showed
    :return: True once nothing uses it, False when something still did at the time limit
    """
    markers = [str(directory) for directory in workspace_storage_dirs(folder)]
    if not markers:
        return True
    deadline = time.monotonic() + WORKSPACE_EXIT_TIMEOUT_SECONDS
    announced = False
    while processes_mentioning(markers):
        if time.monotonic() > deadline:
            print(f"== VS Code: {folder.name}'s language server is still running; its folder may come back")
            return False
        if not announced:
            print(f"== VS Code: waiting for {folder.name}'s language server to exit")
            announced = True
        time.sleep(POLL_SECONDS)
    return True


def running_in_vscode():
    """Whether this process runs in a VS Code terminal, which may belong to a window being closed.

    Closing that window kills its terminals, so the close has to happen after the command exits.
    Any VS Code terminal counts, not only one whose directory is in the worktree: a terminal can
    sit anywhere and still belong to the worktree's window.
    """
    return os.environ.get("TERM_PROGRAM") == "vscode"


def win32_windows():
    """(handle, title) of every visible top-level window; Windows only."""
    import ctypes
    from ctypes import wintypes

    user32 = ctypes.windll.user32
    found = []

    def visit(handle, _):
        if user32.IsWindowVisible(handle):
            length = user32.GetWindowTextLengthW(handle)
            if length:
                buffer = ctypes.create_unicode_buffer(length + 1)
                user32.GetWindowTextW(handle, buffer, length + 1)
                found.append((handle, buffer.value))
        return True

    user32.EnumWindows(ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)(visit), 0)
    return found


def editor_windows(folder):
    """Handles of the VS Code windows showing the folder, or None when windows cannot be listed here.

    :param folder: the workspace folder
    :return: Win32 handles on Windows, Hyprland addresses under Hyprland, else None
    """
    if os.name == "nt":
        return [
            handle
            for handle, title in win32_windows()
            if title.endswith(APP_SUFFIX) and shows_folder(title, folder)
        ]
    from .commands.review import _desktop

    if not _desktop.available():
        return None
    return [
        client["address"]
        for client in _desktop.clients()
        if client["class"].lower() in _desktop.CODE_CLASSES and shows_folder(client["title"], folder)
    ]


def close_windows(folder):
    """Close every VS Code window showing the folder and wait until they are gone.

    A window with unsaved files asks before closing; it is waited for, then reported.

    :param folder: the workspace folder
    :return: None when windows cannot be closed on this system (the caller falls back), "none"
        when no window showed the folder, "closed" once every one is confirmed gone, "open" when
        one was still there at the time limit
    """
    windows = editor_windows(folder)
    if windows is None:
        return None
    if not windows:
        return "none"
    print(f"== VS Code: closing {len(windows)} window(s) on {folder.name}")
    for window in windows:
        if os.name == "nt":
            import ctypes

            ctypes.windll.user32.PostMessageW(window, WM_CLOSE, 0, 0)
        else:
            from .commands.review import _desktop

            _desktop.hyprctl("dispatch", "closewindow", f"address:{window}")
    deadline = time.monotonic() + WINDOW_CLOSE_TIMEOUT_SECONDS
    while editor_windows(folder):
        if time.monotonic() > deadline:
            print(f"== VS Code: a window on {folder.name} did not close (unsaved files?); close it yourself")
            return "open"
        time.sleep(POLL_SECONDS)
    wait_for_workspace_to_close(folder)
    return "closed"


def remove_folder(folder):
    """Delete a worktree folder git no longer tracks, retrying while an exiting editor still holds files.

    :param folder: the worktree directory
    """
    from . import worktree

    deadline = time.monotonic() + FOLDER_REMOVE_TIMEOUT_SECONDS
    while folder.is_dir() and not (folder / ".git").exists() and time.monotonic() < deadline:
        shutil.rmtree(folder, ignore_errors=True)
        if folder.is_dir():
            time.sleep(POLL_SECONDS)
    worktree.remove_leftovers(folder)


def close_and_remove(folder, main_checkout, remove=True):
    """Close the VS Code windows on the folder, then delete it when asked.

    :param folder: the worktree directory, removed from git or about to be
    :param main_checkout: the main checkout, which the fallback switches a window to
    :param remove: delete the folder afterwards
    :return: what happened to the windows, in words for the event log
    """
    closed = close_windows(folder)
    if closed is None:
        return_to_main_checkout(folder, main_checkout)
    if remove:
        remove_folder(folder)
    return WINDOW_OUTCOMES[closed]


def close_and_remove_after_exit(folder, main_checkout, ticket):
    """Hand the close and the deletion to a detached process that starts once this one has exited.

    Run from the terminal of the window being closed, this command would be killed by the close;
    the detached process survives it.

    :param folder: the worktree directory
    :param main_checkout: the main checkout, also the detached process's directory
    :param ticket: the ticket id, for the event that reports the outcome
    """
    from . import events

    log = events.log_path().parent / CLEANUP_LOG
    log.parent.mkdir(parents=True, exist_ok=True)
    python, source = detached_runtime()
    command = [python, "-I", "-c", DETACHED_BOOTSTRAP, str(source)]
    command += [str(os.getpid()), str(folder), str(main_checkout), ticket]
    with log.open("a", encoding="utf-8") as output:
        options = {
            "stdin": subprocess.DEVNULL,
            "stdout": output,
            "stderr": subprocess.STDOUT,
            "cwd": str(main_checkout),
        }
        if os.name != "nt":
            child = subprocess.Popen(command, start_new_session=True, **options)
        else:
            # A hidden console of its own, not none: with DETACHED_PROCESS the venv launcher's real
            # python opened a Windows Terminal window that took the user's focus (2026-12-12).
            flags = CREATE_NO_WINDOW | CREATE_NEW_PROCESS_GROUP
            try:
                # Outside the terminal's job object, which VS Code may kill with the window.
                child = subprocess.Popen(command, creationflags=flags | CREATE_BREAKAWAY_FROM_JOB, **options)
            except OSError:
                child = subprocess.Popen(command, creationflags=flags, **options)
    # The process waits for this one to exit, so any exit now is a failure to start.
    try:
        code = child.wait(timeout=DETACHED_START_SECONDS)
    except subprocess.TimeoutExpired:
        print(
            f"== VS Code: the window on {folder.name} closes and its folder is deleted once land exits ({log})"
        )
        return
    outcome = f"cleanup did not start (exit {code}, see {log}); window and folder left"
    events.record("cleaned up", ticket, folder=str(folder), outcome=outcome)
    print(f"== VS Code: {folder.name}: {outcome}; close the window and delete the folder yourself")


def worktree_main_checkout(path):
    """The main checkout when the path lies in a linked worktree (``<main>/.ixd/worktrees/<name>``), else None."""
    parts = Path(path).resolve().parts
    for index in range(len(parts) - 2):
        if parts[index : index + 2] in ((".claude", "worktrees"), (".ixd", "worktrees")):
            return Path(*parts[:index])
    return None


def detached_runtime():
    """The interpreter and the directory holding ``ixd`` for the detached process.

    ``ixd`` run from a worktree's own ``.venv`` (a VS Code terminal there activates it, and its
    ``Scripts`` has ``ixd.exe``) runs that worktree's interpreter and source. Landing removes the
    worktree: its venv loses ``pyvenv.cfg`` while the running ``python.exe`` stays locked, and that
    venv launcher started again prints "No pyvenv.cfg file" and exits, so nothing closed the
    window or deleted the folder (TOOL-91). Any worktree may be going (a ticket lands several),
    so an interpreter or source in one is swapped for what outlives it: the base interpreter (the
    detached process needs the standard library only) and the ai-workspace main checkout.

    :return: (interpreter path, directory to put first on ``sys.path``)
    """
    python = sys.executable
    in_venv = sys.prefix != sys.base_prefix
    if in_venv and (worktree_main_checkout(sys.prefix) or not (Path(sys.prefix) / "pyvenv.cfg").exists()):
        python = getattr(sys, "_base_executable", None) or str(Path(sys.base_prefix) / Path(python).name)
    source = Path(__file__).resolve().parent.parent
    return python, worktree_main_checkout(source) or source


def wait_for_exit(pid):
    """Block until the process exits, or the time limit passes.

    :param pid: the process id
    """
    if os.name == "nt":
        import ctypes

        handle = ctypes.windll.kernel32.OpenProcess(SYNCHRONIZE, False, pid)
        if handle:
            ctypes.windll.kernel32.WaitForSingleObject(handle, PARENT_EXIT_TIMEOUT_SECONDS * 1000)
            ctypes.windll.kernel32.CloseHandle(handle)
        return
    deadline = time.monotonic() + PARENT_EXIT_TIMEOUT_SECONDS
    while time.monotonic() < deadline:
        try:
            os.kill(pid, 0)
        except OSError:
            return
        time.sleep(POLL_SECONDS)


def detached_cleanup(pid, folder, main_checkout, ticket):
    """The detached process: wait for land, close the windows, delete the folder, record the outcome.

    :param pid: the land process to outlive
    :param folder: the worktree directory
    :param main_checkout: the main checkout
    :param ticket: the ticket id the outcome is recorded under
    """
    from . import events

    wait_for_exit(pid)
    print(f"== {time.strftime('%Y-%m-%d %H:%M:%S')} cleaning up {folder} ({__file__} on {sys.executable})")
    windows = close_and_remove(folder, main_checkout)
    outcome = f"{windows}, {'folder left in place' if folder.exists() else 'folder deleted'}"
    events.record("cleaned up", ticket, folder=str(folder), outcome=outcome)
    print(f"== {folder.name}: {outcome}")


def started_inside(folder):
    """PIDs of VS Code processes whose working directory is the folder or below it (Linux only).

    VS Code started by ``code`` from a shell in a worktree runs from there, and every process it
    spawns later inherits that directory. Once the folder is deleted, a window opened or reloaded
    afterwards gets an extension host that cannot start its extensions: Source Control sits on
    "Scanning folder for Git repositories" for good. Only quitting VS Code fixes it.

    :param folder: the worktree directory, which may already be gone
    """
    proc = Path("/proc")
    if not proc.is_dir():
        return []
    prefix = str(folder.absolute())
    found = []
    for entry in proc.iterdir():
        if not entry.name.isdigit():
            continue
        try:
            if Path(os.readlink(entry / "exe")).name != CODE:
                continue
            cwd = os.readlink(entry / "cwd").removesuffix(" (deleted)")
        except OSError:
            continue
        if cwd == prefix or cwd.startswith(prefix + "/"):
            found.append(int(entry.name))
    return found


def return_to_main_checkout(worktree, main_checkout):
    """Point the VS Code window that shows the worktree at the main checkout, or say how to.

    :param worktree: the worktree directory, removed or about to be
    :param main_checkout: the repository's main checkout to open instead
    """
    if started_inside(worktree):
        print(
            f"== VS Code: it was started from inside {worktree.name}, so windows it opens once that "
            "folder is gone cannot load extensions (Source Control stays on 'Scanning folder for Git "
            "repositories'). Quit VS Code completely and start it again."
        )
    action, why = plan_return(worktree, main_checkout)
    if action == "none":
        return
    if action == "manual":
        print(f"== VS Code: switch the window on {worktree.name} to {main_checkout} yourself ({why})")
        return
    result = run_code(["--reuse-window", str(main_checkout)], main_checkout)
    if result is None or result.returncode != 0:
        reason = "no answer" if result is None else (result.stderr or result.stdout).strip()
        print(f"== VS Code: `{CODE} -r {main_checkout}` failed: {reason}")
        return
    print(f"== VS Code: switched the {worktree.name} window to {main_checkout} ({why})")
    wait_for_workspace_to_close(worktree)


if __name__ == "__main__":
    detached_cleanup(int(sys.argv[1]), Path(sys.argv[2]), Path(sys.argv[3]), sys.argv[4])
