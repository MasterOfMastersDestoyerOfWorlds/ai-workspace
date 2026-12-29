# ai-workspace

This repo is the hub for Claude settings across all of the user's projects. Sessions start here
and reach other repos (Ixdar, ixdar-tickets, autofix, obsidian) as additional directories.

## Repo layout

Every repo lives directly under `$REPO_HOME`, the parent directory of this checkout unless the
`REPO_HOME` environment variable says otherwise (`~/Code` on the user's machines; `ixd/paths.py`
resolves it, `README.md` explains it, `ixd setup` configures a new machine). Reach the repos by
absolute path, never by moving the session. Never write a machine-specific path into a tracked
file.

- `$REPO_HOME/ai-workspace` — this repo. `.claude/settings.json` (permissions, the deny list),
  `.claude/skills/`, `hooks/`, `ixd/` (the CLI: every command is a decorated function at
  `ixd/commands/<command>/<subcommand>.py`, and `README.md` plus `HELP.md` are generated from those
  docstrings by `ixd docs`; the shared engines are `worktree.py`, `diagnostics.py`, `machine.py`,
  `transcripts.py` and `paths.py`), `repos.json` and `reports/`. `ixd` is the only executable: `ixd wt`, `ixd land`,
  `ixd setup`, `ixd stats`, `ixd docs`, `ixd review` (the user's: a ticket's page in the browser
  plus its worktree in VS Code). The bare `wt`, `land` and `setup` names are gone. Run
  `ixd docs` after changing a docstring and `uv run black ixd hooks` after changing any Python here.
- `$REPO_HOME/Ixdar` — the Java/Maven application (`annotations`, `ixdar-app`) plus the
  `ixdar_automation_cli` Python CLI (`uv run ixdar-cli`). Agent worktrees live at
  `Ixdar/.claude/worktrees/<ticket>`; `Ixdar/CLAUDE.md` carries the code conventions.
- `$REPO_HOME/ixdar-tickets` — the live ticket store, branch `main` (see below).
- `$REPO_HOME/autofix` — the checkstyle configuration and the custom checks, built as the
  `autofix-tool` artifact that Ixdar's `maven-checkstyle-plugin` resolves from `~/.m2`. **There is
  no `checkstyle.xml` inside Ixdar** — do not search the filesystem for one. The rules are
  `autofix/src/main/resources/checkstyle.xml`, the custom modules
  (`JavadocDescriptionLengthCheck`, `MeaningfulDuplicateStringLiteralsCheck`,
  `SingleCallerHelperCheck`, `UnnecessaryFullyQualifiedNameCheck`) are under
  `src/main/java/ixdar/autofix/checkstyle/`, and the OpenRewrite recipes that fix violations
  automatically are next to them in `recipes/`. Changing a rule means editing autofix and
  reinstalling that artifact, not editing anything in Ixdar.
- `$REPO_HOME/obsidian` — the user's notes vault.

## Working directory

Never move the session's working directory out of this checkout of ai-workspace. Use absolute
paths into the other repos. If a project needs a repo-local feature (worktrees, project settings),
add or allow it in this repo's `.claude/settings.json` rather than relocating the session.

## No reversions

In every repo, never revert, delete or overwrite uncommitted work without an explicit yes from the
user, including changes you made earlier in the session. That covers removing code an experiment
left unused, undoing an approach that did not work, and deleting a file. A yes covers the one thing
it was given for: agreeing to try a change is not agreeing to delete what it replaced. When
something looks wrong or dead, say what it is and ask; until the answer, leave it in place. The one
exception is a file you created this session that nothing else touched. `Ixdar/CLAUDE.md`
("Uncommitted state") has the same rule and how a revert is listed when one is right.

None of this applies inside a linked worktree under `<repo>/.claude/worktrees/`. The snapshot
hook (see Hooks) saves the worktree before every tool call that reaches into it, so code deleted
there is never lost. Agents delete, replace and undo freely in a worktree and say in their report
what they removed. `ixd wt snapshots` and `ixd wt restore` bring any earlier state back. The rule
still holds in the main checkouts and in this repo.

## Experiments and diagnostics

An experiment the user asked for is finished in one of two ways:
- it shows the idea working in the engine (a scene run with a screenshot);
- it brings concrete evidence that the idea cannot work (numbers and screenshots that show why).

A result in between, or a list of options for the user to choose from, is not a finished
experiment. Agents, and this session when it relays their reports, run every diagnostic,
measurement and test the question needs without asking first. Each one's output goes under the
worktree's `tmp/` and is named in the report, so the evidence stays visible after the diagnostic
code is gone. What still comes to the user: choosing between approaches once the evidence is in,
and anything the permission check refused.

## Downloads

Anything from Wikimedia Commons (`commons.wikimedia.org`, `upload.wikimedia.org`) may be
downloaded without asking first. Record each file's name, source URL, author, year and licence
beside it (e.g. a `SOURCES.md` in the folder it lands in) and name the downloads in the report.
Downloads from anywhere else still need the user's yes.

## CLAUDE.md files

Never edit any `CLAUDE.md` (this one, Ixdar's, or any other repo's) unless the user asks for that
edit in so many words. Instructions here that say to keep docs in step do not count as asking. When
a change makes one stale, say so in the report and let the user decide.

## Reading files

Read source files with the Read tool, not `cat` or `sed -n` ranges, even when the harness says to
prefer Bash for reads: Read gives line numbers the next Edit anchors on, and one Read of the file
replaces a run of `sed -n 'a,bp'` calls for the next range. This overrides that harness
instruction for source, the same way the hooks override its preference for shell edits. Bash stays
right for logs, searches (`grep`, `rg`) and command output.

## No tests in this repo

**Scope: the files of this repo only.** This rule says nothing about Ixdar, ixdar-tickets or
autofix. An agent working on a ticket in any of those repos writes the tests that repo's own
CLAUDE.md and the ticket ask for, and must ignore this section entirely.

Nothing under `hooks/` or `ixd/` carries a test suite: no `test_*.py`, no pytest dependency, no
test runner in `pyproject.toml`. Verify a change here by running the tool or the hook and showing
its output.

## Commits

Never add `Co-Authored-By`, "Generated with", or any other attribution trailer to commit
messages, PR descriptions, or commit commands given to the user. Plain message only.

## Subagents

Agent-tool subagents default to sonnet (`CLAUDE_CODE_SUBAGENT_MODEL` in `.claude/settings.json`);
pass no `model` unless the user asks for a different one. Never use Fable: parallel Fable
subagents hit the Fable session rate limit and were killed mid-work. When relaunching an interrupted agent, tell it to inspect
`git status` and `git diff` in its worktree first and continue from the partial state.

When only one ticket is being worked on, do it in this session yourself: no Agent-tool subagent
and no separate session, so the user talks to the one doing the work. Subagents are for several
tickets at once.

Once a session is coordinating agents (several tickets in flight), it is the coordinator, not the
editor. It briefs agents, relays the user's notes, checks their renders and reports, and keeps the
tickets. A change to a ticket's code or models goes to that ticket's agent (resumed, or a new one
told to read `ixd wt status`), even when the coordinator can see the fix; finishing an agent's job
itself is wrong. Only very small things stay with the coordinator: a one- or two-line fix, a
launch entry, a ticket update, deleting a stray file.

For Ixdar tickets, agents work in `$REPO_HOME/Ixdar/.claude/worktrees/<ticket>` on a branch
of the same name and add a `.vscode/launch.json` entry plus screenshots under `tmp/` so the user
can verify with F5. Git inside a worktree goes through `ixd wt` (the bare `wt` is an alias;
installed from this repo's pyproject with `uv tool install --editable .`); it takes a worktree
path or a bare name such as `craw-27`, refuses the main checkout and the main branch, and
`git add`, `git commit`, `git merge` stay denied. The proposal includes all commits and loose edits since the worktree's
fork. Sync preserves local commits and restores loose edits as uncommitted changes.
The lifecycle is `wt new <ticket>` (create the worktree
and branch, seed its environment, print the brief an agent needs), `wt status <ticket>` (branch,
distance from master, its published and archived refs, changed files, added diagnostics, and the
last note of the agent that worked there — this is what a relaunch reads instead of a hand-written
brief), `wt sync <ticket>` (rebase local commits and restore loose edits), `wt launch-add <ticket> --scene <id>` (write the launch.json entry as JSONC, comments
intact) and `wt done <ticket>` (sync, refuse a ticket with no `review-summary` and a bug whose
`incident-check` does not name a capture of the incident's own case re-run with the fix, refuse
debugging scaffolding the ticket's definition of done
does not name — log lines, public counters, describe/dump helpers, sample limits, `*Probe.java`
files, found by `ixd/diagnostics.py` — refuse a node id the diff adds that no `.dsl` file in the
change calls, here or in the ticket's worktree of another repository, build, refuse when `ixdar-cli gen-docs --check` reports a
generated doc stale (Ixdar's CLAUDE.md command list, the CLI README and the dsl-modelling skill
are written from the code), run the ticket's `verify-tests` when it names any
(Maven `-Dtest` selectors set with `generate_board.py update ID --add-verify-test`; a selector
matching no test refuses), time the ticket's `perf-benchmarks` against master (selectors set with
`generate_board.py update ID --add-perf-benchmark`, required when the diff touches any `src/main`;
`ixd/perf.py` runs master's side twice in the detached `.claude/worktrees/.perf-baseline` checkout,
caches it per master commit, and refuses a failure or a regression beyond the two runs' spread
that the DoD does not accept with `Accepts perf regression <Selector>: <reason>`), run the entry,
check `tmp/` holds a screenshot, mark the ticket REVIEW,
refusing with a reason on any failed step; `verify-tests` never replace the launch entry or the
screenshot, every ticket needs both); `wt perf <ticket>` runs that benchmark check alone and never
marks the ticket; `wt new` and `wt status` also print a `papers:` list, the code whose comments
cite each of the ticket's cite keys with the section (`ixd/citations.py`; keys from the paper file
names, the ticket's text and `generate_board.py update ID --add-cite-key`); `wt snapshots <ticket>` lists the states the snapshot hook
saved and `wt restore <ticket> <n> <path>` copies a file or directory back out of one;
`commit -m` makes one squashed commit on top of master (only after a sync). Agents
leave their work uncommitted; they run `sync` when they need newer master. The
user alone merges to master, with `ixd land <name>` (sync, remove the launch.json entries named after a ticket while
other launch.json changes land, squash-commit with the ticket title as message, fast-forward
master, move a VS Code window showing the worktree back to the main checkout, remove the worktree
and branch, mark the ticket DONE, regenerate its review page, rebuild, then push each integration branch with all earlier
local commits). `--no-mark` skips publication. Retry failed pushes with the printed commands
without repeating the landing. The user can also close without merging with `ixd wt archive <name> --reason "..."` (commit the
diff where it sits, tag it `archive/<name>` with the reason, remove the worktree and branch, mark
the ticket ARCHIVED; `git worktree add <path> archive/<name>` brings it back). `land` and
`wt archive` are on the deny list in every spelling; never run them or suggest a way around them.
Those launch entries are verification aids that `land` strips because `wt launch-add` names them
`<TICKET-ID>: <scene>`; an entry a ticket means to keep (a new scene's) gets a plain name. Do not create `VERIFICATION.md` files; put verification results in the agent's
final report and on the ticket.

The `wt` docs an agent sees live in `Ixdar/CLAUDE.md` ("Worktrees and git"), which is the file a
ticket agent actually reads; keep the two in step when a verb changes.

## Ixdar tickets

The live ticket store is `$REPO_HOME/ixdar-tickets` (standalone clone, branch `main`). The
nested `Ixdar/ixdar-tickets` submodule is dead; do not use it.

- The user does not keep ticket numbers in their head. When talking to them, say what a ticket
  is about (the model, the bug, the feature) every time, with the id only as a label beside it.
- Link each ticket ID in replies to its review page, e.g. `[DSL-199](http://localhost:8790/DSL-199.html)`.
- Mutate tickets only through `uv run python generate_board.py create|update|mark`, never by
  hand-editing JSON. If the CLI lacks an option, extend the script first.
- Every note the user gives about a ticket's work (a correction, a decision, a reference, a
  verdict on a result) goes onto that ticket at once, word for word, with `--add-user-message`,
  and into its description or definition of done when it changes the work. Before asking the user
  anything about a ticket, read its user messages and recalled messages: the user must never have
  to repeat a note.
- `create` and `update` support `--blocked-by` / `--blocks` (reciprocal), `--unknown`,
  `--related-file`, repeatable `--subsystem`, and `--add-changes`.
- Every ticket has a kind: `create` needs `--kind bug` or `--kind feature`. A bug needs
  `--incident`: what went wrong and where, naming the ticket, file and capture that showed it.
  Its fix is shown with `update ID --incident-check "<what was re-run>; <what it shows>;
  tmp/<capture>.png"`, the incident's own case re-run with any workaround removed; `ixd review`
  shows both at the top of a bug.
- Check the VIEW, PATCH, MESH and VOYAGE epics for overlap before creating mesh or viewer tickets.
- States: TODO, IN_PROGRESS, REVIEW, DONE, PINNED, ARCHIVED (closed without landing, by
  `ixd wt archive`; the ticket files under `done/` next to DONE). When an agent's work is verified and waiting
  for the user to `land` it, mark the ticket REVIEW (`mark review ID`); DONE only after it is on
  master and every definition-of-done item holds.

## Hooks

`hooks/` holds plain-python Claude Code hooks, wired through the `hooks` key of
`.claude/settings.json`.

`snapshot_edit.py` runs before Edit, Write, MultiEdit, NotebookEdit and Bash. It acts when the call
reaches into a linked worktree: the file it edits, a worktree path in the shell command, or a
command started inside one. It then saves the worktree's files, new ones included and ignored
ones (`tmp/`, `target/`) left out, as a commit built through a temporary index, kept by
`refs/snapshots/<branch>/<n>`.
- It never touches the working files, the index, HEAD or the branch.
- It skips the snapshot when nothing changed, never blocks the call, and costs about 0.4 s.
- The refs live in the shared repository, so they outlive `land` and `wt archive`.
- The engine is `ixd/snapshots.py`; `ixd wt snapshots` and `ixd wt restore` read it back.

`jfr_guard.py` refuses Java Flight Recorder before Bash and points at async-profiler.
`land_events.py` (UserPromptSubmit) tells a session what the user landed or archived since its
last prompt.

`checkstyle_edit.py` runs after Edit and
Write: when the edited file is a `.java` file under an Ixdar checkout or worktree it audits that
one file with the configuration the build uses (`checkstyle.xml` off the autofix-tool artifact,
classpath cached in `~/.cache/ai-workspace-hooks/`) and returns the violations in about a second,
so JavadocDescriptionLength no longer costs a module compile. It also runs SingleCallerHelperCheck,
which the build leaves off, incrementally: only private methods with one or two callers declared
on lines the file's uncommitted diff adds are reported (a public one with two or fewer call sites,
all in its own file, likewise); there is no opt-out. `shell_edit_guard.py` runs before
Bash and refuses `sed -i`, `awk -i inplace`, `perl -pi`, python heredocs and `python -c` that
write files, and `cat`, `tee` or a redirection onto a tracked source path, pointing at Edit and
Write instead; it also refuses `cat` of four or more repository files, pointing at Read. Shell
writes under a `tmp/`, `target/` or scratchpad path stay allowed. `sleep_poll_guard.py` also runs
before Bash and refuses until-sleep and while-sleep loops, sleep-then-command chains and reads of
the harness task-output directory, pointing at the Monitor tool and `run_in_background`. These
hooks override the harness auto-mode instruction to prefer Bash for file edits: they are the
enforcement, and prompt-level bans were not.

## Quad layout papers

The papers Ixdar's quad-layout and patch code is built on are PDFs in `~/QuadLayoutsPapersCompleted`
(read), with more in `~/QuadLayoutsPapersToRead` and test meshes in `~/QuadLayoutsTestMeshes`. Files
are named `<cite key> | <first author> | <year> | <title>.pdf`, e.g. `LCK21a | Lyon | 2021 | Quad Layouts
via Constrained T‐Mesh Quantization.pdf`; the cite key is what code comments and tickets use (BZK09,
BCE*13, LCKB19, LCK21a, MPZ14). Before changing the quad-layout pipeline (cross field, seamless
parametrization, motorcycle graph, quantization, extraction, Coons and Gregory patches), read the
paper the stage implements (the Read tool takes a PDF's `pages`), plus Ixdar's `ARCHITECTURE.md`,
`QuadLayoutReparametrizationPseudocode.md` and the user's `obsidian/Notes/Quad Layouts.md`, and fix
failures the way the papers intend rather than adding workaround stages. Brief agents on such
tickets to do the same.

## Third-party code

When porting an algorithm, cite the source repository URL and its license in a comment at the
port site. Only permissive licenses (MIT, BSD, Apache) are acceptable: the code must stay
commercialisable. GPL and AGPL code is banned, including reading it for reference. No vendored
reference directories.
