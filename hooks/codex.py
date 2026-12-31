"""Translate Codex patch and shell events for the workspace hooks."""

import json
import os
from pathlib import Path
import re
import subprocess
import sys

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from hook_common import PATCH_HEADER  # noqa: E402

CACHE = HERE.parent / "tmp" / "codex-hooks"
SHELL = ("shell_edit_guard", "sleep_poll_guard", "jfr_guard", "comfy_guard")
BEFORE = ("perf_acceptance_guard", "heap_guard", "snapshot_edit")
JAVA = ("checkstyle_edit", "structural_constant_edit")
USER_ONLY = re.compile(
    r"\b(?:ixd(?:\.cli)?|uvx?)\s+land\b|\bwt\s+archive\b|\bworktree_land\.py\b"
    r"|\bcommands[/\\](?:land|wt[/\\]archive)\b|\bgh\s+api\b"
    r"|(?:^|[;&|\n])\s*land(?:\s|$)",
    re.I,
)
GIT_WRITE = re.compile(
    r"\bgit(?:\.exe)?\s+(?:(?:-C|-[c]|--git-dir|--work-tree)\s+(?:'[^']*'|\"[^\"]*\"|\S+)\s+|-\S+\s+)*"
    r"(?:add|am|apply|bisect|branch|checkout|cherry-pick|clean|clone|commit|config|fetch|filter-branch|gc|"
    r"init|merge|mv|notes|prune|pull|push|rebase|reflog\s+(?:delete|expire)|remote|reset|restore|revert|rm|"
    r"sparse-checkout|stash|submodule|switch|symbolic-ref|tag|update-index|update-ref)\b",
    re.I,
)


def edits(event):
    """Yield one edit per affected path, including both ends of a rename."""
    cwd = Path(event["cwd"])
    changes = {}
    current = None
    for line in event["tool_input"]["command"].splitlines():
        match = PATCH_HEADER.match(line)
        if match:
            current = str(cwd / match[1].strip())
            changes.setdefault(current, [])
        elif current and line.startswith("+"):
            changes[current].append(line[1:])
    if not changes:
        raise ValueError("Could not identify the files in this patch.")
    for path, added in changes.items():
        yield {
            **event,
            "tool_name": "Edit",
            "tool_input": {"file_path": path, "new_string": "\n".join(added)},
        }


def ixdar_roots(event):
    """Locate Ixdar checkouts from the shell directory or a command naming a linked ticket."""
    sys.path.insert(0, str(HERE.parent))
    from ixd.paths import repo_path

    base = repo_path("Ixdar").resolve()
    cwd = Path(event["cwd"]).resolve()
    command = event["tool_input"]["command"].replace("\\", "/").lower()
    roots = set()
    related = cwd.is_relative_to(base) or base.as_posix().lower() in command or "../ixdar/" in command
    if not related and "/worktrees/" not in command:
        return roots
    for folder in (base / ".ixd/worktrees", base / ".claude/worktrees"):
        if folder.is_dir():
            for tree in folder.iterdir():
                if cwd.is_relative_to(tree) or re.search(
                    r"/worktrees/" + re.escape(tree.name.lower()) + r"(?:[^\w-]|$)", command
                ):
                    if (tree / ".git").exists():
                        roots.add(tree)
    if related and not roots and (base / ".git").exists():
        roots.add(base)
    return roots


def shell_java(event, pre, roots, scoped):
    """Compare changed Java files around one command, without assuming which program wrote them."""
    import hashlib

    if not roots:
        return
    from method_index import changed_sources

    key = hashlib.sha256(
        json.dumps(
            [
                scoped,
                event.get("session_id"),
                event.get("tool_use_id"),
                event["cwd"],
                event["tool_input"]["command"],
            ]
        ).encode()
    ).hexdigest()
    marker = CACHE / ("java-" + key + ".json")
    state = {}
    changes = {}
    for root in roots:
        changes.update(changed_sources(str(root)))
    for source in changes:
        path = Path(source)
        if path.is_file():
            state[source] = hashlib.sha256(path.read_bytes()).hexdigest()
    if pre:
        CACHE.mkdir(parents=True, exist_ok=True)
        marker.write_text(json.dumps(state), encoding="utf-8")
        return
    before = json.loads(marker.read_text(encoding="utf-8")) if marker.exists() else {}
    marker.unlink(missing_ok=True)
    for source, digest in state.items():
        if before.get(source) != digest:
            lines = changes[source]
            added = "\n".join(
                line
                for number, line in enumerate(Path(source).read_text(encoding="utf-8").splitlines(), 1)
                if lines is None or number in lines
            )
            edit = {**event, "tool_name": "Edit", "tool_input": {"file_path": source, "new_string": added}}
            for hook in JAVA:
                yield hook, edit


def normalize(event):
    """Accept Codex's patch and shell input spellings and the command's own working directory."""
    args = event["tool_input"]
    if isinstance(args, str):
        args = {"command": args}
    event["cwd"] = str((Path(event["cwd"]) / (args.get("workdir") or ".")).resolve())
    event["tool_input"] = {
        **args,
        "command": args.get("command") or args.get("cmd") or args.get("patch") or args.get("input") or "",
    }
    if isinstance(event["tool_input"]["command"], list):
        argv = event["tool_input"]["command"]
        if len(argv) >= 3 and Path(argv[0]).name in ("sh", "bash", "zsh") and argv[1] in ("-lc", "-c"):
            event["tool_input"]["command"] = argv[2]
        else:
            event["tool_input"]["command"] = " ".join(argv)
    if event["tool_name"] in ("exec_command", "shell", "shell_command", "PowerShell"):
        event["tool_name"] = "Bash"
    return event


def checks(event, scoped=False):
    pre = event["hook_event_name"] == "PreToolUse"
    if event["tool_name"] == "Bash":
        roots = ixdar_roots(event)
        if scoped and not roots:
            return
        if pre:
            command = event["tool_input"]["command"]
            if not scoped and (USER_ONLY.search(command) or GIT_WRITE.search(command)):
                raise ValueError("Use ixd wt for ticket changes. Landing and archiving are user-only.")
            yield "main_checkout_guard", event
            for hook in (("shell_edit_guard",) if scoped else SHELL + BEFORE):
                yield hook, event
        yield from shell_java(event, pre, roots, scoped)
    else:
        if scoped:
            sys.path.insert(0, str(HERE.parent))
            from ixd.paths import repo_path

            base = repo_path("Ixdar").resolve()
        changes = list(edits(event))
        if scoped:
            changes = [
                edit
                for edit in changes
                if Path(edit["tool_input"]["file_path"]).resolve().is_relative_to(base)
            ]
        if pre:
            targets = [edit["tool_input"]["file_path"] for edit in changes]
            yield "main_checkout_guard", {**event, "tool_input": {"file_paths": targets}}
            if scoped:
                return
        for edit in changes:
            path = Path(edit["tool_input"]["file_path"])
            if pre:
                for hook in BEFORE:
                    yield hook, edit
            elif path.suffix == ".java" and path.is_file():
                for hook in JAVA:
                    yield hook, edit


def main():
    errors = []
    notes = {}
    try:
        scoped = "--ixdar-only" in sys.argv
        event = normalize(json.load(sys.stdin))
        for name, payload in checks(event, scoped):
            result = subprocess.run(
                [sys.executable, str(HERE / f"{name}.py")],
                input=json.dumps(payload),
                capture_output=True,
                encoding="utf-8",
                env={**os.environ, "PYTHONUTF8": "1", "XDG_CACHE_HOME": str(CACHE)},
            )
            if name == "checkstyle_edit" and result.stdout.strip() and not result.returncode:
                context = json.loads(result.stdout)["hookSpecificOutput"]["additionalContext"]
                notes.update(dict.fromkeys(context.splitlines()))
            if result.returncode:
                errors.append(result.stderr.strip() or f"{name} failed with {result.returncode}")
                if event["hook_event_name"] == "PreToolUse":
                    break
        if not scoped and event["hook_event_name"] == "PostToolUse":
            import main_checkout_guard

            main_checkout_guard.STATE_FILE = CACHE / "main-checkout-leaks.json"
            try:
                main_checkout_guard.report_leaks()
            except SystemExit as feedback:
                if feedback.code:
                    errors.append("Checkout scan reported changes.")
    except (ValueError, KeyError, OSError, TypeError) as error:
        errors.append(str(error))
    if notes:
        context = "\n".join(notes)
        if errors:
            errors.append(context)
        else:
            print(
                json.dumps(
                    {"hookSpecificOutput": {"hookEventName": "PostToolUse", "additionalContext": context}}
                )
            )
    if errors:
        print("\n".join(errors), file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
