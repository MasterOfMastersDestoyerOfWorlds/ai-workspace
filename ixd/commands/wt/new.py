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

    The worktree goes in ``.ixd/worktrees`` by default in each repository the ticket's ``repo``
    field names (Ixdar when there is no ticket), on a branch named after the ticket, which is how
    ``wt done`` and ``land`` find the ticket. All repositories are checked first, so a missing one
    leaves nothing behind, and existing worktrees of the ticket are kept. The virtualenv is created
    up front, difftastic, when installed, becomes the ``git difftool``, and an Ixdar worktree gets
    ``tmp/scene-host.json`` when ``ixd setup --scene-host`` names one. The brief lists the worktree
    paths, the ticket file, the verbs, what is denied, and the code citing the ticket's papers.

    :param ticket: worktree and branch name, usually the ticket id such as craw-27
    :param repo: repository under REPO_HOME that gets the worktree, repeatable; default the ticket's repo
    :param base: stack on this worktree branch instead of the main branch; sync, commit and done replay onto it, and it sees only the base's committed work (ixd wt commit)
    """
    name = ticket.strip().lower()
    if not worktree.WORKTREE_NAME.match(name):
        raise SystemExit(f"{ticket!r} is not a usable worktree name (use letters, digits, - . _)")
    repos = list(repo) or worktree.ticket_repos(worktree.ticket_for(name)) or [DEFAULT_REPO]
    repositories = [worktree.CODE_ROOT / one for one in dict.fromkeys(repos)]
    present = [one for one in repositories if has_worktree(one, name)]
    if present and len(present) < len(repositories):
        for one in present:
            print(f"kept:     {worktree.worktree_slot(one, name)} (already there)")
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
    :return: True when the selected slot exists and is checked out on branch ``name``
    """
    path = worktree.worktree_slot(repository, name)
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
    path = worktree.worktree_slot(repository, name)
    if path.parent.parent.name == ".ixd" and not worktree.git(
        repository, "check-ignore", ".ixd/worktrees/probe/file", check=False
    ):
        raise SystemExit(f"Ignore .ixd/worktrees/ in {repository} before using the ixd layout")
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
    path = worktree.worktree_slot(repository, name)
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
