"""Open a ticket for review: its page in the browser and its worktree in VS Code."""

import json
import re
import shutil
import time
import webbrowser
from datetime import datetime
from pathlib import Path
from typing import Annotated

from ... import compare, editor, review_server, worktree
from ... import review_integrity as integrity
from . import _desktop as desktop
from . import _actions as actions
from . import _menu as menu
from . import _page as review_page
from . import _store as store
from . import _top as top
from ...registry import CliOption, cli_command

DESCRIPTION_WIDTH = 160


CLOSED = ("DONE", "ARCHIVED")
REVIEW_AT = "review-at"


def status_of(ticket):
    """The ticket's status, upper-cased."""
    return str(ticket.get("status", "")).upper()


def live_tickets():
    """Every ticket under ``content/``, as {id: ticket JSON}."""
    found = {}
    for path in sorted((worktree.TICKET_REPO / "content").glob("*/*.json")):
        try:
            ticket = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        if isinstance(ticket, dict):
            found[str(ticket.get("id", path.stem)).upper()] = ticket
    return found


def dependents(tickets):
    """Each ticket's open dependents, direct or through a chain, as {id: set of ids}.

    A link counts from either side (``blocks`` on the blocker, ``blocked-by`` on the blocked), and
    only tickets that are not DONE or ARCHIVED count as dependents.
    """
    direct = {ticket_id: set() for ticket_id in tickets}
    for ticket_id, ticket in tickets.items():
        for blocked in ticket.get("blocks") or []:
            direct.setdefault(ticket_id, set()).add(str(blocked).upper())
        for blocker in ticket.get("blocked-by") or []:
            direct.setdefault(str(blocker).upper(), set()).add(ticket_id)
    open_ids = {ticket_id for ticket_id, ticket in tickets.items() if status_of(ticket) not in CLOSED}
    found = {}
    for ticket_id in tickets:
        seen, stack = set(), list(direct.get(ticket_id, ()))
        while stack:
            other = stack.pop()
            if other in seen or other == ticket_id:
                continue
            seen.add(other)
            stack += direct.get(other, ())
        found[ticket_id] = seen & open_ids
    return found


def done_time(ticket_id, ticket):
    """When the ticket was handed back for review, as a datetime, or None when nothing says.

    ``review-at``, which ``generate_board.py mark review`` stamps, when the ticket has it. A
    ticket marked before that field existed falls back to its worktree's
    ``tmp/<id>-launch.png``, the screenshot ``ixd wt done`` takes just before it marks REVIEW.
    """
    stamp = ticket.get(REVIEW_AT)
    if stamp:
        try:
            return datetime.strptime(stamp, "%Y-%m-%dT%H:%M:%S%z")
        except ValueError:
            pass
    path = worktree_of(ticket_id, ticket)
    shot = path / "tmp" / f"{ticket_id.lower()}-launch.png" if path else None
    if shot is not None and shot.exists():
        return datetime.fromtimestamp(shot.stat().st_mtime).astimezone()
    return None


def review_tickets():
    """Every live ticket in the REVIEW state, as (id, ticket JSON, score, done time), the most
    recently done first; tickets with no done time go last, by id.

    The score is how many open tickets depend on the ticket, directly or through a chain.
    """
    tickets = live_tickets()
    scores = {ticket_id: len(ids) for ticket_id, ids in dependents(tickets).items()}
    found = [
        (ticket_id, ticket, scores[ticket_id], done_time(ticket_id, ticket))
        for ticket_id, ticket in tickets.items()
        if status_of(ticket) == "REVIEW"
    ]
    return sorted(
        found, key=lambda item: (item[3] is None, -(item[3].timestamp() if item[3] else 0), item[0])
    )


def when(moment):
    """A done time as the menu shows it: the time today, the date and time before today."""
    if moment is None:
        return "     --     "
    local = moment.astimezone()
    return local.strftime("%H:%M" if local.date() == datetime.now().date() else "%b %d %H:%M").rjust(12)


def worktrees_of(ticket_id, ticket):
    """The ticket's worktrees, one per repository its ``repo`` field names (Ixdar's as a fallback).

    A directory without a ``.git`` entry is what an editor leaves after ``land`` removed the
    worktree, so it does not count.

    :param ticket_id: the ticket id, whose lower-cased form names the worktree
    :param ticket: the ticket JSON
    :return: the worktree directories, in the order the ticket names its repositories
    """
    named = worktree.ticket_repos(ticket)
    repos = named if len(named) > 1 else [*named, "Ixdar"]
    found = []
    for repo in dict.fromkeys(repos):
        candidate = worktree.worktree_slot(worktree.CODE_ROOT / repo, ticket_id.lower())
        if (candidate / ".git").exists():
            found.append(candidate)
    return found if len(named) > 1 else found[:1]


def worktree_of(ticket_id, ticket):
    """The ticket's first worktree, whose diff the page reads, or None."""
    found = worktrees_of(ticket_id, ticket)
    return found[0] if found else None


def one_line(text, width=DESCRIPTION_WIDTH):
    """Text squashed onto one line and cut at a word boundary."""
    flat = " ".join(str(text).split())
    return flat if len(flat) <= width else flat[:width].rsplit(" ", 1)[0] + " ..."


def choose():
    """Show the REVIEW tickets as a menu and return the id picked, or None."""
    tickets = review_tickets()
    if not tickets:
        print("no tickets are in REVIEW")
        return None
    entries = []
    for ticket_id, ticket, score, done in tickets:
        marker = "" if worktree_of(ticket_id, ticket) else "  (no worktree)"
        entry = [f"{when(done)} [{score:>2}] {ticket_id:<11} {ticket.get('title', '')}{marker}"]
        if ticket.get("description"):
            entry.append(one_line(ticket["description"]))
        entries.append(entry)
    index = menu.pick(entries)
    return None if index is None else tickets[index][0]


def focus_editor(path):
    """Bring up the VS Code window on the worktree, opening one when none shows it.

    ``code <folder>`` already does both: it focuses the window that has the folder open and opens
    a new window otherwise. The window list is read first only to say which of the two happened,
    from the window manager (milliseconds), never from ``code --status`` (seconds). ``code`` is
    started and not waited for: its command line takes over a second to hand the folder to the
    running VS Code and return.
    """
    if not shutil.which(editor.CODE):
        print(f"== VS Code: no `{editor.CODE}` on PATH")
        return
    windows = editor.editor_windows(path)
    # From home, never the worktree: see editor.started_inside.
    if not editor.start_code([str(path)], Path.home()):
        print(f"== VS Code: `{editor.CODE} {path}` could not be started")
        return
    if windows is None:
        print(f"== VS Code: asked to show {path.name}")
    else:
        print(f"== VS Code: {'focusing the window on' if windows else 'opening a new window on'} {path.name}")


def print_review_list():
    """Print the REVIEW list's problems as the last writer stored them, and how old that is.

    The check itself (``review_integrity.problems``, a git run per REVIEW worktree) runs in
    ``ixd wt done`` and ``ixd review --refresh``, never here.
    """
    stored = store.read_list()
    if stored is None:
        print("== review list: not checked yet; `ixd review --refresh` checks it")
        return
    found, written, by, moved = stored
    when = f"checked by {by} at {store.age(written)}" + (
        f"; stale, {', '.join(moved)} entered or left REVIEW since: `ixd review --refresh` rechecks"
        if moved
        else ""
    )
    if not found:
        print(
            f"== review list: every REVIEW ticket is listed, has a worktree and has a change to review ({when})"
        )
        return
    print(f"== review list: {len(found)} problem(s) ({when})")
    for line in found:
        print(f"   {line}")


def write_page(ticket_id, data, ticket_path, path, record):
    """Render the ticket's page from its stored results and write it to the page cache.

    :return: the page file
    """
    render_pages({ticket_id: (data, ticket_path, path, record)})
    return review_page.page_path(ticket_id)


def render_pages(pending=None):
    """Render all tickets, or a requested page and any missing linked pages, including cycles."""
    if pending is None:
        pending = {key: None for key in integrity.stored_tickets()}
    store.cache_dir().mkdir(parents=True, exist_ok=True)
    rendered = {}
    while pending:
        key, inputs = pending.popitem()
        page = review_page.page_path(key)
        if inputs is None:
            source = worktree.ticket_path_for(key)
            if not source:
                continue
            ticket = json.loads(source.read_text(encoding="utf-8"))
            inputs = ticket, source, worktree_of(key, ticket), store.read_record(key)
        html = review_page.render(*inputs)
        rendered[page] = html, (inputs[-1] or {}).get("film_links", ())
        for other in re.findall(r'data-ticket="([A-Z][A-Z0-9-]*-[0-9]+)"', html):
            target = review_page.page_path(other)
            if target not in rendered and not target.exists():
                pending.setdefault(other, None)
    # A pair of tickets can link to each other. Publish both before checking either.
    for page, (html, _) in rendered.items():
        page.write_text(html, encoding="utf-8")
    for page, (html, failures) in rendered.items():
        checked = top.with_link_report(html, page, failures)
        if checked != html:
            page.write_text(checked, encoding="utf-8")
    return len(rendered)


def refresh_ticket(ticket_id, by):
    """Compute every check the ticket's page shows, store it, and rewrite the page from it.

    The writer's half of the page: ``ixd wt done`` calls it once the worktree passed, and
    ``ixd review --refresh`` on demand.

    :param ticket_id: the ticket id
    :param by: the step that is writing, which the page names
    :return: the page file, or None when there is no such ticket
    """
    ticket_id = ticket_id.strip().upper()
    ticket_path = worktree.ticket_path_for(ticket_id)
    if ticket_path is None:
        return None
    data = json.loads(ticket_path.read_text(encoding="utf-8"))
    paths = worktrees_of(ticket_id, data)
    path = paths[0] if paths else None
    film = compare.film_root(ticket_id.lower())
    # Stamped before the checks run, so an edit made while they run leaves the record stale.
    stamps = store.stamps(list(dict.fromkeys([*paths, *([film] if film else [])])))
    document = review_page.stored_results(ticket_id, path)
    html = review_page.render(data, ticket_path, path, {**document, "stale": []})
    document["film_links"] = top.film_site_failures(html, review_page.page_path(ticket_id))
    store.write_record(ticket_id, by, document, stamps)
    return write_page(ticket_id, data, ticket_path, path, store.read_record(ticket_id))


def refresh_list(by):
    """Run the REVIEW list's integrity check and store what it found."""
    review_ids = [ticket_id for ticket_id, *_ in review_tickets()]
    store.write_list(by, integrity.problems(), review_ids)


def refresh_all():
    """Refresh every ticket in REVIEW and the REVIEW list, printing each page written."""
    for ticket_id, *_ in review_tickets():
        started = time.perf_counter()
        page = refresh_ticket(ticket_id, "ixd review --refresh")
        print(f"== {ticket_id}: {page} ({time.perf_counter() - started:.1f} s)")
    refresh_list("ixd review --refresh")
    print_review_list()


def arrange(url, path):
    """On Hyprland, put the page and the VS Code window on two adjacent free workspaces.

    The page goes on the first workspace right of every one in use and VS Code on the next, and
    the view switches to the page. A VS Code window already showing the worktree is moved there
    rather than duplicated, and the workspace it leaves does not count as in use.

    :param url: the served review page
    :param path: the worktree to show in VS Code, or None for the page alone
    """
    existing = desktop.editor_window(path, editor.shows_folder) if path else None
    page_workspace, editor_workspace = desktop.free_pair(ignore={existing} if existing else ())
    placed = desktop.open_page(url, page_workspace)
    if placed == "placed":
        print(f"== page: on workspace {page_workspace}")
    elif placed == "stayed":
        print(f"== page: opened, but its window would not move to workspace {page_workspace}")
    else:
        webbrowser.open(url)
        print("== page: opened in the browser (no new window appeared to move)")
    if path is not None:
        outcome = desktop.open_editor(path, editor_workspace, existing, editor.run_code)
        if outcome in ("moved", "opened"):
            print(f"== VS Code: {outcome} the window on {path.name} to workspace {editor_workspace}")
        else:
            print(f"== VS Code: {outcome}")
    desktop.show(page_workspace)


@cli_command
def review(
    ticket: Annotated[str, CliOption(positional=True)] = "",
    no_editor: bool = False,
    page_only: bool = False,
    refresh: bool = False,
) -> int:
    """Open a ticket's page in the browser and its worktree in VS Code, or pick one in REVIEW.

    The browser opens ``http://localhost:8790/<ID>.html``. The command starts the local review
    server if needed. The page shows the request, changes, reference images,
    launch entry, measurements and definition of done. Missing linked ticket pages are generated too.
    Ticket actions can mark a reviewed ticket DONE and regenerate the board and all pages.
    The command starts a local listener on 127.0.0.1:18766 for these actions and prints REVIEW list problems.

    :param ticket: ticket id such as ``craw-29``; omit it to pick one of the tickets in REVIEW, most recently done first, with the count of open tickets depending on it
    :param no_editor: open only the page, leaving VS Code alone
    :param page_only: write the page and print its path; open no browser or editor, move no window
    :param refresh: recompute and store the ticket's checks (and the REVIEW list's) before opening;
        with no ticket, refresh every ticket in REVIEW and open nothing
    """
    actions.ensure_running()
    if refresh and not ticket:
        refresh_all()
        return 0
    ticket_id = ticket or choose()
    if not ticket_id:
        return 0
    ticket_id = ticket_id.strip().upper()
    ticket_path = worktree.ticket_path_for(ticket_id)
    if ticket_path is None:
        raise SystemExit(f"no ticket {ticket_id} under {worktree.TICKET_REPO}/content or done")
    if refresh:
        refresh_ticket(ticket_id, "ixd review --refresh")
        refresh_list("ixd review --refresh")
    data = json.loads(ticket_path.read_text(encoding="utf-8"))
    paths = worktrees_of(ticket_id, data)
    path = paths[0] if paths else None
    if len(paths) > 1:
        print(
            f"== worktrees: {', '.join(str(one) for one in paths)}; the page reads the diff of {path.parent.parent.parent.name}"
        )
    record = store.read_record(ticket_id)
    page = write_page(ticket_id, data, ticket_path, path, record)
    try:
        url = None if page_only else review_server.page_url(page)
    except OSError as error:
        raise SystemExit(f"Cannot open the review page: {error}") from error
    print(f"== page: {url or page}")
    if path is not None:
        if record is None:
            print(
                f"== stored checks: none yet; `ixd review {ticket_id} --refresh` or `ixd wt done` writes them"
            )
        elif record["stale"]:
            print(
                f"== stored checks: stale ({'; '.join(record['stale'])}); `ixd review {ticket_id} --refresh`"
            )
    if page_only:
        return 0
    print_review_list()
    if path is None:
        print(f"== VS Code: {ticket_id} has no worktree")
    if desktop.available():
        arrange(url, None if no_editor else path)
    else:
        webbrowser.open(url)
        if path is not None and not no_editor:
            focus_editor(path)
    if not no_editor:
        for other in paths[1:]:
            focus_editor(other)
    return 0
