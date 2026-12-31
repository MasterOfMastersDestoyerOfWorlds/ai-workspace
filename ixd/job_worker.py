"""Standalone Unix SSH worker. The SSH stdin pipe owns the lock and process group."""

import hashlib
import json
import os
from pathlib import Path
import re
import select
import signal
import shutil
import subprocess
import sys
import tempfile


def digest(root):
    result = hashlib.sha256()
    for file in sorted(root.rglob("*")):
        if file.is_symlink():
            raise ValueError(f"Unexpected link: {file}")
        if file.is_file():
            result.update(file.relative_to(root).as_posix().encode() + b"\0")
            result.update(hashlib.sha256(file.read_bytes()).digest())
    return result.hexdigest()


def main():
    import fcntl

    root = Path(sys.argv[1])
    root.mkdir(parents=True, exist_ok=True, mode=0o700)
    lock = (root.parent / "lock").open("a")
    while True:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            break
        except BlockingIOError:
            if select.select([sys.stdin], [], [], 1)[0]:
                sys.exit("Client left the queue")
    for tool in ("java", "javac", "mvn", "uv", "rsync"):
        if not shutil.which(tool):
            sys.exit(f"Missing {tool} on PATH")
    version = subprocess.check_output(["mvn", "-v"], text=True)
    java = re.search(r"Java version: (\d+)", version)
    if not java or int(java.group(1)) < 25:
        sys.exit(f"Expected Maven on JDK 25 or later: {version}")
    if not (Path.home() / ".m2/repository/IXDAR/autofix-tool/0.0.1/autofix-tool-0.0.1.jar").is_file():
        sys.exit("Missing autofix-tool. Run ixd setup on host.")
    os.chdir(root)
    source = Path("inputs")
    source.mkdir(exist_ok=True)
    print("ready", flush=True)
    request = json.loads(input())
    if digest(source) != request["digest"]:
        sys.exit("Source mismatch after rsync")
    with tempfile.TemporaryDirectory(dir=".") as temporary:
        execute(request, source, Path(temporary))


def execute(request, source, temporary):
    job = temporary / "run"
    output = temporary / "result"
    shutil.copytree(source, job)
    os.environ["IXDAR_ASSET_REPO_ROOT"] = str((job / "audio").resolve())
    (job / "tmp").mkdir()
    output.mkdir()
    with (output / "job.log").open("wb") as log:
        process = subprocess.Popen(
            request["command"],
            cwd=job,
            stdout=log,
            stderr=subprocess.STDOUT,
            stdin=subprocess.DEVNULL,
            start_new_session=True,
        )
        try:
            while process.poll() is None:
                if select.select([sys.stdin], [], [], 0.5)[0]:
                    sys.exit("Client disconnected")
        finally:
            if process.poll() is None:
                try:
                    os.killpg(process.pid, signal.SIGKILL)
                except ProcessLookupError:
                    pass
                process.wait()
    for relative in request["outputs"]:
        path = job / relative
        if path.exists():
            (output / relative).parent.mkdir(parents=True, exist_ok=True)
            path.rename(output / relative)
    print(json.dumps([request["id"], process.returncode, digest(output), temporary.name]), flush=True)
    sys.stdin.readline()


if __name__ == "__main__":
    main()
