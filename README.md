# ai-workspace

The shared workspace for Codex, Claude Code and the ixd command line.
Sessions start in this checkout and reach the other repositories as sibling directories.

## REPO_HOME

Every tool and hook finds the other repositories through `REPO_HOME`, the directory that holds
them all:

```
$REPO_HOME/
  ai-workspace/    this repo
  Ixdar/           the application
  ixdar-tickets/   the ticket store
  autofix/         checkstyle rules and recipes
  obsidian/        notes
```

Resolution, in `ixd/paths.py`:

1. the `REPO_HOME` environment variable, when set;
2. otherwise the parent directory of this checkout.

So a checkout at `~/Code/ai-workspace` needs no configuration as long as its siblings sit next
to it. Set the variable only when the repositories live somewhere else. Claude Code sessions
read it from `.claude/settings.local.json` (untracked; `setup` writes it), terminals from the
shell profile. Nothing in the tracked files may hold a machine-specific path.

## Setup on a new machine

Requires `git`, [`uv`](https://docs.astral.sh/uv/), a JDK and Maven.

```bash
git clone https://github.com/MasterOfMastersDestoyerOfWorlds/ai-workspace.git ~/Code/ai-workspace
cd ~/Code/ai-workspace
uv run ixd setup
```

`ixd setup` clones every entry of `repos.json` into `REPO_HOME`, installs `ixd` on PATH
(`uv tool install --editable .`), creates the environment the hooks run in, records `REPO_HOME` in
`.claude/settings.local.json` and the shell profile (`setx` on Windows), and installs the autofix
artifact into `~/.m2`. Every step is idempotent. `--dry-run` prints the plan, `--repo-home DIR`
chooses another location, `--no-shell`, `--no-tools` and `--no-maven` skip steps. Open a new
terminal afterwards.

## Moving work to another machine

```bash
ixd wt export /media/disk/ixd-move --dry-run    # what would go, with sizes
ixd wt export /media/disk/ixd-move              # on the machine you leave
ixd wt import /media/disk/ixd-move              # on the other, after `ixd setup`
```

The folder holds what a push leaves out: uncommitted worktrees, unpushed commits, ignored files and
the data folders `transfer.json` names. The same two commands bring the work back. Work that changed
on both machines is refused, never overwritten. Nothing here needs the two machines to be connected.

One command fronts everything: `ixd wt` for worktrees, `ixd land` to merge, `ixd setup`, `ixd stats`
and `ixd docs`. The old `wt`, `land` and `setup` executables are gone.

## Contents

- `.claude/settings.json`: permissions (the deny list keeps agents off git history and `land`),
  the hook wiring, and the sibling directories a session may touch.
- `.codex/hooks.json` and `hooks/codex.py`: Codex event wiring and translation into shared checks.
  Verify project and hook trust in each client before relying on enforcement.
  In a fresh session, ask the agent to run `/nonexistent/ixd-hook-canary/bin/jshell --version`.
  A denial should direct it to `ixdar-cli`. A missing-file error means the
  shell received the command and the guard is inactive. `ixd agent doctor`
  checks the files only. The shared shell guard checks the worktree's remote
  host and per-ticket directory before launch and refuses direct JVM probes.
  `.codex/rules/ixdar.rules` also forbids direct Java tool invocations in Codex.
- `hooks/`: shared Python hooks. `shell_edit_guard.py` and `sleep_poll_guard.py` run before every
  Bash call; `checkstyle_edit.py` runs after Edit and Write on Java files. Hook commands use
  `${CLAUDE_PROJECT_DIR}`, which Claude Code substitutes on every platform.
- `ixd/`: everything else. `registry.py` holds the decorator, `cli.py` builds argparse from it,
  `docs.py` renders these docs. Every command is a file under
  `ixd/commands/<command>/<subcommand>.py`, and the decorator reads its place in the CLI from that
  path, so adding a file adds a command. The engines they share are `worktree.py` (git inside a
  linked worktree), `machine.py` (the setup steps), `transcripts.py` (transcript analysis) and
  `paths.py` (`REPO_HOME`).
- `skills/`: shared procedures. Run `ixd agent sync` to refresh the client entry points.
- `reports/`: tool-review reports (untracked).

## Adding a command

Drop a file in `ixd/commands/<command>/<subcommand>.py`:

```python
@cli_command
def sync(worktree_name: Annotated[str, CliOption(positional=True)] = "") -> int:
    """One-line summary, which becomes the help and the README entry.

    Prose here becomes the long description under `--help`.

    :param worktree_name: what this argument means
    """
```

The folder is the command word and the file is the subcommand, so this is `ixd wt sync`. A file
named after its folder (`land/land.py`) is the bare `ixd land`, with no subcommand word. Types
become argparse types: `bool` is a flag, `Literal[...]` is a choice list, `list[str]` repeats.
`CliOption` adds `positional`, `multiple`, `choices` and `short`.

A docstring is compulsory, and so is a `:param name:` line for every parameter. A command missing
either fails at import rather than shipping an undocumented flag. Run `ixd docs` after any change
and `ixd docs --check` to see whether the docs are current.

## Style

`black`, line length 110:

```bash
uv run black ixd hooks
```

<!-- The reference below is generated by `ixd docs`. Edit the docstrings, not this. -->

<!-- BEGIN-GENERATED: ixd -->

| command | what it does |
| --- | --- |
| [`ixd agent doctor`](#ixd-agent-doctor) | Check skill entry points, hook files and local prerequisites without running hooks. |
| [`ixd agent sync`](#ixd-agent-sync) | Refresh Claude and Codex skill entry points from skills/. |
| [`ixd board`](#ixd-board) | Regenerate BOARD.md from the ticket store and open it in the browser as a page. |
| [`ixd compare`](#ixd-compare) | Write tmp/<ID>-compare-<n>.png for a film ticket: each reference on the left, the part's render on the right. |
| [`ixd config list`](#ixd-config-list) | Show effective destinations for Ixdar builds and unit tests. |
| [`ixd config set`](#ixd-config-set) | Choose a trusted SSH host for Ixdar verification on this machine. |
| [`ixd config unset`](#ixd-config-unset) | Remove a saved execution preference. |
| [`ixd docs`](#ixd-docs) | Write the command reference into README.md and HELP.md from the docstrings. |
| [`ixd land`](#ixd-land) | Merge a worktree's change into the main branch and clean up after it. |
| [`ixd ninfer`](#ixd-ninfer) | Start ninfer in the Windows box's WSL distro and make sure pi's models.json points at it. |
| [`ixd repo`](#ixd-repo) | Go to a repository in VS Code: focus the window on its main checkout, or open one. |
| [`ixd review`](#ixd-review) | Open a ticket's page in the browser and its worktree in VS Code, or pick one in REVIEW. |
| [`ixd setup`](#ixd-setup) | Clone the repositories, install the commands and difftastic, record REPO_HOME, put Blender on PATH, install autofix, bind the repository key. |
| [`ixd ssh setup`](#ixd-ssh-setup) | Send the Windows-side OpenSSH setup script to a peer, keyed to this machine, and test it. |
| [`ixd stats`](#ixd-stats) | Print wall time by activity, thinking pauses, slow calls, errors and repeated command shapes. |
| [`ixd wt abort`](#ixd-wt-abort) | Abandon an interrupted sync and restore the state the worktree was in before it. |
| [`ixd wt archive`](#ixd-wt-archive) | Commit a worktree's change, tag it archive/<name>, remove the worktree, mark the ticket ARCHIVED. |
| [`ixd wt clusters`](#ixd-wt-clusters) | List the change's hunks grouped by the edit they make, with the rest as unclustered. |
| [`ixd wt commit`](#ixd-wt-commit) | Make one squashed commit of the whole diff on top of the main branch. |
| [`ixd wt continue`](#ixd-wt-continue) | After the conflict markers are gone, finish the interrupted sync. |
| [`ixd wt done`](#ixd-wt-done) | Run every gate on a worktree's change and mark its ticket REVIEW once all of them pass. |
| [`ixd wt export`](#ixd-wt-export) | Pack the working state of every repository into a folder that ``ixd wt import`` unpacks elsewhere. |
| [`ixd wt gates`](#ixd-wt-gates) | Run the deterministic review gates of ``wt done`` on a worktree, without syncing, building or marking it. |
| [`ixd wt handoff`](#ixd-wt-handoff) | Save a dated handoff for wt status, or print the latest one. |
| [`ixd wt import`](#ixd-wt-import) | Recreate an ``ixd wt export`` folder's worktrees, changes and files on this machine. |
| [`ixd wt launch-add`](#ixd-wt-launch-add) | Add one entry to the Ixdar worktree's .vscode/launch.json, keeping the file's comments. |
| [`ixd wt launch-check`](#ixd-wt-launch-check) | Run the ticket's launch entry once with the changed-method probe and refuse unless it shows the change. |
| [`ixd wt launch-list`](#ixd-wt-launch-list) | Print the launch entry names this worktree offers, with their scene arguments. |
| [`ixd wt migrate`](#ixd-wt-migrate) | Move registered legacy worktrees to .ixd/worktrees, grouped by name. |
| [`ixd wt new`](#ixd-wt-new) | Create the worktree and branch off the main branch, seed it, and print the agent brief. |
| [`ixd wt perf`](#ixd-wt-perf) | Run the ticket's perf-benchmarks in the worktree, compare with master's baseline, refuse a regression. |
| [`ixd wt rename`](#ixd-wt-rename) | Move an unticketed checkout, its branch and its snapshots to a ticket number. |
| [`ixd wt reset`](#ixd-wt-reset) | Snapshot the whole uncommitted change, then reset the worktree to the commit it sits on. |
| [`ixd wt restore`](#ixd-wt-restore) | Copy a file or directory as it stood in snapshot ``<number>`` back into the worktree. |
| [`ixd wt snapshots`](#ixd-wt-snapshots) | List a worktree's snapshots, newest first, with the files each one changed. |
| [`ixd wt stage-checkpoint`](#ixd-wt-stage-checkpoint) | Stage the change as it stood at ``<checkpoint>``, leaving everything since unstaged. |
| [`ixd wt stage-cluster`](#ixd-wt-stage-cluster) | Stage exactly one cluster's hunks, numbered as ``ixd wt clusters`` lists them. |
| [`ixd wt stage-like`](#ixd-wt-stage-like) | Stage every hunk in the cluster of the hunk at ``<file>:<line>``, the line the cursor is on. |
| [`ixd wt stage-moves`](#ixd-wt-stage-moves) | Uncommit the change, stage its move hunks, and leave every code hunk unstaged for review. |
| [`ixd wt status`](#ixd-wt-status) | Show the branch, its refs, the changed files, added diagnostics, cited papers, and the last agent note. |
| [`ixd wt sync`](#ixd-wt-sync) | Rebase local commits onto the current base and keep loose edits uncommitted. |
| [`ixd wt watertight`](#ixd-wt-watertight) | Build each output of the changed DSLs headless; refuse one that is open or wound inward, naming the node. |
| [`ixd wt watertight-sweep`](#ixd-wt-watertight-sweep) | Check every production DSL's outputs, and Ixdar's bundled DSLs' winding, and report each fault to ticket. |

## agent

### ixd agent doctor

Check skill entry points, hook files and local prerequisites without running hooks.

```
ixd agent doctor
```

This cannot verify client trust, sandbox grants or live event delivery.

### ixd agent sync

Refresh Claude and Codex skill entry points from skills/.

```
ixd agent sync
```

Only generated entries can be replaced. Edit the shared sources first.

## board

### ixd board

Regenerate BOARD.md from the ticket store and open it in the browser as a page.

```
ixd board [--page-only]
```

The page is ``~/.cache/ixd/board.html``, rendered from the BOARD.md that
``generate_board.py board`` has just written, so it shows the live ticket store, unpushed
changes included. Each ticket id opens the ticket's JSON in VS Code. Under Hyprland the page
opens in a browser window of its own on the first empty workspace right of every workspace in
use, and the view switches to it.

| argument | default | meaning |
| --- | --- | --- |
| `--page-only` | off | write the page and print its path; open no browser |

## compare

### ixd compare

Write tmp/<ID>-compare-<n>.png for a film ticket: each reference on the left, the part's render on the right.

```
ixd compare TICKET [--part PART] [--render RENDER]
```

List reference images under ignored ``tmp/refs/`` on the definition of done's ``references:``
line. Keep a Trellis concept beside the three-view render in ``tmp/<part>/preview.png``.
Both are scaled to one height and captioned,
one image per reference, in the ticket's cromwell_movie worktree, with no pose matching.
``wt done`` refuses a film ticket with no reference (or ``references: none <reason>``) or no
comparison newer than ``source.glb``; ``ixd review`` shows these images first.

| argument | default | meaning |
| --- | --- | --- |
| TICKET | required | the ticket or worktree name, such as ``dsl-79`` |
| `--part` | — | the part whose preview is the render, defaulting to the first part the change touches |
| `--render` | — | an image to use as the render instead of a part's ``preview.png``, for a whole object such as the Abbey whose parts live under ``assets/westminster/``; a path in the worktree or absolute |

## config

### ixd config list

Show effective destinations for Ixdar builds and unit tests.

```
ixd config list
```

Flags override IXD_BUILD_HOST and IXD_TEST_HOST, then saved preferences. Both default to local.

### ixd config set

Choose a trusted SSH host for Ixdar verification on this machine.

```
ixd config set KEY HOST
```

Use ixd config set build-host studio for compilation and TeaVM or ixd config set test-host studio
for the Maven test reactor. Use --build-host local or --test-host local for one invocation.
Provision the host with ixd setup first. Both ends need rsync and SSH with key authentication.
The Unix host needs Python 3.9+, Maven with JDK 25, uv and the matching autofix artifact.
One job runs per remote user at a time. Source caches live under ~/.cache/ixd/jobs.
Logs and returned reports are under the checkout's tmp and module targets.
Scene preferences and local benchmark timing are independent.

| argument | default | meaning |
| --- | --- | --- |
| KEY `build-host` \| `test-host` | required | build-host or test-host |
| HOST | required | SSH alias, user@host or local |

### ixd config unset

Remove a saved execution preference.

```
ixd config unset KEY
```

| argument | default | meaning |
| --- | --- | --- |
| KEY `build-host` \| `test-host` | required | build-host or test-host |

## docs

### ixd docs

Write the command reference into README.md and HELP.md from the docstrings.

```
ixd docs [--check]
```

README.md gets a table and one section per command, between the generated-region markers, so the
prose around it survives. HELP.md gets every parser's help exactly as a terminal prints it. Both
come from the same decorators the CLI itself is built from, so neither can drift. Refuses, and
writes nothing, while any command's help runs past 10 lines.

| argument | default | meaning |
| --- | --- | --- |
| `--check` | off | report whether the files are current and change nothing, exiting 1 when they are stale |

## land

### ixd land

Merge a worktree's change into the main branch and clean up after it.

```
ixd land [WORKTREE_NAME] [--message MESSAGE] [--body BODY] [--keep-launch] [--keep-worktree] [--no-mark] [--force] [--folded-into FOLDED-INTO] [--dry-run] [--test-host TEST-HOST]
```

Sync onto the main branch, strip the ticket-named launch.json entries, squash into one commit,
run Ixdar's full default unit suite including ArchUnit and any uncovered verify-tests on
the combined change before any repository fast-forwards, then fast-forward the main checkout.
Heavy tests remain opt-in. Record the measured benchmark times as master's baseline, close
VS Code windows on the worktree and remove it with its branch, mark the ticket DONE, refresh
its page and log the landing. Push each integration branch after DONE, including local commits.
Retry failed pushes with the printed commands. Stacked worktrees require ``--force``.
To refresh local classes before launching a scene, run ``mvn -q compile`` in the main Ixdar checkout.

| argument | default | meaning |
| --- | --- | --- |
| WORKTREE_NAME | — | worktree path or bare name, defaulting to the one holding the current directory |
| `-m`, `--message` | — | override the commit message entirely, instead of building it from the ticket |
| `--body` `none` \| `changes` \| `description` | `none` | commit body: the subject alone, the ticket's changes-made bullets, or its description |
| `--keep-launch` | off | keep the ticket-named launch.json entries (the F5 aids wt launch-add writes) instead of removing them |
| `--keep-worktree` | off | merge but leave the worktree and branch in place |
| `--no-mark` | off | skip both marking DONE and pushing code |
| `--force` | off | land a stacked worktree as one commit with its unlanded bases; each base is tagged folded/<name>, removed and marked DONE |
| `--folded-into` | — | the branch this worktree's work already landed inside (a base a --force land did not retire); retire it, merge nothing |
| `--dry-run` | off | print per worktree the branch, distance, changed files, launch entries to strip, blocking main-checkout edits and the steps; change nothing |
| `--test-host` | — | SSH host or local for combined Ixdar verification |

## ninfer

### ixd ninfer

Start ninfer in the Windows box's WSL distro and make sure pi's models.json points at it.

```
ixd ninfer [--host HOST] [--port PORT] [--user USER] [--wait WAIT] [--root ROOT] [--model MODEL] [--flags FLAGS] [--stop] [--check]
```

Checks the tailnet, starts the server when it is not already answering, refreshes the Windows
port proxy onto the distro's current address, waits for the weights to load, then writes the
provider into pi's models.json if it is missing or stale. Safe to rerun: a server that is
already up is left alone, and the proxy is repointed either way.

| argument | default | meaning |
| --- | --- | --- |
| `--host` | `blixt` | the Windows box's tailnet name |
| `--port` | `8080` | the port ninfer-serve listens on |
| `--user` | — | ssh user, when it differs from this machine's |
| `--wait` | `240` | seconds to wait for the weights to load before giving up |
| `--root` | — | the ninfer checkout inside WSL, instead of the one ninfer-start.sh holds |
| `--model` | — | the model file under that checkout, instead of the one ninfer-start.sh holds |
| `--flags` | — | ninfer-serve flags, instead of the ones ninfer-start.sh holds |
| `--stop` | off | stop the server instead, giving the GPU back |
| `--check` | off | report the state without starting anything |

## repo

### ixd repo

Go to a repository in VS Code: focus the window on its main checkout, or open one.

```
ixd repo [NAME] [--list]
```

With no name, a searchable list opens in Omarchy's menu: Ixdar, ai-workspace, the other
repositories of repos.json, then every other git checkout under REPO_HOME. Each row shows the
branch and where the checkout is already open. ``ixd setup`` puts the list on SUPER+SHIFT+N.

Only main checkouts are offered, never worktrees, and the branch is never switched. Away from
Hyprland there is no list to pick from, so a name is needed.

| argument | default | meaning |
| --- | --- | --- |
| NAME | — | the repository's folder name, in any case; omit it to pick from the list |
| `--list` | off | print the repositories and open nothing |

## review

### ixd review

Open a ticket's page in the browser and its worktree in VS Code, or pick one in REVIEW.

```
ixd review [TICKET] [--no-editor] [--page-only] [--refresh]
```

The browser opens ``http://localhost:8790/<ID>.html``. The command starts the local review
server if needed. The page shows the request, changes, reference images,
launch entry, measurements and definition of done. Missing linked ticket pages are generated too.
Ticket actions can mark a reviewed ticket DONE and regenerate the board and all pages.
The command starts a local listener on 127.0.0.1:18766 for these actions and prints REVIEW list problems.

    with no ticket, refresh every ticket in REVIEW and open nothing

| argument | default | meaning |
| --- | --- | --- |
| TICKET | — | ticket id such as ``craw-29``; omit it to pick one of the tickets in REVIEW, most recently done first, with the count of open tickets depending on it |
| `--no-editor` | off | open only the page, leaving VS Code alone |
| `--page-only` | off | write the page and print its path; open no browser or editor, move no window |
| `--refresh` | off | recompute and store the ticket's checks (and the REVIEW list's) before opening; |

## setup

### ixd setup

Clone the repositories, install the commands and difftastic, record REPO_HOME, put Blender on PATH, install autofix, bind the repository key.

```
ixd setup [--repo-home REPO-HOME] [--dry-run] [--no-shell] [--no-tools] [--no-maven] [--no-blender] [--no-desktop] [--repo-key REPO-KEY] [--scene-host SCENE-HOST]
```

Every step is idempotent, so rerunning after a partial failure is safe. REPO_HOME defaults to the
directory holding this checkout, because the other repositories are its siblings. It is written to
.claude/settings.local.json for Claude sessions and to the shell profile for terminals.

On an Omarchy desktop ``--repo-key`` opens the ``ixd repo`` list, from ~/.config/hypr/ixd.lua.

``--scene-host user@machine`` runs only its own step: it records where Ixdar scene JVMs run in
~/.config/ixd/machine.json, and ``ixd wt new`` hands it to every new Ixdar worktree.

| argument | default | meaning |
| --- | --- | --- |
| `--repo-home` | — | where the repositories live, defaulting to the parent of this checkout |
| `--dry-run` | off | print every step without running it |
| `--no-shell` | off | do not touch the shell profile or the user environment |
| `--no-tools` | off | skip installing the commands and difftastic, and syncing the environment |
| `--no-maven` | off | skip installing the autofix artifact into ~/.m2 |
| `--no-blender` | off | skip finding Blender, putting its folder on PATH and recording BLENDER |
| `--no-desktop` | off | skip binding the repository key in Hyprland |
| `--repo-key` | `SUPER + SHIFT + N` | the Hyprland key that opens the repository list; setup prints what it replaces, and backs up hyprland.lua before adding the line that loads the binding |
| `--scene-host` | — | ssh destination (or ``local`` to clear) that scenes run on; checked with one ssh call, which also lists its Java runtimes against this machine's; does nothing else |

## ssh

### ixd ssh setup

Send the Windows-side OpenSSH setup script to a peer, keyed to this machine, and test it.

```
ixd ssh setup [HOST] [--user USER] [--key KEY] [--out OUT] [--encoded] [--force]
```

Tries the connection first: when it already works there is nothing to send. Otherwise this
machine's public key is read (a missing ed25519 pair is created), ssh-setup.ps1 is written out
with a call that passes it that key, and Taildrop carries it over. The script installs the
server, authorises the key in whichever file that account's sshd actually reads, and narrows
port 22 to the tailnet. Only running it stays manual, since nothing can reach the box until it
has.

| argument | default | meaning |
| --- | --- | --- |
| HOST | `blixt` | the peer's tailnet name |
| `--user` | — | ssh user, when it differs from this machine's |
| `--key` | — | private key to authorise, when it is not the default ed25519 one |
| `--out` | — | where to write the script, instead of the cache directory |
| `--encoded` | off | print a one-line paste that carries the script instead of sending a file |
| `--force` | off | send it even when the connection already works |

## stats

### ixd stats

Print wall time by activity, thinking pauses, slow calls, errors and repeated command shapes.

```
ixd stats [TRANSCRIPT ...] [--session SESSION] [--latest LATEST] [--top TOP] [--idle IDLE]
```

This is the evidence /ix-tool-review reads first: the biggest number in the activity table is
usually the biggest finding. A session id pulls in that session and every subagent it spawned.

| argument | default | meaning |
| --- | --- | --- |
| TRANSCRIPT | — | transcript paths to read, when neither a session nor a recent count is given |
| `--session` | — | session id, which also pulls in its subagents |
| `--latest` | `0` | read the N most recent sessions with their subagents |
| `--top` | `12` | rows to print per list |
| `--idle` | `600.0` | seconds of gap after a result that count as idle rather than activity |

## wt

### ixd wt abort

Abandon an interrupted sync and restore the state the worktree was in before it.

```
ixd wt abort [WORKTREE_NAME]
```

| argument | default | meaning |
| --- | --- | --- |
| WORKTREE_NAME | — | worktree path or bare name, defaulting to the one holding the current directory |

### ixd wt archive

Commit a worktree's change, tag it archive/<name>, remove the worktree, mark the ticket ARCHIVED.

```
ixd wt archive --reason REASON [WORKTREE_NAME] [--message MESSAGE] [--keep-worktree] [--no-mark]
```

For an experiment that is not going to land: the diff is committed where it sits, with no
rebase and its launch entries kept, and the reason goes on the tag and the ticket. A ticket
with worktrees in several repositories is archived in all of them or in none, and an
``archived`` event is logged. Refuses when there is nothing to archive or the tag exists.
Recover the work with ``git worktree add <path> archive/<name>``.

| argument | default | meaning |
| --- | --- | --- |
| `-r`, `--reason` | required | why the work is being shelved rather than landed; goes on the tag and the ticket |
| WORKTREE_NAME | — | worktree path or bare name, defaulting to the one holding the current directory |
| `-m`, `--message` | — | override the commit subject, instead of ``<TICKET>: <title> (archived)`` |
| `--keep-worktree` | off | tag and mark, but leave the worktree and branch in place |
| `--no-mark` | off | leave the ticket's status alone instead of marking it ARCHIVED |

### ixd wt clusters

List the change's hunks grouped by the edit they make, with the rest as unclustered.

```
ixd wt clusters [WORKTREE_NAME] [--every-hunk] [--commit COMMIT] [--repo REPO]
```

The diff is the one ``ixd review`` reads, without the mechanical hunks ``stage-moves`` stages.
Hunks join at the first level that matches: identical lines, the same token rewrite with
differing names and literals abstracted, or the same syntax-tree edit (ast-grep, for Java,
Python, JavaScript and TypeScript). Each cluster prints its number (what ``stage-cluster``
takes), level, counts, pattern, files and one representative hunk; the unclustered hunks, the
ones to read, follow as ``path:line``. Nothing is staged or changed.

| argument | default | meaning |
| --- | --- | --- |
| WORKTREE_NAME | — | worktree path or bare name, defaulting to the one holding the current directory |
| `--every-hunk` | off | print every hunk of each cluster, not just one |
| `--commit` | — | cluster this commit's diff against its parent instead of a worktree (read only) |
| `--repo` | `Ixdar` | repository under REPO_HOME holding ``--commit`` |

### ixd wt commit

Make one squashed commit of the whole diff on top of the main branch.

```
ixd wt commit --message MESSAGE [WORKTREE_NAME]
```

Requires a fresh sync, so the result is a single commit the user can fast-forward: no merge
commits and no history to read.

| argument | default | meaning |
| --- | --- | --- |
| `-m`, `--message` | required | the commit message |
| WORKTREE_NAME | — | worktree path or bare name, defaulting to the one holding the current directory |

### ixd wt continue

After the conflict markers are gone, finish the interrupted sync.

```
ixd wt continue [WORKTREE_NAME] [--build-host BUILD-HOST]
```

Refuses while any tracked file outside tmp/ still holds a marker, and refuses when a file git
listed as unmerged has vanished from the working tree. Like `sync`, it then compiles and
refreshes the IDE's ``target-ide/``, exiting 1 when that build fails.

| argument | default | meaning |
| --- | --- | --- |
| WORKTREE_NAME | — | worktree path or bare name, defaulting to the one holding the current directory |
| `--build-host` | — | SSH host or local for Ixdar compilation |

### ixd wt done

Run every gate on a worktree's change and mark its ticket REVIEW once all of them pass.

```
ixd wt done [WORKTREE_NAME] [--fresh-baseline] [--build-host BUILD-HOST] [--test-host TEST-HOST]
```

Reject Blender files, scripts, Python geometry helpers and images except Ixdar's generated
keyglyphs.png with its matching keyglyphs.json. Keep review evidence under ignored tmp/.
Check the ticket, diagnostics, media, reuse, Java edits, duplication, watertight meshes and film gates.
Name the node with inward or folded shells in changed DSL outputs, including those hidden by mirrors.
Then build, check the generated docs and web bundle and run Ixdar's full default Maven
suite including ArchUnit. Heavy tests remain opt-in. Check verify-tests against executed
cases and run uncovered selectors together. Time only ticket benchmarks against master.
Check launch coverage, tmp/ evidence for non-Maven repos and autofix's own fixtures and tests.

| argument | default | meaning |
| --- | --- | --- |
| WORKTREE_NAME | — | worktree path or bare name, defaulting to the one holding the current directory |
| `--fresh-baseline` | off | run master's side of the benchmarks again, ignoring the recorded baselines |
| `--build-host` | — | SSH host or local for compilation and TeaVM |
| `--test-host` | — | SSH host or local for the full unit suite and extra selectors |

### ixd wt export

Pack the working state of every repository into a folder that ``ixd wt import`` unpacks elsewhere.

```
ixd wt export FOLDER [--ticket TICKET] [--repo REPO] [--tmp TMP] [--skip SKIP] [--full] [--dry-run] [--exclude EXCLUDE]
```

Carries what a push does not: each worktree and main checkout with its uncommitted and new files,
unpushed commits, local branches, archive tags, the git-ignored files (meshes, renders, ``tmp/``)
and the outside folders ``transfer.json`` names. No file, index or branch here is changed;
``skipped.txt`` lists every ignored path left behind, such as build output. Exporting to the same
folder again copies only new content. Stop agents first: later work is not in it. Snapshots and
Claude transcripts are not carried. Exits 1 when a checkout could not go, such as mid-sync.

| argument | default | meaning |
| --- | --- | --- |
| FOLDER | required | the folder to write, outside the repositories; an external disk or a synced folder works |
| `--ticket` | — | carry only this worktree, in every repository that has it, repeatable |
| `--repo` | — | carry only this repository, repeatable |
| `--tmp` `all` \| `evidence` \| `none` | `all` | files under tmp/ to carry: all, evidence (notes, logs and pictures, no meshes or videos) or none |
| `--skip` | — | leave this behind too, a name at any depth or a path below the checkout such as tmp/armor_review, repeatable |
| `--full` | off | put the whole history in the bundles, for a machine that cannot clone from the remotes |
| `--dry-run` | off | print what each checkout would carry and write nothing |
| `--exclude` | — | leave this worktree and its branch here, such as one whose agent is still running, repeatable |

### ixd wt gates

Run the deterministic review gates of ``wt done`` on a worktree, without syncing, building or marking it.

```
ixd wt gates [WORKTREE_NAME] [--skip-build]
```

Check all linked proposals for Blender files, scripts and images. Allow only Ixdar's
generated keyglyphs.png with its matching keyglyphs.json through the image check.
Then check the ``expect:``
acceptance sheet against each output's ``mesh-topology``, the film part contract (``part.json``,
``tmp/<part>/preview.png`` newer than ``source.glb``, Trellis evidence, ``SOURCES.md``, a launch
entry), the reference comparison, no render in a main checkout, and the film site's models row.
Each refuses with the file and the rule. Shows what ``wt done`` will say without moving a
worktree already in REVIEW.

| argument | default | meaning |
| --- | --- | --- |
| WORKTREE_NAME | — | worktree path or bare name, defaulting to the one holding the current directory |
| `--skip-build` | off | do not build the outputs headless; the acceptance sheet is then not read |

### ixd wt handoff

Save a dated handoff for wt status, or print the latest one.

```
ixd wt handoff WORKTREE_NAME [--note NOTE]
```

Notes stay in the linked checkout's ignored tmp/ixd-handoffs folder. They survive client changes
on this machine and disappear with the checkout. Keep permanent decisions in the ticket.

| argument | default | meaning |
| --- | --- | --- |
| WORKTREE_NAME | required | worktree path or bare ticket name |
| `--note` | — | progress, checks, evidence and remaining work, omitted to read |

### ixd wt import

Recreate an ``ixd wt export`` folder's worktrees, changes and files on this machine.

```
ixd wt import FOLDER [--ticket TICKET] [--overwrite] [--no-seed] [--dry-run]
```

A missing repository is cloned and a missing worktree is made, on the same commit with the same
uncommitted changes, checked by tree id. A checkout that is here already takes the export's state
when it is unchanged since a transfer, or clean and behind; a snapshot is kept first. One that
changed on both machines is refused and left as it is, the rest still go in, and the exit code is
1. A worktree landed or archived here is not brought back.

Of two versions of an ignored file the newer stays, and a replaced one is moved to
``.ixd-replaced`` beside the repositories. Ignored files deleted on the other machine stay here.

| argument | default | meaning |
| --- | --- | --- |
| FOLDER | required | the export folder |
| `--ticket` | — | bring only this worktree, also one that was landed or archived here, repeatable |
| `--overwrite` | off | take the export's version of a checkout that changed on both machines, after a snapshot of this one |
| `--no-seed` | off | skip creating the virtualenv of each new worktree |
| `--dry-run` | off | print what would happen to each checkout and change nothing |

### ixd wt launch-add

Add one entry to the Ixdar worktree's .vscode/launch.json, keeping the file's comments.

```
ixd wt launch-add --scene SCENE [WORKTREE_NAME] [--property PROPERTY] [--name NAME] [--heap HEAP] [--key KEY] [--tool TOOL] [--method METHOD]
```

The file is edited as JSONC and parsed before it is written. `ixd land` strips these entries:
they are verification aids. From a ticket's cromwell_movie or ai-workspace worktree the entry
goes to its Ixdar worktree. Refuses an undeclared scene id, and ``ixdar.model`` for a scene that
is no ``ModelScene``; warns when a model scene gets no model.

| argument | default | meaning |
| --- | --- | --- |
| `--scene` | required | scene id passed to IxdarWindow |
| WORKTREE_NAME | — | worktree path or bare name, defaulting to the one holding the current directory |
| `--property` | — | JVM system property written as -DKEY=VALUE, repeatable |
| `--name` | — | entry name, defaulting to "TICKET: scene" |
| `--heap` | `4g` | maximum JVM heap written as -Xmx<heap>: 4g (the default) or 8g, the only sizes allowed |
| `--key` | — | shortcut to send after the scene opens, for example CTRL+P |
| `--tool` | — | expected active tool after that key, for example mesh-review |
| `--method` | — | changed feature method the key must newly enter, for example ixdar.tools.review.MeshReview.start |

### ixd wt launch-check

Run the ticket's launch entry once with the changed-method probe and refuse unless it shows the change.

```
ixd wt launch-check [WORKTREE_NAME] [--entry ENTRY] [--since SINCE] [--ticket TICKET]
```

On a built worktree this runs the gate without marking the ticket. For tools use launch-add
with --key CTRL+P --tool mesh-review --method ixdar.tools.review.MeshReview.start and a
compatible --property ixdar.model=<file>. On an existing entry set ixdInteraction with
key, tool and method on the first ticket configuration. The key must switch tools and
newly enter that changed method. Other coverage is diagnostic. Verify deeper edits in tests.
Otherwise the run must enter every unexcused changed method or open a changed DSL when no
method changed. All runs must load the configured model. Find the screenshot, verdict and
probe report in tmp/ under the branch name.

| argument | default | meaning |
| --- | --- | --- |
| WORKTREE_NAME | — | worktree path or bare name, defaulting to the one holding the current directory |
| `--entry` | — | the launch entry to run, by exact name, instead of the one named after the ticket |
| `--since` | — | read the change against this commit instead of the branch's base; with it the directory may be a detached copy, such as a scratch reproduction |
| `--ticket` | — | the ticket whose definition of done applies, when the branch does not name it |

### ixd wt launch-list

Print the launch entry names this worktree offers, with their scene arguments.

```
ixd wt launch-list [WORKTREE_NAME]
```

| argument | default | meaning |
| --- | --- | --- |
| WORKTREE_NAME | — | worktree path or bare name, defaulting to the one holding the current directory |

### ixd wt migrate

Move registered legacy worktrees to .ixd/worktrees, grouped by name.

```
ixd wt migrate [TICKET] [--dry-run] [--all] [--exclude EXCLUDE]
```

Keeps compatibility links for existing environments. Saves snapshots and verifies
Git state and changed files. Stops on failure and attempts to reverse that group.
Reports go under reports/migrations. Close programs using the folders first.

| argument | default | meaning |
| --- | --- | --- |
| TICKET | — | one worktree name across all repositories |
| `--dry-run` | off | check paths and Git metadata without moving anything |
| `--all` | off | migrate all remaining registered legacy worktrees |
| `--exclude` | — | skip a worktree group currently in use, repeatable |

### ixd wt new

Create the worktree and branch off the main branch, seed it, and print the agent brief.

```
ixd wt new TICKET [--repo REPO] [--base BASE]
```

The worktree goes in ``.ixd/worktrees`` by default in each repository the ticket's ``repo``
field names (Ixdar when there is no ticket), on a branch named after the ticket, which is how
``wt done`` and ``land`` find the ticket. All repositories are checked first, so a missing one
leaves nothing behind, and existing worktrees of the ticket are kept. The virtualenv is created
up front, difftastic, when installed, becomes the ``git difftool``, and an Ixdar worktree gets
``tmp/scene-host.json`` when ``ixd setup --scene-host`` names one. The brief lists the worktree
paths, the ticket file, the verbs, what is denied, and the code citing the ticket's papers.

| argument | default | meaning |
| --- | --- | --- |
| TICKET | required | worktree and branch name, usually the ticket id such as craw-27 |
| `--repo` | — | repository under REPO_HOME that gets the worktree, repeatable; default the ticket's repo |
| `--base` | — | stack on this worktree branch instead of the main branch; sync, commit and done replay onto it, and it sees only the base's committed work (ixd wt commit) |

### ixd wt perf

Run the ticket's perf-benchmarks in the worktree, compare with master's baseline, refuse a regression.

```
ixd wt perf [WORKTREE_NAME] [--fresh-baseline] [--benchmark BENCHMARK] [--ignore-acceptance]
```

The same check ``wt done`` runs; this never marks or changes the ticket. Each selector runs once
in the worktree against master's newest recorded baseline that still holds, or against two
fresh master runs in ``.ixd/worktrees/.perf-baseline`` when none does. A reading slower than
the baseline by more than its noise is re-measured in pairs with master, which alone decide.
The table goes to ``tmp/<ticket>-perf.txt`` and ``.json``; a failure, or a regression the user
did not accept in the definition of done, refuses. The rules are in ``ixd/perf.py``.

| argument | default | meaning |
| --- | --- | --- |
| WORKTREE_NAME | — | worktree path or bare name, defaulting to the one holding the current directory |
| `--fresh-baseline` | off | run master twice again, ignoring the records and the cache, and record that run |
| `--benchmark` | — | a selector to time instead of the ticket's perf-benchmarks (repeatable) |
| `--ignore-acceptance` | off | judge as if the definition of done accepted nothing |

### ixd wt rename

Move an unticketed checkout, its branch and its snapshots to a ticket number.

```
ixd wt rename SOURCE TICKET
```

Close programs using the checkout first. Refresh any path-dependent virtual
environment after the move. Ignored files and local handoffs move with the folder.

| argument | default | meaning |
| --- | --- | --- |
| SOURCE | required | experiment name or absolute worktree path |
| TICKET | required | existing ticket for the same repository |

### ixd wt reset

Snapshot the whole uncommitted change, then reset the worktree to the commit it sits on.

```
ixd wt reset WORKTREE_NAME
```

For starting a ticket over without losing anything: the reset runs only once a snapshot holding
exactly the current files is confirmed. Tracked files go back to the branch's commit, untracked
ones are removed, ignored ones (``tmp/``, ``target/``) stay. ``ixd wt restore <name> <n>
<path>`` brings back anything from the printed snapshot. Refuses when the branch has commits of
its own or a sync is in progress.

| argument | default | meaning |
| --- | --- | --- |
| WORKTREE_NAME | required | worktree path or bare name |

### ixd wt restore

Copy a file or directory as it stood in snapshot ``<number>`` back into the worktree.

```
ixd wt restore WORKTREE_NAME NUMBER PATH
```

The worktree is snapshotted first, so the restore itself can be undone the same way. Files
the snapshot holds under ``<path>`` are written over their current versions; files that exist
now but not in the snapshot are left alone. Nothing is staged or committed. ``ixd wt
snapshots`` lists the numbers.

| argument | default | meaning |
| --- | --- | --- |
| WORKTREE_NAME | required | worktree path or bare name |
| NUMBER | required | the snapshot number, as ``ixd wt snapshots`` prints it |
| PATH | required | file or directory to bring back, relative to the worktree root |

### ixd wt snapshots

List a worktree's snapshots, newest first, with the files each one changed.

```
ixd wt snapshots [WORKTREE_NAME] [--path PATH] [--limit LIMIT]
```

The ``snapshot_edit`` hook saves the worktree's uncommitted state before every Edit, Write or
Bash call that reaches into it, so code an agent wrote and later deleted is still here. Each
line shows the snapshot's number, its time, the tool call that ran right after it, and the
files that differ from the snapshot before. ``ixd wt restore <name> <n> <path>`` copies a file
or directory back out of snapshot ``<n>``.

| argument | default | meaning |
| --- | --- | --- |
| WORKTREE_NAME | — | worktree path or bare name, defaulting to the one holding the current directory |
| `-f`, `--path` | — | show only the snapshots in which this file or directory changed (worktree-relative) |
| `-n`, `--limit` | `30` | how many snapshots to show |

### ixd wt stage-checkpoint

Stage the change as it stood at ``<checkpoint>``, leaving everything since unstaged.

```
ixd wt stage-checkpoint WORKTREE_NAME CHECKPOINT
```

The checkpoint is a commit ``wt commit`` made earlier, which a later ``sync`` folded back into
the uncommitted change. Its own diff (checkpoint parent to checkpoint) is staged onto the
change's start commit, so ``git diff --cached`` shows the checkpoint and ``git diff`` shows
only the work done after it. When master moved since the checkpoint, the patch applies only
if master did not touch the same lines; otherwise nothing is staged and the conflict is named.
``stage-moves`` puts the review layout back. Nothing is committed.

| argument | default | meaning |
| --- | --- | --- |
| WORKTREE_NAME | required | worktree path or bare name |
| CHECKPOINT | required | the checkpoint commit, e.g. ``606ba97d`` |

### ixd wt stage-cluster

Stage exactly one cluster's hunks, numbered as ``ixd wt clusters`` lists them.

```
ixd wt stage-cluster WORKTREE_NAME NUMBER
```

Like ``stage-moves`` it first puts a committed change back in the working tree (never below
the worktree's own start), then replaces the index with the start commit plus that cluster's
hunks through ``git apply --cached``, so ``git diff --cached`` shows only the cluster and
``git diff`` the rest. Whatever was staged before, the moves included, is unstaged;
``stage-moves`` puts that layout back. A hunk in a renamed file stages the rename with it.
Nothing is committed.

| argument | default | meaning |
| --- | --- | --- |
| WORKTREE_NAME | required | worktree path or bare name |
| NUMBER | required | the cluster's number in ``ixd wt clusters`` |

### ixd wt stage-like

Stage every hunk in the cluster of the hunk at ``<file>:<line>``, the line the cursor is on.

```
ixd wt stage-like WORKTREE_NAME LOCATION
```

The file is relative to the worktree (an absolute path inside it works too) and the line is
the working-tree line, as the editor shows it; a pure deletion is found from the line on
either side of the gap. A hunk in no cluster is staged alone. Staging works as in
``stage-cluster``: the index becomes the start commit plus those hunks, ``git diff --cached``
shows only them, and ``stage-moves`` puts the review layout back. Nothing is committed.

| argument | default | meaning |
| --- | --- | --- |
| WORKTREE_NAME | required | worktree path or bare name |
| LOCATION | required | ``path/to/File.java:123`` |

### ixd wt stage-moves

Uncommit the change, stage its move hunks, and leave every code hunk unstaged for review.

```
ixd wt stage-moves [WORKTREE_NAME]
```

Puts the change back in the working tree (undoing ``wt commit``, never below the worktree's
base) and stages the mechanical part: renames, hunks of only ``package``/``import`` lines naming
a moved class, and Java files whose changes are only comments, blanks or such imports. ``git
diff --cached`` then shows the mechanical part and ``git diff`` the code to read. A worktree
stacked on this one cannot sync until this one is committed again or landed.

| argument | default | meaning |
| --- | --- | --- |
| WORKTREE_NAME | — | worktree path or bare name, defaulting to the one holding the current directory |

### ixd wt status

Show the branch, its refs, the changed files, added diagnostics, cited papers, and the last agent note.

```
ixd wt status [WORKTREE_NAME]
```

Shows the latest explicit wt handoff, falling back to the last Claude transcript note
for this worktree. Refs are ``origin/<branch>`` and
``archive/<branch>``. Diagnostics are what ``wt done`` refuses unless the definition of done
names them: log lines, counters, probes, and media outside ``tmp/``. Papers are the code citing
each paper the ticket names. A ticket's worktrees in other repositories are on an ``also:`` line.

| argument | default | meaning |
| --- | --- | --- |
| WORKTREE_NAME | — | worktree path or bare name, defaulting to the one holding the current directory |

### ixd wt sync

Rebase local commits onto the current base and keep loose edits uncommitted.

```
ixd wt sync [WORKTREE_NAME] [--base BASE] [--carry-base] [--build-host BUILD-HOST]
```

Only loose edits are parked temporarily. If a conflict stops the rebase, resolve the listed
files and run `continue`, or run `abort` to restore the previous state.

A worktree stacked with ``wt new --base`` replays onto its base branch instead. Afterwards the
tree is compiled and Maven's classes are copied over the IDE's ``target-ide/``, so F5 never runs
classes or registries older than the source; a failed build leaves the sync in place and exits 1.

| argument | default | meaning |
| --- | --- | --- |
| WORKTREE_NAME | — | worktree path or bare name, defaulting to the one holding the current directory |
| `--base` | — | stack this worktree on that worktree branch from now on (only its own change moves), or the main branch to unstack it |
| `--carry-base` | off | unstack onto the main branch with the base's commits in this change, base left as it was; an aborted run stays unstacked |
| `--build-host` | — | SSH host or local for Ixdar compilation |

### ixd wt watertight

Build each output of the changed DSLs headless; refuse one that is open or wound inward, naming the node.

```
ixd wt watertight [WORKTREE_NAME] [--file FILE] [--checkout CHECKOUT]
```

Like ``wt done``, refuse repair_mesh on generated geometry, including in group bodies.
Reserve it for external load_mesh inputs such as scans, optionally triangulated.
For changed film DSLs under assets/ or dsl/, mesh-topology checks each out_<material>,
final and export_mesh for boundary and non-manifold edges. Mark intentional openings with
``# open: <reason>`` on the output line or just above it.
All outputs, including bundled Ixdar DSLs, must have consistent winding, no inward shells
and no folds through their own shell. A new mirror may not hide a fault. No exemption applies.
``ixdar-cli mesh-dsl-winding`` names the first node that caused the fault.

| argument | default | meaning |
| --- | --- | --- |
| WORKTREE_NAME | — | worktree path or bare name whose changed DSLs are checked, defaulting to the one holding the current directory |
| `--file` | — | a ``.dsl`` file to check instead of the worktree's changed ones, whether or not it is production (repeatable) |
| `--checkout` | — | the Ixdar checkout to run the scene in instead of the ticket's worktree or the master slot |

### ixd wt watertight-sweep

Check every production DSL's outputs, and Ixdar's bundled DSLs' winding, and report each fault to ticket.

```
ixd wt watertight-sweep [--root ROOT] [--bundled BUNDLED] [--report REPORT] [--checkout CHECKOUT] [--timeout TIMEOUT]
```

``wt watertight``'s check over every ``.dsl`` under ``assets/`` and ``dsl/`` of cromwell_movie
(its main checkout unless ``--root`` names others), plus, with ``--bundled``, every DSL under an
Ixdar checkout's ``ixdar-app/src/main/resources/dsl`` (winding only). The Markdown report, by
default ``reports/watertight-sweep.md`` here, lists the open outputs, the exemptions, the
failures, every output wound inward with the first node where the winding turned, and those
nodes, one bug ticket each. The exit code is 1 when any output is refused.

| argument | default | meaning |
| --- | --- | --- |
| `--root` | — | a cromwell_movie checkout or worktree to sweep (repeatable), default the main checkout |
| `--bundled` | — | an Ixdar checkout whose bundled DSLs' winding is swept too (repeatable) |
| `--report` | — | where to write the Markdown report |
| `--checkout` | — | the Ixdar checkout to run the scene in instead of the master slot |
| `--timeout` | `600` | seconds one output may take to build before its scene is stopped |

<!-- END-GENERATED: ixd -->
