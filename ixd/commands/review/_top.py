"""What the review page shows before everything else for a film ticket, and its link check.

* The reference section: the ``ixd compare`` images (reference beside render) first, then each
  Trellis part's ``concept.png`` beside the mesh preview it produced, or the ticket's
  ``references: none <reason>`` line, or an alert saying the comparison was never made. It does not
  judge the match; it puts the first thing the user does (look at the picture it was built from next
  to what came out) at the top of the page.
* The link report: after the page is rendered, every ``href`` and ``src`` is resolved
  (``ixd/review_integrity.py``) and the ones that do not are listed in an alert at the top, so a dead
  link is the first thing the page says rather than something the user finds by clicking. Local
  links are looked up on every render; film-site links are asked over HTTP only by the writer.

The reference section reads the film worktree's diff, so the writer renders it and the page shows
the stored HTML (``_store``).
"""

import html

from ... import compare, review_integrity
from ... import worktree as wt


def figure(file, caption):
    """One image, linked to itself, with a caption."""
    uri = html.escape(file.as_uri())
    return (
        f'<figure><a href="{uri}"><img src="{uri}" loading="lazy"></a>'
        f"<figcaption>{html.escape(caption)}</figcaption></figure>"
    )


def reference_section(ticket_id):
    """The reference comparison for a film ticket, or an empty string for any other ticket.

    :param ticket_id: the ticket id
    :return: a section's HTML
    """
    branch = str(ticket_id).lower()
    root = compare.film_root(branch)
    if root is None:
        return ""
    references, reason, _ = compare.all_references(branch, root)
    sheets = compare.compare_images(root, str(ticket_id))
    body = "".join(figure(sheet, f"{sheet.name} (reference left, render right)") for sheet in sheets)
    for part, concept in compare.concepts(root, compare.touched_parts(root)):
        preview = concept.parent / "preview.png"
        body += figure(concept, f"{part}: the Krea image the Trellis mesh was made from")
        if preview.is_file():
            body += figure(preview, f"{part}: the mesh it produced (preview.png)")
    css = ""
    if not sheets and reason is None:
        css = ' class="alert"'
        body = (
            f"<p><b>No reference comparison.</b> {len(references)} reference(s) are listed; "
            f"<code>ixd compare {html.escape(branch)}</code> has not put them beside the render, and "
            f"<code>ixd wt done</code> refuses until it has.</p>" + body
        )
    elif reason is not None and not sheets:
        body = f"<p>No reference: {html.escape(reason)}</p>" + body
    return f'<section{css}><h2>Reference and render</h2><div class="shots">{body}</div></section>'


def film_site_failures(page_html, page):
    """The page's film-site links that the site does not answer, checked over HTTP.

    A writer's step (``ixd review --refresh``, ``ixd wt done``): asking a server that is down
    costs seconds, so a page read takes the stored answer instead.
    """
    return [
        line
        for line in review_integrity.broken_links(page_html, page)
        if line.startswith(review_integrity.FILM_SERVER)
    ]


def with_link_report(page_html, page, film_failures=()):
    """The page with an alert listing its dead links added at the top of ``<main>``.

    Local links (``file://``, ``vscode://file``) are checked here, which is a file lookup each;
    film-site links are not asked again, the writer's answer for them is passed in.

    :param page_html: the rendered page
    :param page: where the page will be written, which relative links resolve against
    :param film_failures: the film-site links the writer found dead (``film_site_failures``)
    :return: the HTML, unchanged when every link resolves
    """
    links = review_integrity.LINK.findall(page_html)
    stored = [line for line in film_failures if any(line.startswith(f"{link}: ") for link in links)]
    broken = review_integrity.broken_links(page_html, page, check_site=False) + stored
    if not broken:
        return page_html
    items = "".join(f"<li><code>{html.escape(line)}</code></li>" for line in broken[:40])
    more = f"<p>... and {len(broken) - 40} more</p>" if len(broken) > 40 else ""
    alert = (
        f'<section class="alert"><h2>{len(broken)} link(s) on this page do not resolve</h2>'
        f"<ul>{items}</ul>{more}</section>"
    )
    return page_html.replace("<main>", "<main>" + alert, 1)
