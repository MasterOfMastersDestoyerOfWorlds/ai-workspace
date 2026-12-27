"""Serve cached review pages for both ixd review and chat links."""

import http.client
import os
import subprocess
import sys
import time

from . import paths

PORT = 8790
ORIGIN = f"http://localhost:{PORT}"


def detached(command, cwd):
    """Starts a command with no window, outside the caller's process group and, where allowed, job."""
    options = {
        "cwd": str(cwd),
        "stdin": subprocess.DEVNULL,
        "stdout": subprocess.DEVNULL,
        "stderr": subprocess.DEVNULL,
        "close_fds": True,
    }
    if os.name != "nt":
        subprocess.Popen(command, start_new_session=True, **options)
        return
    # CREATE_NO_WINDOW gives the child a hidden console its own children inherit. DETACHED_PROCESS
    # left it with none, so the venv launcher's real python opened a Windows Terminal window that
    # took the user's keyboard focus (2026-12-12).
    flags = subprocess.CREATE_NO_WINDOW | subprocess.CREATE_NEW_PROCESS_GROUP
    try:
        subprocess.Popen(command, creationflags=flags | subprocess.CREATE_BREAKAWAY_FROM_JOB, **options)
    except OSError:
        subprocess.Popen(command, creationflags=flags, **options)


def ready():
    """Recognize the review server, including instances started by the original chat hook."""
    connection = http.client.HTTPConnection("127.0.0.1", PORT, timeout=1)
    try:
        connection.request("GET", "/")
        response = connection.getresponse()
        if response.status != 404 or not response.read(64).startswith(b"no such review page;"):
            raise OSError(f"Another service is listening on {ORIGIN}")
        return True
    except ConnectionRefusedError:
        return False
    except http.client.HTTPException as error:
        raise OSError(f"Invalid response from {ORIGIN}") from error
    finally:
        connection.close()


def page_url(page):
    """Wait for the listener before handing the browser a URL."""
    if not ready():
        page.parent.mkdir(parents=True, exist_ok=True)
        script = paths.WORKSPACE_ROOT / "hooks" / "review_server.py"
        detached([sys.executable, str(script), str(PORT), str(page.parent)], page.parent)
        deadline = time.monotonic() + 5
        while not ready():
            if time.monotonic() >= deadline:
                raise OSError(f"Review server did not start at {ORIGIN}")
            time.sleep(0.05)
    return f"{ORIGIN}/{page.name}"
