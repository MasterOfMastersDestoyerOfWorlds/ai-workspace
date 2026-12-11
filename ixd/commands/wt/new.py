"""Create a worktree and branch for a ticket."""

from typing import Annotated

from ... import citations, worktree
from ...registry import CliOption, cli_command

DEFAULT_REPO = "Ixdar"


@cli_command
def new(
    ticket: Annotated[str, CliOption(positional=True)],
    repo: Annotated[list[str], CliOption(multiple=True)] = (),
    base: str = "",
) -> int:
    """Create the worktree and branch off the main branch, seed it, and print the agent brief.

    The repository comes from the ticket: its ``repo`` field (``generate_board.py update ID --repo
    cromwell_movie``) names the repository under REPO_HOME whose ``.claude/worktrees/<ticket>`` gets
    the worktree, so work on a cromwell_movie ticket never edits that repository's main checkout.
    A ticket naming several repositories gets a worktree in each, all on a branch of the ticket's
    name; the brief lists them all. ``--repo`` overrides the ticket (repeat it for several), and a
    name with no ticket falls back to Ixdar. Every repository is checked before any worktree is
    made, so a missing one leaves nothing behind. When some of a ticket's repositories already have
    its worktree (a ticket that gained a repository), those are kept and only the missing ones are
    made.

    The branch takes the ticket's name, which is how `ixd wt done` and `ixd land` find the ticket to
    mark. The virtualenv is created up front so an agent's first command is not a cold install, and
    when difftastic is installed it becomes the repository's ``git difftool``, so a reformatted or
    rewrapped line reads as unchanged there. The
    brief that is printed is everything an agent needs to start: the repository and worktree
    path(s) to edit in, the ticket file, the verbs, and what is denied.

    When the ticket names papers (cite keys such as ``L03`` or ``LCK21a`` in its title, description,
    definition of done or ``cite-keys`` field, or an author and year such as "Liepa 2003"), the brief
    ends with every file, class and method whose comments or Javadoc cite each paper, and the
    section each cites, so the agent starts from what already implements the paper.

    With ``--base`` the worktree is stacked on another worktree's branch instead: it starts from that
    branch's tip, and `sync`, `commit` and `done` replay onto the base rather than the main branch,
    so its diff is only its own change. The base's change must be committed (`ixd wt commit`) for
    the stacked worktree to see it. Once the base lands and its branch is gone, the stacked worktree
    replays onto the main branch again; `ixd land` refuses it while the base is still unlanded.

    :param ticket: worktree and branch name, usually the ticket id such as craw-27
    :param repo: repository under REPO_HOME that gets the worktree, repeatable; default the ticket's repo
    :param base: stack on this worktree branch instead of the main branch
    """
    name = ticket.strip().lower()
    if not worktree.WORKTREE_NAME.match(name):
        raise SystemExit(f"{ticket!r} is not a usable worktree name (use letters, digits, - . _)")
    repos = list(repo) or worktree.ticket_repos(worktree.ticket_for(name)) or [DEFAULT_REPO]
    repositories = [worktree.CODE_ROOT / one for one in dict.fromkeys(repos)]
    present = [one for one in repositories if has_worktree(one, name)]
    if present and len(present) < len(repositories):
        for one in present:
            print(f"kept:     {one / '.claude' / 'worktrees' / name} (already there)")
        repositories = [one for one in repositories if one not in present]
    for repository in repositories:
        check_free(repository, name)
    for repository in repositories:
        create(repository, name, base)
    return 0


def has_worktree(repository, name):
    """Whether the repository already has this ticket's worktree, on the ticket's branch.

    :param repository: the repository's main checkout
    :param name: the worktree and branch name
    :return: True when ``.claude/worktrees/<name>`` exists and is checked out on branch ``name``
    """
    path = repository / ".claude" / "worktrees" / name
    if not path.exists():
        return False
    return worktree.git(path, "branch", "--show-current", check=False).strip() == name


def check_free(repository, name):
    """Refuse before anything is made when the repository cannot take a worktree called ``name``.

    :param repository: the repository's main checkout
    :param name: the worktree and branch name
    """
    if not (repository / ".git").exists():
        raise SystemExit(f"{repository} is not a git repository")
    path = repository / ".claude" / "worktrees" / name
    if path.exists():
        raise SystemExit(f"{path} already exists; pick another name or work in the one that is there")
    existing = worktree.git(repository, "rev-parse", "--verify", "--quiet", f"refs/heads/{name}", check=False)
    if existing:
        raise SystemExit(
            f"branch {name!r} already exists in {repository} ({existing[:8]}); pick another name"
        )


def create(repository, name, base):
    """Make one repository's worktree and branch, seed it and print its brief.

    :param repository: the repository's main checkout
    :param name: the worktree and branch name
    :param base: the branch to stack on, or ""
    """
    main_branch = worktree.main_branch_of(repository)
    path = repository / ".claude" / "worktrees" / name
    start = main_branch
    if base:
        start = base.strip().lower()
        if not worktree.git(
            repository, "rev-parse", "--verify", "--quiet", f"refs/heads/{start}", check=False
        ):
            raise SystemExit(f"base branch {start!r} does not exist")
        if start == main_branch:
            raise SystemExit(f"{start!r} is the main branch; leave --base off")
        if worktree.git(repository, "rev-list", "--count", f"{main_branch}..{start}") == "0":
            print(
                f"note: {start} has no commits on top of {main_branch}; commit its change with `ixd wt commit {start}` and run `ixd wt sync {name}` to pick it up"
            )
    path.parent.mkdir(parents=True, exist_ok=True)
    worktree.git(repository, "worktree", "add", "-b", name, str(path), start)
    if base:
        worktree.git(repository, "config", f"branch.{name}.{worktree.BASE_KEY}", start)
        worktree.git(
            repository,
            "config",
            f"branch.{name}.{worktree.FORK_KEY}",
            worktree.git(repository, "rev-parse", start),
        )
    worktree.seed_environment(path)
    print(worktree.brief_text(path, name, start))
    for line in citations.report_lines(path, worktree.ticket_for(name)):
        print(line)
