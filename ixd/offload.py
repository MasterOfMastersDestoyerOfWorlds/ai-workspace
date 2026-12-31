"""Run the Ixdar reactor over SSH with a host-wide lease and checked transfers."""

import hashlib
from dataclasses import dataclass
import json
import os
from pathlib import Path
import re
import shlex
import shutil
import subprocess
import tempfile
import time
import uuid

from . import job_worker, machine

KEYS = {"build-host": "buildHost", "test-host": "testHost"}
SSH = ["ssh", *machine.SSH_OPTIONS, "-o", "ServerAliveInterval=10", "-o", "ServerAliveCountMax=3"]
GENERATED = ["ARCHITECTURE.md", "docs/mesh-node-catalog.json", "ixdar_automation_cli/automation_routes.json"]
APP = "ixdar-app/target/"
OUTPUTS = {
    "build": ["annotations/target/classes", APP + "classes", APP + "generated-sources", *GENERATED],
    "test": [APP + "surefire-reports", "annotations/target/surefire-reports"],
    "web": [APP + "teavm-build.log", APP + "teavm"],
}


@dataclass
class Result:
    returncode: int
    stdout: str
    reports: tuple
    stderr: str = ""


def validate(value):
    if not re.fullmatch(r"(?:[\w][\w.-]*@)?[\w][\w.-]*", value, re.ASCII):
        raise SystemExit(f"Invalid SSH destination {value!r}")
    return value


def destination(key, flag=""):
    return validate(
        flag
        or os.getenv("IXD_" + key.upper().replace("-", "_"))
        or machine.machine_config().get(KEYS[key], "local")
    )


def inputs(path):
    """Select reactor inputs directly from disk, including files Git has never seen."""
    for name in (
        "pom.xml",
        "annotations/pom.xml",
        "ixdar-app/pom.xml",
        "ARCHITECTURE.md",
        "pyproject.toml",
        "uv.lock",
        "README.md",
        "docs/mesh-node-catalog.json",
    ):
        if (path / name).is_file():
            yield path / name, Path(name)
    for name in ("annotations/src", "ixdar-app/src", "ixdar-app/test", "ixdar_automation_cli", ".mvn"):
        for file in (path / name).rglob("*"):
            if not file.is_file() or "__pycache__" in file.parts:
                continue
            if name == "ixdar_automation_cli" and file.suffix not in (".py", ".json"):
                continue
            if any(part.startswith(".") for part in file.relative_to(path / name).parts):
                continue
            if file.suffix not in (".java", ".py") and re.search(
                r"(credential|secret|password|^id_(rsa|ed25519)|settings\.xml|\.dslnotes|\.(pem|key|p12|jks|pyc)$)",
                file.name,
                re.I,
            ):
                continue
            yield file, file.relative_to(path)
    assets = Path(os.getenv("IXDAR_ASSET_REPO_ROOT") or path.parent / "IxdarAssets")
    for folder in ("Music", "Sfx"):
        for file in (assets / folder).rglob("*.wav"):
            yield file, Path("audio") / file.relative_to(assets)


def fingerprint(path, stage=None):
    result = hashlib.sha256()
    for file, relative in sorted(inputs(path), key=lambda pair: pair[1]):
        if file.is_symlink() or file.resolve() != file.absolute():
            raise SystemExit(f"Cannot sync linked input {file}")
        target = file
        if stage:
            target = stage / relative
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(file, target)
        result.update(relative.as_posix().encode() + b"\0")
        result.update(hashlib.sha256(target.read_bytes()).digest())
    return result.hexdigest()


def unchanged(path, expected):
    if expected and fingerprint(path) != expected:
        raise SystemExit(f"Inputs changed during verification in {path}. Retry on a stable checkout.")


def transfer(host, path, command, kind, stage):
    """Hold one SSH session from before rsync through receipt of the verified output."""
    source = stage / "inputs"
    expected = fingerprint(path, source)
    identity = hashlib.sha256(str(path.resolve()).encode()).hexdigest()[:24]
    remote = f".cache/ixd/jobs/{identity}"
    worker = Path(job_worker.__file__).read_text(encoding="utf-8")
    script = (
        "export PATH=/opt/homebrew/bin:/usr/local/bin:$HOME/.local/bin:$PATH; exec python3 -u -c "
        + shlex.quote(worker)
        + " "
        + remote
    )
    rsync = ["rsync", "-rt", "-e", shlex.join(SSH)]
    request = {"command": command, "outputs": OUTPUTS[kind], "digest": expected, "id": uuid.uuid4().hex}
    with subprocess.Popen(
        [*SSH, host, script], stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True
    ) as process:
        try:
            if process.stdout.readline().strip() != "ready":
                raise ValueError("SSH worker did not start")
            subprocess.run(
                [*rsync, "--delete", "--checksum", f"{source}/", f"{host}:{remote}/inputs/"], check=True
            )
            print(json.dumps(request), file=process.stdin, flush=True)
            reply = process.stdout.readline()
            if not reply:
                raise ValueError("SSH worker stopped before returning results")
            token, status, checksum, directory = json.loads(reply)
            if token != request["id"] or not re.fullmatch(r"tmp\w+", directory):
                raise ValueError("Unexpected job identifier")
            result = stage / "result"
            subprocess.run([*rsync, f"{host}:{remote}/{directory}/result/", str(result)], check=True)
            if job_worker.digest(result) != checksum:
                raise ValueError("Incomplete job output")
        finally:
            process.stdin.close()
    if process.returncode:
        raise ValueError(f"SSH exited {process.returncode}")
    unchanged(path, expected)
    return status, result, expected


def prepare_launch(path, stage):
    # Resolve local platform natives without invoking any compile lifecycle phase.
    subprocess.run(
        ["mvn", "-q", "dependency:build-classpath", "-Dmdep.outputFile=target/CP"], cwd=stage, check=True
    )
    cp = stage / APP / "CP"
    entries = [str(path / "annotations/target/classes")]
    entries.extend(
        item
        for item in cp.read_text().strip().split(os.pathsep)
        if "/IXDAR/annotations/" not in item.replace("\\", "/")
    )
    if len(entries) < 2 or not all(Path(item).is_file() for item in entries[1:]):
        raise ValueError("Incomplete local dependency classpath")
    return os.pathsep.join(entries)


def publish(path, stage, result, kind, status, expected, extra):
    log = path / "tmp" / ("remote-extra.log" if extra else f"remote-{kind}.log")
    shutil.copyfile(result / "job.log", log)
    print(f"== log: {log}")
    if not status and kind == "build":
        for module in ("annotations", "ixdar-app"):
            if not any((result / module / "target/classes").rglob("*.class")):
                raise ValueError(f"No classes for {module}")
        for name in GENERATED:
            if (
                not (result / name).is_file()
                or not (path / name).is_file()
                or (result / name).read_bytes() != (path / name).read_bytes()
            ):
                raise ValueError(f"Stale generated file {name}. Regenerate locally and retry.")
        cp = prepare_launch(path, stage / "inputs")
        unchanged(path, expected)
        (path / APP / "ixdar-cli-build.json").unlink(missing_ok=True)
    if kind == "test" and not status and not list((result / APP / "surefire-reports").glob("TEST-*.xml")):
        raise ValueError("Missing Surefire results")
    if kind == "web" and not (result / APP / "teavm-build.log").is_file():
        raise ValueError(log.read_text(errors="replace")[-2000:])
    if kind == "web" and not status and not (result / APP / "teavm/ixdar/classes.js").is_file():
        raise ValueError("Missing TeaVM bundle")
    if not status or kind != "build":
        for name in OUTPUTS[kind]:
            if name in GENERATED:
                continue
            target = path / name
            target.parent.mkdir(parents=True, exist_ok=True)
            if extra and target.is_dir():
                if (result / name).exists():
                    shutil.copytree(result / name, target, dirs_exist_ok=True)
                continue
            if target.is_dir():
                shutil.rmtree(target)
            else:
                target.unlink(missing_ok=True)
            if (result / name).exists():
                shutil.move(result / name, target)
    if not status and kind == "build":
        (path / APP / "CP").write_text(cp)
        stamp = (
            "from ixdar_automation_cli.build_state import build_inputs\n"
            "import json,time\n"
            "print(json.dumps(dict(inputs=build_inputs('.'),built=time.time(),mode='remote')))"
        )
        data = subprocess.check_output(["uv", "run", "python", "-c", stamp], cwd=path, text=True)
        unchanged(path, expected)
        (path / APP / "ixdar-cli-build.json").write_text(data)
    return log


def run(path, host, kind, command):
    """Never substitute a local build after a failed or interrupted SSH job."""
    path = path.resolve()
    host = validate(host)
    started = time.monotonic()
    print(f"== {kind} on {host}: {shlex.join(command)}", flush=True)
    tmp = path / "tmp"
    tmp.mkdir(exist_ok=True)
    try:
        with tempfile.TemporaryDirectory(dir=tmp) as folder:
            stage = Path(folder)
            status, result, expected = transfer(host, path, command, kind, stage)
            reports = tuple(
                path / file.relative_to(result)
                for file in result.glob("*/target/surefire-reports/TEST-*.xml")
            )
            extra = kind == "test" and any(arg.startswith("-Dtest=") for arg in command)
            log = publish(path, stage, result, kind, status, expected, extra)
            output = log.read_text(errors="replace")
            if status and kind != "web":
                raise SystemExit(f"{kind} failed on {host} (exit {status}). See {log}\n{output[-3000:]}")
            return Result(status, output, reports)
    except (OSError, ValueError, subprocess.SubprocessError) as error:
        raise SystemExit(
            f"{kind} failed on {host}: {error}. Check ssh {host}, rsync and ixd setup on {host}, then retry."
        ) from error
    finally:
        print(f"== {host} {kind} including sync: {time.monotonic()-started:.1f}s")
