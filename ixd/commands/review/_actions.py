"""Local POST actions for file-based ticket pages. Never serve the ticket store over HTTP."""

import hashlib
import hmac
import os
import re
import secrets
import socket
import subprocess
import sys
from http.server import BaseHTTPRequestHandler, HTTPServer

from ... import worktree
from . import _store

HOST = "127.0.0.1"
PORT = 18766
ORIGINS = {"null", "http://localhost:8766", "http://127.0.0.1:8766"}
TICKET = r"[A-Z][A-Z0-9-]*-[0-9]+"


def token(ticket):
    """Only a page with a locally issued ticket token can submit an action."""
    path = _store.cache_dir() / ".actions-key"
    if not path.exists():
        path.parent.mkdir(parents=True, exist_ok=True)
        try:
            with os.fdopen(os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600), "wb") as out:
                out.write(secrets.token_bytes(32))
        except FileExistsError:
            pass
    key = path.read_bytes()
    if len(key) != 32:
        raise ValueError("Invalid review actions key")
    return hmac.new(key, ticket.encode(), hashlib.sha256).hexdigest()


def dropdown(ticket, status):
    """Ask for confirmation before changing status. Regeneration is also available independently."""
    if not re.fullmatch(TICKET, ticket):
        return ""
    done = '<option value="done">Mark done and regenerate all pages</option>' if status == "REVIEW" else ""
    return f"""
    <select class="button secondary" aria-label="Ticket actions" id="ticket-actions">
      <option value="">Ticket actions</option>{done}
      <option value="pages">Regenerate all pages</option>
    </select>
    <noscript>Enable JavaScript to use ticket actions.</noscript>
    <div id="confirm-done" hidden>
      Has the work landed? Worktrees will stay unchanged.
      <button class="button" id="apply-done">Mark {ticket} DONE</button>
      <button class="button secondary" id="cancel-done">Cancel</button>
    </div>
    <output id="action-result" role="status"></output>
    <button class="button secondary" id="reload-review" hidden>Reload updated page</button>
    <script>
    (() => {{
    const menu = document.getElementById('ticket-actions');
    const result = document.getElementById('action-result');
    const confirmDone = document.getElementById('confirm-done');
    const reload = document.getElementById('reload-review');
    reload.onclick = () => location.reload();
    menu.onchange = () => {{
      const action = menu.value;
      confirmDone.hidden = action !== 'done';
      result.textContent = '';
      if (action === 'done') document.getElementById('apply-done').focus();
      if (action === 'pages') submitAction(action);
    }};
    document.getElementById('cancel-done').onclick = () => {{
      confirmDone.hidden = true;
      menu.value = '';
      result.textContent = 'Cancelled. No changes made.';
    }};
    document.getElementById('apply-done').onclick = () => submitAction('done');
    async function submitAction(action) {{
      confirmDone.hidden = true;
      menu.disabled = true;
      menu.value = '';
      result.textContent = 'Updating the board and regenerating ticket pages…';
      try {{
        const response = await fetch('http://{HOST}:{PORT}/{ticket}/' + action,
          {{method:'POST', body:'{token(ticket)}', redirect:'error', signal:AbortSignal.timeout(180000)}});
        const message = await response.text();
        if (!response.ok) {{
          result.textContent = message || 'Request failed (HTTP ' + response.status + ').';
          return;
        }}
        if (action === 'done') {{
          const badge = document.querySelector('.badge.status');
          badge.textContent = 'DONE';
          badge.style.background = 'var(--done)';
        }}
        result.textContent = (action === 'done' ? '{ticket} marked DONE. ' : '') + message;
        reload.hidden = false;
      }} catch {{
        result.textContent = 'Could not confirm the result. Run ixd review {ticket} --page-only and reload to check.';
      }} finally {{ menu.disabled = !reload.hidden; }}
    }}
    }})();
    </script>"""


def perform(ticket, action):
    """Use the ticket CLI's normal merge guard and board generation, then update all cached pages."""
    from . import review

    current = worktree.ticket_for(ticket)
    if not current or (action == "done" and review.status_of(current) != "REVIEW"):
        return 409, "Ticket missing or no longer in review. Reload the page."
    args = ["mark", "done", ticket] if action == "done" else ["board"]
    run = subprocess.run(
        ["uv", "run", "python", "generate_board.py", *args],
        cwd=worktree.TICKET_REPO,
        capture_output=True,
        text=True,
        timeout=120,
    )
    if run.returncode:
        return 409, (run.stderr or run.stdout)[-2000:]
    try:
        count = review.render_pages()
        review.refresh_list("review page")
    except Exception as error:
        return 500, f"Board updated. Page regeneration failed. Retry Regenerate all pages. {error}"
    return 200, f"Updated the board and {count} pages."


class Actions(BaseHTTPRequestHandler):
    """Serialize writes and accept only scoped actions from the local review UI."""

    timeout = 5

    def do_POST(self):
        origin = self.headers.get("Origin")
        match = re.fullmatch(rf"/({TICKET})/(done|pages)", self.path)
        if (
            origin not in ORIGINS
            or self.headers.get("Host") != f"{HOST}:{PORT}"
            or not match
            or self.headers.get("Content-Length") != "64"
        ):
            return self.send_error(403)
        ticket, action = match.groups()
        if not secrets.compare_digest(self.rfile.read(64), token(ticket).encode()):
            return self.send_error(403)
        try:
            code, message = perform(ticket, action)
        except (OSError, subprocess.TimeoutExpired) as error:
            code, message = 500, str(error)
        self.send_response(code)
        self.send_header("Access-Control-Allow-Origin", origin)
        self.send_header("Content-Type", "text/plain; charset=utf-8")
        self.end_headers()
        self.wfile.write(message.encode())


def ensure_running():
    """Share one loopback listener across review tabs until logout."""
    try:
        with socket.create_connection((HOST, PORT), timeout=1):
            return
    except OSError:
        pass
    subprocess.Popen(
        [sys.executable, "-m", __name__],
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        start_new_session=True,
    )


if __name__ == "__main__":
    with HTTPServer((HOST, PORT), Actions) as server:
        server.serve_forever()
