"""Exercise actual pre-tool hooks without writing to the user's repositories."""

import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

HOOKS = Path(__file__).resolve().parent


class MainCheckoutTest(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.home = Path(directory.name).resolve()
        self.main = self.home / "ai-workspace"
        self.main.mkdir()
        self.tree = self.linked(self.main)
        self.source = self.main / "ixd/watertight.py"
        self.source.parent.mkdir()
        self.source.write_text("original", encoding="utf-8")

    def linked(self, repo, layout=".ixd"):
        tree = repo / layout / "worktrees" / "sample"
        tree.mkdir(parents=True)
        (tree / ".git").write_text("gitdir: ../../../.git/worktrees/sample\n")
        return tree

    def check(self, tool, data, blocked, *, cwd=None, agent=False, codex=False):
        event = dict(hook_event_name="PreToolUse", tool_name=tool, tool_input=data, cwd=str(cwd or self.main))
        if agent:
            event["agent_id"] = "child"
        script = "codex.py" if codex else "main_checkout_guard.py"
        result = subprocess.run(
            [sys.executable, str(HOOKS / script)],
            input=json.dumps(event),
            text=True,
            capture_output=True,
            cwd=self.home,
            env={**os.environ, "REPO_HOME": str(self.home)},
            timeout=10,
        )
        self.assertEqual(2 if blocked else 0, result.returncode, (event, result.stderr))
        if blocked:
            self.assertIn("main_checkout_guard", result.stderr)
            self.assertIn("ixd wt status", result.stderr)
        return result.stderr

    def test_mesh_173_cross_repository_patch(self):
        patch = "*** Begin Patch\n*** Update File: ixd/watertight.py\n@@\n-original\n+changed\n*** End Patch"
        message = self.check("apply_patch", patch, True, codex=True)
        self.assertIn(str(self.source), message)
        self.assertEqual("original", self.source.read_text())
        self.check("Bash", {"command": f"apply_patch <<'EOF'\n{patch}\nEOF"}, True)
        self.check("Bash", {"command": f"cd '{self.tree}' && apply_patch <<'EOF'\n{patch}\nEOF"}, False)
        self.check("apply_patch", {"patch": patch}, False, cwd=self.tree, codex=True)
        other = self.linked(self.home / "Ixdar")
        self.check("Bash", {"command": "ls"}, False, cwd=other, agent=True)
        self.check("Bash", {"command": f"cp file '{other}'"}, False)
        self.check(
            "apply_patch", patch.replace("ixd/watertight.py", str(self.source)), True, cwd=other, codex=True
        )

    def test_entire_patch_including_moves_and_deletes(self):
        for header in ("Move to", "Delete File", "Add File", "Update File"):
            patch = f"*** Begin Patch\n*** Update File: safe.py\n*** {header}: {self.source}\n*** End Patch"
            self.check("apply_patch", {"input": patch}, True, cwd=self.tree, codex=True)
        patch = f"*** Begin Patch\n*** Update File: {self.source}\n*** Move to: safe.py\n*** End Patch"
        self.check("apply_patch", patch, True, cwd=self.tree, agent=True, codex=True)

    def test_edit_paths(self):
        for repo in ("ai-workspace", "Ixdar", "cromwell_movie", "autofix"):
            root = self.home / repo
            legacy = self.linked(root, ".claude")
            for tool in ("Write", "Edit", "MultiEdit", "NotebookEdit"):
                key = "notebook_path" if tool == "NotebookEdit" else "file_path"
                self.check(tool, {key: str(root / "new")}, True)
                self.check(tool, {key: str(legacy / "new")}, False)
        self.check("Write", {"file_path": ".ixd/worktrees/made-up/file"}, True)
        self.check("Edit", {"file_path": "../../../file"}, True, cwd=self.tree)
        self.check("Edit", {"file_path": "source"}, True, agent=True)
        self.check("Edit", {"file_path": "source"}, False, cwd=self.tree, agent=True)
        self.check("Edit", {"file_path": str(self.home / "obsidian/note")}, True, agent=True)

    def test_symlinks(self):
        try:
            (self.tree / "main").symlink_to(self.main, target_is_directory=True)
            (self.main / "link").symlink_to(self.tree / "file")
        except OSError as error:
            self.skipTest(str(error))
        self.check("Write", {"file_path": "main/file"}, True, cwd=self.tree)
        self.check("Bash", {"command": "rm link"}, True)
        self.check("apply_patch", "*** Delete File: link", True, codex=True)

    def test_shell_writes(self):
        for command in (
            "echo hi>>new",
            'printf ok > "new file"',
            "cat <<EOF >file\nx\nEOF",
            "echo hi | tee -a new",
            "tool --output=output.png",
            "render --screenshot image.png",
            "rm -f file",
            "touch new",
            "mkdir new",
            "cp /tmp/source new",
            "mv file /tmp/dest",
            "mv /tmp/file new",
            "cp -t . /tmp/source",
            "sed -i 's/a/b/' file",
            "cd .ixd/worktrees/sample && touch ../../../file",
            f"cd '{self.tree}' && echo x > '{self.source}'",
            "pushd .ixd/worktrees/sample; popd; touch new",
            'dest=ixd; echo hi > "$dest/watertight.py"',
            "Set-Content -Path file -Value hello",
        ):
            with self.subTest(command=command):
                self.check("Bash", {"command": command}, True)
        self.check(
            "exec_command", {"cmd": "touch file", "workdir": str(self.main)}, True, cwd=self.tree, codex=True
        )
        self.check("Bash", {"command": "ls"}, True, cwd=self.home / "Ixdar", agent=True)

    def test_shell_wrappers_and_paths(self):
        for command in (
            "touch -m existing",
            "cd .ixd/worktrees/sample; cd -; touch main",
            "cp --target-directory=. /tmp/x",
            "rm -- -file",
            "cat /dev/null 2>errors",
            "tool --output-file 'new name'",
            "tool --save=new",
            "sh -c 'touch new'",
            "bash <<'EOF'\ntouch new\nEOF",
            "echo hi | tee new",
            "cd ../autofix && mkdir output",
            "echo hi > ../Ixdar/screenshots/test.png",
            "cd .ixd/worktrees/sample && mv ../../../old here",
            "cd .ixd/worktrees/sample && mv here ../../../new",
            "cd .ixd/worktrees/sample && printf ok > ../../../new",
        ):
            with self.subTest(command=command):
                self.check("Bash", {"command": command}, True)
        self.check("shell", {"command": ["bash", "-lc", "touch main"]}, True, codex=True)
        self.check("exec_command", {"cmd": "touch file", "workdir": str(self.tree)}, False, codex=True)

    def test_claude_wiring(self):
        config = json.loads((HOOKS.parent / ".claude/settings.json").read_text())
        guarded = set()
        for entry in config["hooks"]["PreToolUse"]:
            if any("main_checkout_guard.py" in h["command"] for h in entry["hooks"]):
                guarded.update(entry["matcher"].split("|"))
        self.assertTrue({"Edit", "Write", "MultiEdit", "NotebookEdit", "Bash"} <= guarded)

    def test_safe_commands(self):
        for command in (
            "git status --short",
            "rg -o word file",
            "cat ixd/watertight.py",
            "ixd wt new sample",
            "ixd wt status sample",
            "ixd wt done sample",
            "uv run --directory ../ixdar-tickets python generate_board.py update TOOL-128 --title 'a > b'",
            "cat <<'EOF'\nrm file\nEOF",
            "echo 'a > b' 2>&1",
            "printf 'x > y' | rg -o x",
            "ls > /dev/null 2>&1",
            "ixd wt status sample | head -5",
            "git diff --stat",
            "git -C ../Ixdar status --short",
            "cp file /tmp/scratch",
            "cd .ixd/worktrees/sample && cp ../../../file copy",
            f"cp ixd/watertight.py '{self.tree}/copy.py'",
            "cd .ixd/worktrees/sample && echo yes > 'my file'",
            f'w="{self.tree}"; touch "$w/tmp/note"',
        ):
            with self.subTest(command=command):
                self.check("Bash", {"command": command}, False)


if __name__ == "__main__":
    unittest.main()
