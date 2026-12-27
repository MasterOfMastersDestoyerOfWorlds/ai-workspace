#!/usr/bin/env python3
"""Serves the ``ixd review`` pages on localhost, with their ``file://`` images and links working.

A browser refuses ``file://`` images on an ``http://`` page, and the review pages name every
screenshot by its ``file:///`` URI. Each page is served with those URIs rewritten to ``/file/...``,
and ``/file/...`` serves the file, but only from under ``$REPO_HOME`` or the review folder.
``ticket_links.py`` starts this on first use: ``review_server.py <port> <review folder>``.
"""

import mimetypes
import os
import sys
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import unquote

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from ixd import paths  # noqa: E402

FILE_PREFIX = "/file/"


def allowed_roots(review):
    """The folders files may be served from."""
    return [Path(paths.repo_home()).resolve(), review.resolve()]


class Handler(BaseHTTPRequestHandler):
    """GET only: a review page, rewritten, or a file under an allowed root."""

    review = Path(".")

    def send(self, status, body, kind="text/plain; charset=utf-8"):
        """Writes one whole response."""
        self.send_response(status)
        self.send_header("Content-Type", kind)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):  # noqa: N802 (the http.server name)
        """Serves a page or a file."""
        path = unquote(self.path.split("?", 1)[0])
        if path.startswith(FILE_PREFIX):
            # The URL rewrite consumes the root slash of a POSIX file URI.
            filename = path[len(FILE_PREFIX) :]
            target = Path(filename if os.name == "nt" else "/" + filename).resolve()
            if not any(target.is_relative_to(root) for root in allowed_roots(self.review)):
                self.send(403, b"outside the served folders")
            elif not target.is_file():
                self.send(404, b"not found")
            else:
                kind = mimetypes.guess_type(target.name)[0] or "application/octet-stream"
                self.send(200, target.read_bytes(), kind)
            return
        page = (self.review / path.lstrip("/")).resolve()
        if path == "/" or not page.is_relative_to(self.review.resolve()) or not page.is_file():
            self.send(404, b"no such review page; links look like /DSL-152.html")
            return
        body = page.read_bytes()
        if page.suffix == ".html":
            body = body.replace(b"file:///", FILE_PREFIX.encode())
        self.send(200, body, mimetypes.guess_type(page.name)[0] or "text/html; charset=utf-8")

    def log_message(self, *args):
        """Silent: nobody reads this process's output."""


def main():
    """Serves until killed."""
    Handler.review = Path(sys.argv[2])
    ThreadingHTTPServer(("127.0.0.1", int(sys.argv[1])), Handler).serve_forever()


if __name__ == "__main__":
    main()
