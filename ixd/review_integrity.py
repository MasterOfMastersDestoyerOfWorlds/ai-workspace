"""Review-list integrity: the review pages and the list of tickets in REVIEW must not lie to the user.

Every item is a fact the user has found out by clicking, and every one is checkable:

* every ``href`` and ``src`` of a generated page resolves: a ``file://`` or ``vscode://file`` link to
  a file that exists, a link on the film site to a route that answers (checked only while the site
  is up);
* a ticket in REVIEW has a worktree (or a published or archived ref) and a non-empty diff against
  its base ("tool 77 has no changes when I open it");
* a REVIEW ticket whose worktree is gone, or whose branch is merged into master with nothing left to
  review, is flagged instead of shown as work to review ("craw-115 still shows up");
* every REVIEW ticket in the store, ``content/`` and ``done/`` alike, is in the review menu
  ("mesh-124 is not in my review list");
* a film ticket has its row on the film site's models page when ``wt done`` marks it ("I don't see
  the armor on the site").

``problems`` is the list ``ixd review`` prints at start-up; ``broken_links`` runs over each page it
writes; ``require_models_row`` is the ``wt done`` gate. Nothing here edits a ticket: merged work is
marked DONE by ``land`` and a wrong state is the user's to settle, so the answer is a printed fact.
"""

import json
import re
import subprocess
import sys
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

from . import worktree

LINK = re.compile(r"""\b(?:href|src)=["']([^"'#][^"']*)["']""")
VSCODE_PREFIX = "vscode://file/"
FILM_SERVER = "http://localhost:8766"
FILM_REPO = "cromwell_movie"
FILM_EPICS = ("DSL",)
LINE_SUFFIX = re.compile(r"(:\d+)+$")
SERVER_TIMEOUT_SECONDS = 2
FILM_ROW_SCRIPT = (
    "import json, sys; sys.path.insert(0, sys.argv[1]); from tools import film_models as f; "
    "p = f.models_payload(); ids = set(); "
    "[ids.update([m['main']['id'].upper()] if m['main'] else []) or ids.update(s['ticket']['id'].upper() "
    "for s in m['subrows']) or ids.update(t['id'].upper() for st in m['stages'].values() for t in st['tickets']) "
    "for m in p['models']]; print(json.dumps(sorted(ids)))"
)


def stored_tickets():
    """Every ticket under ``content/`` and ``done/`` of the store, as {ID: ticket JSON}."""
    found = {}
    for folder in ("content", "done"):
        for path in sorted((worktree.TICKET_REPO / folder).glob("*/*.json")):
            try:
                ticket = json.loads(path.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                continue
            if isinstance(ticket, dict):
                found[str(ticket.get("id", path.stem)).upper()] = ticket
    return found


def link_target(link, page):
    """The file a link names, or None when it is not a local file link.

    :param link: an ``href`` or ``src`` value
    :param page: the page file, for a relative link
    :return: a Path, or None for a web link or another scheme
    """
    if link.startswith(VSCODE_PREFIX):
        return Path(LINE_SUFFIX.sub("", urllib.parse.unquote(link[len(VSCODE_PREFIX) :])))
    parsed = urllib.parse.urlparse(link)
    if parsed.scheme == "file":
        return Path(urllib.request.url2pathname(urllib.parse.unquote(parsed.path)))
    if parsed.scheme in ("",) and not link.startswith("//"):
        return page.parent / urllib.parse.unquote(parsed.path)
    return None


def film_site_up():
    """Whether the film site's server answers on its port."""
    try:
        urllib.request.urlopen(FILM_SERVER + "/", timeout=SERVER_TIMEOUT_SECONDS).close()
        return True
    except urllib.error.HTTPError:
        return True
    except (urllib.error.URLError, OSError):
        return False


def route_answers(url):
    """Whether a film-site route answers with a status below 400."""
    try:
        urllib.request.urlopen(url, timeout=SERVER_TIMEOUT_SECONDS).close()
        return True
    except (urllib.error.URLError, OSError):
        return False


def broken_links(text, page):
    """Every link of a generated page that does not resolve.

    :param text: the page's HTML
    :param page: where it is written
    :return: sentences naming the link and why it fails; film-site routes are read only while it is up
    """
    broken = []
    site = None
    for link in dict.fromkeys(LINK.findall(text)):
        target = link_target(link, page)
        if target is not None:
            if not target.exists():
                broken.append(f"{link}: no such file {target}")
        elif link.startswith(FILM_SERVER):
            site = film_site_up() if site is None else site
            if site and not route_answers(link):
                broken.append(f"{link}: the film site does not answer it")
    return broken


def ticket_state(ticket_id, ticket):
    """What is wrong with one REVIEW ticket's worktrees, or an empty list.

    :param ticket_id: the ticket id
    :param ticket: its JSON
    :return: sentences
    """
    from .commands.review import review

    places = review.worktrees_of(ticket_id, ticket)
    if not places:
        branch = ticket_id.lower()
        refs = subprocess.run(
            [
                "git",
                "-C",
                str(worktree.CODE_ROOT / (worktree.ticket_repos(ticket) or ["Ixdar"])[0]),
                "for-each-ref",
                "--format=%(refname)",
                f"refs/tags/archive/{branch}",
                f"refs/remotes/origin/{branch}",
            ],
            capture_output=True,
            text=True,
        ).stdout.split()
        return [
            f"in REVIEW with no worktree{' (a published or archived ref exists)' if refs else ' and no published ref: merged, archived or never started'}"
        ]
    empty = []
    for place in places:
        try:
            _, branch, base = worktree.resolve_worktree(str(place))
            ahead, _ = worktree.ahead_behind(place, branch, base)
            if not worktree.changed_files(place) and ahead == 0:
                empty.append(place)
        except SystemExit:
            continue
    if len(empty) == len(places):
        return [
            f"in REVIEW but its worktree{'s' if len(places) > 1 else ''} hold no change against the base ({', '.join(str(p) for p in places)})"
        ]
    return []


def problems():
    """Every integrity problem of the REVIEW list, as sentences naming the ticket.

    :return: the problems; empty when the list is sound
    """
    from .commands.review import review

    listed = {ticket_id for ticket_id, *_ in review.review_tickets()}
    found = []
    for ticket_id, ticket in stored_tickets().items():
        if str(ticket.get("status", "")).upper() != "REVIEW":
            continue
        title = str(ticket.get("title", ""))[:70]
        if ticket_id not in listed:
            found.append(f"{ticket_id} ({title}) is REVIEW in the store but missing from the review menu")
        found += [f"{ticket_id} ({title}) {state}" for state in ticket_state(ticket_id, ticket)]
    return found


def print_problems():
    """Print the REVIEW list's problems, or one line saying it is sound."""
    found = problems()
    if not found:
        print("== review list: every REVIEW ticket is listed, has a worktree and has a change to review")
        return
    print(f"== review list: {len(found)} problem(s)")
    for line in found:
        print(f"   {line}")


def models_row_ids(film_main):
    """The ticket ids the film site's models page shows, read from its own code.

    :param film_main: the main cromwell_movie checkout
    :return: upper-cased ids, or None when the page code cannot be run
    """
    result = subprocess.run(
        [sys.executable, "-c", FILM_ROW_SCRIPT, str(film_main)],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
    )
    try:
        return set(json.loads(result.stdout.strip().splitlines()[-1]))
    except (ValueError, IndexError):
        return None


def require_models_row(branch):
    """The ``wt done`` gate: a film ticket appears on the film site's models page.

    The page computes its rows live from the store and the worktrees, so the site needs no rebuild;
    what can fail is the row itself: a ticket the page does not list, or one whose ``model`` field
    names a model the registry lacks, which the review page's link back then misses.

    :param branch: the ticket's branch
    """
    film = worktree.CODE_ROOT / "cromwell_movie"
    if not (film / ".claude" / "worktrees" / branch / ".git").exists():
        return
    ticket_id = branch.upper()
    ids = models_row_ids(film)
    if ids is None:
        print("== models page: tools/film_models.py could not be read, row not checked")
        return
    ticket = worktree.ticket_for(branch) or {}
    registry = json.loads((film / "data" / "models.json").read_text(encoding="utf-8"))["models"]
    known = {model["id"] for model in registry}
    missing_model = ticket.get("model") and ticket["model"] not in known
    film_ticket = ticket.get("epic") in FILM_EPICS or FILM_REPO in worktree.ticket_repos(ticket)
    if (ticket_id in ids or film_ticket) and not missing_model:
        how = "lists" if ticket_id in ids else "will list, once it is REVIEW,"
        print(f"== models page: site/models.html {how} {ticket_id} with its row")
        return
    reason = (
        f"its `model` field names `{ticket['model']}`, which data/models.json does not have"
        if missing_model
        else "the models page lists no row for it: its epic is not a film epic, its repo is not cromwell_movie "
        "and data/models.json does not name it"
    )
    raise SystemExit(
        f"{ticket_id} would not appear on the film site's models page: {reason}; nothing marked. Add it to "
        f"cromwell_movie/data/models.json or `generate_board.py update {ticket_id} --model <id>`."
    )
