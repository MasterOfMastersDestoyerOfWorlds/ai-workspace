"""The steps `ixd setup` runs to prepare a machine.

  1. repositories  clone each entry of repos.json into REPO_HOME, skipping what is present
  2. commands      uv tool install --editable . for `ixd`, uv sync for the hook environment, and
                   difftastic (`difft`), the difftool `ixd wt new` sets, from brew, winget, scoop
                   or cargo
  3. REPO_HOME     .claude/settings.local.json for Claude sessions and hooks, and the shell profile
                   (bash, zsh, fish) or the user environment on Windows
  4. blender       find_blender() (PATH, Steam libraries, standard install folders), its folder
                   added to the user PATH (registry on Windows, the shell profile elsewhere), and
                   BLENDER=<exe> in .claude/settings.local.json for sessions started earlier
  5. autofix       mvn install of the checkstyle artifact Ixdar's build and the edit hook need
  6. repo key      on an Omarchy desktop, the Hyprland key that opens the `ixd repo` list
                   (hyprland_key.py)

Every step is idempotent, so rerunning after a partial failure is safe. Works on Linux, macOS and
Windows.

`ixd setup --scene-host user@machine` is a separate step: it records the machine Ixdar scene JVMs
run on in ~/.config/ixd/machine.json (per machine, never tracked), after one ssh call proves the
host answers and reports its Java; `ixd wt new` copies it into each new Ixdar worktree.
"""

import json
import os
import platform
import re
import shutil
import subprocess
from datetime import datetime, timezone
from pathlib import Path

from . import hyprland_key
from .paths import MANIFEST, REPO_HOME_VARIABLE, WORKSPACE_ROOT, repo_home

LOCAL_SETTINGS = WORKSPACE_ROOT / ".claude" / "settings.local.json"

AUTOFIX_ARTIFACT = Path.home() / ".m2" / "repository" / "IXDAR" / "autofix-tool"

SHELL_PROFILES = {"zsh": ".zshenv", "bash": ".bashrc", "sh": ".profile"}

MACHINE_CONFIG = Path.home() / ".config" / "ixd" / "machine.json"
SCENE_HOST_KEY = "sceneHost"
LOCAL_SCENES = "local"
SSH_OPTIONS = ["-o", "BatchMode=yes", "-o", "ConnectTimeout=10", "-o", "LogLevel=ERROR"]
# One round trip: the host's home, then the first line of each Java it has (macOS lists them all).
SCENE_HOST_PROBE = (
    'echo "$HOME"; if [ -x /usr/libexec/java_home ]; then /usr/libexec/java_home -V 2>&1 | '
    "grep -E '^ +[0-9]' | sed 's/^ *//'; else java -version 2>&1 | head -1; fi"
)


def machine_config(path=MACHINE_CONFIG):
    """This machine's ixd settings, empty when none were recorded.

    :param path: the config file
    :return: the decoded settings
    """
    if not path.is_file():
        return {}
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except ValueError:
        raise SystemExit(f"{path} is not valid JSON; fix or remove it") from None


def configured_scene_host(path=MACHINE_CONFIG):
    """The ``user@machine`` Ixdar scenes run on, or "" when they run locally.

    :param path: the config file
    :return: the ssh destination
    """
    return machine_config(path).get(SCENE_HOST_KEY, "")


def java_major(line):
    """The major version a Java version line names, such as 25 for '25.0.5 (arm64) ...'.

    :param line: one line of ``java_home -V`` or ``java -version``
    :return: the major version, or 0 when the line names none
    """
    match = re.search(r'(?:^|"|version ")(\d+)', line)
    return int(match.group(1)) if match else 0


def local_java_major():
    """The major version of the ``java`` on this machine's PATH, or 0 without one."""
    if not shutil.which("java"):
        return 0
    result = subprocess.run(["java", "-version"], capture_output=True, text=True)
    return java_major((result.stderr or result.stdout).strip().splitlines()[0])


def record_scene_host(host, dry_run, path=MACHINE_CONFIG):
    """Record the machine Ixdar scene JVMs run on, after proving ssh reaches it; "local" clears it.

    The one ssh call also lists the host's Java runtimes, and a host without this machine's Java
    major version is named: Ixdar compiles for that release, so an older host Java cannot load the
    classes, and a newer one runs them but is not the runtime they were tested on.

    :param host: ``user@machine`` or an ssh alias, or "local"
    :param dry_run: print what would be recorded without writing it
    :param path: the config file
    :return: the exit code: 1 when the host cannot be reached, else 0
    """
    print("== scene host")
    settings = machine_config(path)
    if host == LOCAL_SCENES:
        settings.pop(SCENE_HOST_KEY, None)
        print(f"  {path}: scenes run locally; worktrees made from now on get no tmp/scene-host.json")
    else:
        probe = subprocess.run(
            ["ssh", *SSH_OPTIONS, host, SCENE_HOST_PROBE], capture_output=True, text=True, timeout=60
        )
        if probe.returncode != 0:
            print(f"  ssh {host} failed ({(probe.stderr or probe.stdout).strip()}); nothing recorded")
            return 1
        home, *javas = probe.stdout.strip().splitlines()
        print(f"  ssh {host}: reached, home {home}")
        wanted = local_java_major()
        majors = [java_major(line) for line in javas]
        for line in javas:
            print(f"  host java: {line}")
        if wanted and wanted not in majors:
            newer = [major for major in majors if major > wanted]
            print(
                f"  host has no Java {wanted} (this machine's); "
                + (
                    f"Java {min(newer)} runs the classes, but install {wanted} to match"
                    if newer
                    else "scenes will not start there until it is installed"
                )
            )
        settings[SCENE_HOST_KEY] = host
        print(f"  {path}: {SCENE_HOST_KEY} = {host}; Ixdar worktrees made from now on run scenes there")
    if not dry_run:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(settings, indent=2) + "\n", encoding="utf-8")
    return 0


def load_manifest(path=MANIFEST):
    """The repositories under REPO_HOME: name -> {url, branch}; a repository with no remote has no url."""
    with open(path, encoding="utf-8") as handle:
        manifest = json.load(handle)
    for name, entry in manifest.items():
        if not isinstance(entry, dict):
            raise SystemExit(f"{path}: entry {name!r} must be an object")
        entry.setdefault("branch", "main")
    return manifest


def run(command, cwd=None, dry_run=False):
    """Runs one command, echoing it first; a failure ends setup with the command's output."""
    print("  $ " + " ".join(str(part) for part in command))
    if dry_run:
        return
    result = subprocess.run([str(part) for part in command], cwd=cwd, capture_output=True, text=True)
    if result.returncode != 0:
        raise SystemExit(f"failed ({result.returncode}):\n{(result.stderr or result.stdout).strip()[-3000:]}")


def remote_url(checkout):
    """The origin url of a checkout, read from its config so no git command is needed."""
    config = checkout / ".git" / "config"
    if not config.is_file():
        return ""
    url = ""
    in_origin = False
    for line in config.read_text(encoding="utf-8", errors="replace").splitlines():
        stripped = line.strip()
        if stripped.startswith("["):
            in_origin = stripped == '[remote "origin"]'
        elif in_origin and stripped.startswith("url"):
            url = stripped.split("=", 1)[1].strip()
    return url


def same_repository(left, right):
    """Two remote urls name the same repository when they agree ignoring scheme and .git."""

    def key(url):
        rest = url.lower().rstrip("/").removesuffix(".git").split("://", 1)[-1]
        return rest.split("@", 1)[-1].replace(":", "/", 1)

    return bool(left) and key(left) == key(right)


def fetch_repository(target, dry_run):
    """Fetches from origin; returns True on success, False when the remote is unreachable."""
    print(f"  $ git -C {target} fetch --quiet origin")
    if dry_run:
        return True
    result = subprocess.run(
        ["git", "-C", str(target), "fetch", "--quiet", "origin"],
        capture_output=True,
        text=True,
    )
    return result.returncode == 0


def clone_repositories(home, manifest, dry_run):
    """Clones every manifest entry that has no checkout under home; fetches present ones."""
    print(f"== repositories under {home}")
    for name, entry in manifest.items():
        target = home / name
        if (target / ".git").exists():
            if fetch_repository(target, dry_run):
                print(f"  {name}: present")
            else:
                print(f"  {name}: present but fetch failed — remote may be unreachable or needs credentials")
            continue
        if not entry.get("url"):
            print(f"  {name}: not present, and it has no remote to clone from; copy it to {target} by hand")
            continue
        elsewhere = Path.home() / name
        if elsewhere != target and same_repository(remote_url(elsewhere), entry["url"]):
            print(
                f"  {name}: already cloned at {elsewhere}; move or symlink it to {target} (not cloning twice)"
            )
            continue
        run(["git", "clone", "--branch", entry["branch"], entry["url"], target], dry_run=dry_run)


def install_tools(dry_run):
    """Install `ixd` on PATH and create the environment the hooks run in.

    :param dry_run: print the commands without running them
    """
    print("== tools")
    if shutil.which("uv") is None:
        print("  uv is not installed; get it from https://docs.astral.sh/uv/ and rerun")
        return
    run(["uv", "tool", "install", "--editable", "--reinstall", WORKSPACE_ROOT], dry_run=dry_run)
    run(["uv", "sync", "--project", WORKSPACE_ROOT], dry_run=dry_run)
    install_difftastic(dry_run)


# (package manager, install command) in the order they are tried; the first one on PATH installs.
DIFFTASTIC_INSTALLERS = (
    ("brew", ["brew", "install", "difftastic"]),
    ("winget", ["winget", "install", "--exact", "--id", "Wilfred.difftastic"]),
    ("scoop", ["scoop", "install", "difftastic"]),
    ("cargo", ["cargo", "install", "--locked", "difftastic"]),
)
# Distribution packages need root, so setup prints the command instead of running it.
DIFFTASTIC_ROOT_INSTALLERS = (
    ("pacman", "sudo pacman -S --needed difftastic"),
    ("dnf", "sudo dnf install difftastic"),
    ("apt-get", "sudo apt-get install difftastic"),
)


def install_difftastic(dry_run):
    """Install difftastic (``difft``), the structural diff ``ixd wt new`` makes the git difftool.

    It is a Rust binary, not a Python package, so it comes from the platform's package manager:
    Homebrew, winget or scoop, else ``cargo install``. A distribution package needs root, so for
    pacman, dnf or apt the command is printed for the user to run.

    :param dry_run: print the command without running it
    """
    if shutil.which("difft"):
        print("  difftastic: installed")
        return
    for tool, command in DIFFTASTIC_INSTALLERS:
        if shutil.which(tool):
            run(command, dry_run=dry_run)
            return
    for tool, command in DIFFTASTIC_ROOT_INSTALLERS:
        if shutil.which(tool):
            print(
                f"  difftastic: not installed; run `{command}` (needs root); worktrees made after it get it"
            )
            return
    print("  difftastic: no package manager found; see https://difftastic.wilfred.me.uk/installation.html")


def write_local_settings(home, dry_run, path=LOCAL_SETTINGS):
    """Records REPO_HOME in .claude/settings.local.json, keeping whatever else is there."""
    settings = {}
    if path.is_file():
        try:
            settings = json.loads(path.read_text(encoding="utf-8"))
        except ValueError:
            raise SystemExit(f"{path} is not valid JSON; fix or remove it") from None
    env = settings.setdefault("env", {})
    if env.get(REPO_HOME_VARIABLE) == str(home):
        print(f"  {path.name}: {REPO_HOME_VARIABLE} already {home}")
        return
    env[REPO_HOME_VARIABLE] = str(home)
    print(f"  {path.name}: env.{REPO_HOME_VARIABLE} = {home}")
    if not dry_run:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(settings, indent=2) + "\n", encoding="utf-8")


def profile_line(home):
    return f'export {REPO_HOME_VARIABLE}="{home}"'


def update_profile(path, home, dry_run):
    """Adds or replaces the export line in a POSIX shell profile, leaving other lines alone."""
    wanted = profile_line(home)
    lines = path.read_text(encoding="utf-8").splitlines() if path.is_file() else []
    kept = [line for line in lines if not line.startswith(f"export {REPO_HOME_VARIABLE}=")]
    if wanted in lines and len(kept) == len(lines) - 1:
        print(f"  {path}: already exports {REPO_HOME_VARIABLE}")
        return
    print(f"  {path}: {wanted}")
    if not dry_run:
        path.write_text("\n".join(kept + [wanted]) + "\n", encoding="utf-8")


PATH_ENV_LINE = '. "$HOME/.local/bin/env"'


def ensure_local_bin_on_path(path, dry_run):
    """Adds a line sourcing ~/.local/bin/env to a POSIX shell profile if not already present.

    uv installs tools into ~/.local/bin; non-interactive shells (ssh, agents) read ~/.zshenv but
    not ~/.zshrc, so PATH misses the directory unless this file is sourced.

    :param path: the profile file to update (typically ~/.zshenv)
    :param dry_run: print without writing
    """
    lines = path.read_text(encoding="utf-8").splitlines() if path.is_file() else []
    if PATH_ENV_LINE in lines:
        print(f"  {path}: ~/.local/bin/env already sourced")
        return
    print(f"  {path}: {PATH_ENV_LINE}")
    if not dry_run:
        path.write_text("\n".join(lines + [PATH_ENV_LINE]) + "\n", encoding="utf-8")


def configure_shell(home, dry_run):
    """Makes REPO_HOME visible to new terminals, so wt and land see the same value as Claude."""
    if platform.system() == "Windows":
        run(["setx", REPO_HOME_VARIABLE, str(home)], dry_run=dry_run)
        return
    shell = os.path.basename(os.environ.get("SHELL", "bash"))
    if shell == "fish":
        run(["fish", "-c", f"set -Ux {REPO_HOME_VARIABLE} '{home}'"], dry_run=dry_run)
        return
    profile_path = Path.home() / SHELL_PROFILES.get(shell, ".profile")
    update_profile(profile_path, home, dry_run)
    if shell == "zsh":
        ensure_local_bin_on_path(Path.home() / ".zshenv", dry_run)


def autofix_head_timestamp(autofix):
    """Returns the commit timestamp of HEAD in the autofix checkout, or None on failure."""
    result = subprocess.run(
        ["git", "-C", str(autofix), "log", "-1", "--format=%ct"],
        capture_output=True,
        text=True,
    )
    if result.returncode != 0 or not result.stdout.strip():
        return None
    return datetime.fromtimestamp(int(result.stdout.strip()), tz=timezone.utc)


def artifact_jar_mtime(artifact_dir):
    """Returns the mtime of the newest jar in the artifact directory, or None when absent."""
    jars = list(artifact_dir.rglob("*.jar"))
    if not jars:
        return None
    return datetime.fromtimestamp(max(j.stat().st_mtime for j in jars), tz=timezone.utc)


BLENDER_NAME = "blender.exe" if platform.system() == "Windows" else "blender"
BLENDER_VARIABLE = "BLENDER"
BLENDER_MARK = "# ai-workspace: blender"


def steam_roots():
    """The Steam installs that exist on this machine, from environment variables and the home directory."""
    system = platform.system()
    if system == "Windows":
        bases = [os.environ.get("ProgramFiles(x86)"), os.environ.get("ProgramFiles")]
        candidates = [Path(base) / "Steam" for base in bases if base]
    elif system == "Darwin":
        candidates = [Path.home() / "Library" / "Application Support" / "Steam"]
    else:
        candidates = [Path.home() / ".steam" / "steam", Path.home() / ".local" / "share" / "Steam"]
    return [root for root in candidates if root.is_dir()]


def steam_libraries(root):
    """A Steam install and every library folder its libraryfolders.vdf lists."""
    libraries = [root]
    vdf = root / "steamapps" / "libraryfolders.vdf"
    if vdf.is_file():
        for match in re.finditer(r'"path"\s+"([^"]+)"', vdf.read_text(encoding="utf-8", errors="replace")):
            libraries.append(Path(match.group(1).replace("\\\\", "\\")))
    return libraries


def blender_candidates():
    """Directories that may hold the Blender executable, most specific first."""
    system = platform.system()
    found = []
    for root in steam_roots():
        for library in steam_libraries(root):
            found.append(library / "steamapps" / "common" / "Blender")
    if system == "Windows":
        program_files = os.environ.get("ProgramFiles")
        if program_files:
            found += sorted(
                (Path(program_files) / "Blender Foundation").glob("Blender *"),
                key=lambda path: [int(part) for part in re.findall(r"\d+", path.name)],
                reverse=True,
            )
    elif system == "Darwin":
        found.append(Path("/Applications/Blender.app/Contents/MacOS"))
    else:
        found.append(Path("/snap/bin"))
        found += sorted(Path("/opt").glob("blender*"), reverse=True)
    return found


def find_blender():
    """The Blender executable: on PATH, else in a standard install place; None when absent."""
    on_path = shutil.which("blender")
    if on_path:
        return Path(on_path)
    for directory in blender_candidates():
        candidate = directory / BLENDER_NAME
        if candidate.is_file():
            return candidate
    return None


def same_directory(left, right):
    return os.path.normcase(os.path.normpath(os.path.expandvars(str(left)))) == os.path.normcase(
        os.path.normpath(os.path.expandvars(str(right)))
    )


def add_to_windows_user_path(directory, dry_run):
    """Appends directory to HKCU\\Environment Path as REG_EXPAND_SZ, keeping every entry, then broadcasts."""
    import ctypes
    import winreg

    with winreg.OpenKey(
        winreg.HKEY_CURRENT_USER, "Environment", 0, winreg.KEY_READ | winreg.KEY_WRITE
    ) as key:
        try:
            current, kind = winreg.QueryValueEx(key, "Path")
        except FileNotFoundError:
            current, kind = "", winreg.REG_EXPAND_SZ
        entries = [entry for entry in current.split(";") if entry]
        if any(same_directory(entry, directory) for entry in entries):
            print(f"  user PATH: already has {directory}")
            return
        print(f"  user PATH: add {directory}")
        if dry_run:
            return
        winreg.SetValueEx(key, "Path", 0, kind, ";".join(entries + [str(directory)]))
    ctypes.windll.user32.SendMessageTimeoutW(
        0xFFFF, 0x001A, 0, "Environment", 0x2, 5000, ctypes.byref(ctypes.c_ulong())
    )


def add_to_profile_path(path, directory, dry_run):
    """Adds or replaces our PATH line in a POSIX shell profile, leaving other lines alone."""
    wanted = f'export PATH="$PATH:{directory}" {BLENDER_MARK}'
    lines = path.read_text(encoding="utf-8").splitlines() if path.is_file() else []
    kept = [line for line in lines if not line.endswith(BLENDER_MARK)]
    if lines == kept + [wanted]:
        print(f"  {path}: already has {directory} on PATH")
        return
    print(f"  {path}: {wanted}")
    if not dry_run:
        path.write_text("\n".join(kept + [wanted]) + "\n", encoding="utf-8")


def configure_blender_path(directory, dry_run):
    """Puts the Blender folder on the user's PATH for new terminals and processes."""
    if platform.system() == "Windows":
        add_to_windows_user_path(directory, dry_run)
        return
    shell = os.path.basename(os.environ.get("SHELL", "bash"))
    if shell == "fish":
        run(["fish", "-c", f"fish_add_path '{directory}'"], dry_run=dry_run)
        return
    add_to_profile_path(Path.home() / SHELL_PROFILES.get(shell, ".profile"), directory, dry_run)


def write_blender_setting(executable, dry_run, path=LOCAL_SETTINGS):
    """Records BLENDER in .claude/settings.local.json so a session started earlier finds it."""
    settings = {}
    if path.is_file():
        try:
            settings = json.loads(path.read_text(encoding="utf-8"))
        except ValueError:
            raise SystemExit(f"{path} is not valid JSON; fix or remove it") from None
    env = settings.setdefault("env", {})
    if env.get(BLENDER_VARIABLE) == str(executable):
        print(f"  {path.name}: {BLENDER_VARIABLE} already {executable}")
        return
    env[BLENDER_VARIABLE] = str(executable)
    print(f"  {path.name}: env.{BLENDER_VARIABLE} = {executable}")
    if not dry_run:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(settings, indent=2) + "\n", encoding="utf-8")


def install_blender(no_shell, dry_run):
    """Finds Blender, puts its folder on PATH and records BLENDER for Claude sessions."""
    print("== blender")
    executable = find_blender()
    if executable is None:
        print("  blender not found; install it from https://www.blender.org/download/ or Steam, then rerun")
        return
    print(f"  found {executable}")
    write_blender_setting(executable, dry_run)
    if not no_shell:
        configure_blender_path(executable.parent, dry_run)


def install_autofix(home, dry_run):
    """Builds the checkstyle artifact into ~/.m2, reinstalling when the checkout is newer."""
    print("== autofix artifact")
    autofix = home / "autofix"
    if not (autofix / "pom.xml").is_file():
        print("  no autofix checkout; skipped")
        return
    if shutil.which("mvn") is None:
        print("  mvn is not on PATH; run `mvn -q install -DskipTests` in autofix once it is")
        return
    if AUTOFIX_ARTIFACT.is_dir():
        head_time = autofix_head_timestamp(autofix)
        jar_time = artifact_jar_mtime(AUTOFIX_ARTIFACT)
        if head_time and jar_time and jar_time >= head_time:
            print(f"  installed in {AUTOFIX_ARTIFACT} (up to date, HEAD {head_time.date()})")
            return
        if head_time and jar_time:
            print(f"  stale: artifact {jar_time.date()} < checkout HEAD {head_time.date()}; reinstalling")
        else:
            print(f"  installed in {AUTOFIX_ARTIFACT}; could not compare timestamps, reinstalling")
    run(["mvn", "-q", "install", "-DskipTests"], cwd=autofix, dry_run=dry_run)


def prepare(
    given_home="",
    dry_run=False,
    no_shell=False,
    no_tools=False,
    no_maven=False,
    no_blender=False,
    no_desktop=False,
    repo_key=hyprland_key.DEFAULT_KEY,
):
    """Prepare this machine, running the steps in the module docstring.

    :param given_home: where the repositories should live, or empty for the default
    :param dry_run: print every step without running it
    :param no_shell: leave the shell profile and the user environment alone
    :param no_tools: skip installing the commands and syncing the environment
    :param no_maven: skip installing the autofix artifact
    :param no_blender: skip finding Blender and putting it on PATH
    :param no_desktop: skip binding the repository key
    :param repo_key: the Hyprland key that opens the repository list
    :return: the exit code, always zero when nothing raised
    """
    home = Path(os.path.expanduser(given_home)).resolve() if given_home else repo_home()
    print(f"{REPO_HOME_VARIABLE} = {home}" + (" (dry run)" if dry_run else ""))
    if not dry_run:
        home.mkdir(parents=True, exist_ok=True)
    clone_repositories(home, load_manifest(), dry_run)
    if not no_tools:
        install_tools(dry_run)
    print(f"== {REPO_HOME_VARIABLE}")
    write_local_settings(home, dry_run)
    if not no_shell:
        configure_shell(home, dry_run)
    if not no_blender:
        install_blender(no_shell, dry_run)
    if not no_maven:
        install_autofix(home, dry_run)
    if not no_desktop:
        hyprland_key.install(home, repo_key, dry_run)
    print("done; open a new terminal so the shell picks up " + REPO_HOME_VARIABLE)
    return 0
