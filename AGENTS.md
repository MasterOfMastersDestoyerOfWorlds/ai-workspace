# Workspace instructions

Start sessions in this checkout. Read CLAUDE.md here for the shared repository
map, preservation rules, diagnostics, ticket procedures, and acceptance criteria.
Its model names, tool names, permission settings and automatic hook assumptions
apply to Claude Code only. Use the equivalent tools available in this session.
For sibling repositories read their AGENTS.md or, if absent, CLAUDE.md before
editing. Resolve siblings with ixd.paths.repo_home() and use absolute paths.
Keep machine-specific paths out of tracked files.

## Protect the user's work

- Inspect status and diffs first. Preserve uncommitted work. Never assume a
  snapshot exists. Confirm recoverability before replacing work in a linked
  checkout. Never undo user changes without explicit permission.
- Use read-only Git commands. Use ixd wt for ticket worktrees and their Git
  operations. Leave proposed changes uncommitted unless asked. Landing and
  archiving belong to the user. Never bypass a refused operation.
- Only work in the relevant linked checkout for application tickets. Keep
  evidence in its tmp directory. A sibling may require separate write access.
  A path listed in documentation does not grant access.
- Use the patch tool for edits. Do not assume a shell command triggers file
  checks. If hooks are unavailable, disclose that before relying on them.
- Follow the host's delegation rules. Handle a single ticket directly.

## Resume and finish

Run `ixd wt status TICKET` first. Read the ticket and prior messages. Treat
handoff notes as historical context and verify them against the diff. Before
pausing or switching clients, run `ixd wt handoff TICKET --note "…"` with
progress, failed approaches, checks, evidence paths, and outstanding work.
Use the full worktree path for a specific repository in a multi-repo ticket.
Use `ixd wt done` for ticket verification. For this tooling repo verify by
running the changed commands directly, format changed Python with Black and
regenerate command help with `ixd docs`.

Shared workflows are indexed by `.agents/skills`. Run `ixd agent doctor`
to check the local integration. See MIGRATION.md for scope and limitations.
