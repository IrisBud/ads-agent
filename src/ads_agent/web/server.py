"""The web server behind the page. It answers this computer only.

Other programs and other websites must not be able to use it, so:

- it listens on 127.0.0.1, never on the network;
- every request for data needs the key of this start. The key is in the link's ``#`` part,
  which browsers never send to a server, and the page passes it on in a header;
- the ``Host`` header must be this address, so a foreign website can't pose as it;
- the page may load nothing from elsewhere (Content-Security-Policy), and it gets no secrets.
"""

from __future__ import annotations

import http.server
import json
import secrets
import sys
import threading
import traceback
import webbrowser
from collections.abc import Callable
from importlib import resources
from typing import Any
from urllib.parse import parse_qs, urlsplit

import httpx
from pydantic import ValidationError

from ads_agent.command import command
from ads_agent.connectors.http import NO_CONNECTION
from ads_agent.context import AppContext
from ads_agent.errors import AdsAgentError
from ads_agent.setup.google import SERVICES
from ads_agent.web.session import BROKEN, Session, ShopAnswers

ADDRESS = "127.0.0.1"
KEY_HEADER = "X-Ads-Agent-Key"
MAX_BODY = 100_000
FILES = {
    "/": ("index.html", "text/html; charset=utf-8"),
    "/app.css": ("app.css", "text/css; charset=utf-8"),
    "/app.js": ("app.js", "text/javascript; charset=utf-8"),
    "/icon.svg": ("icon.svg", "image/svg+xml"),
}
HEADERS = {
    "Content-Security-Policy": (
        "default-src 'none'; script-src 'self'; style-src 'self'; img-src 'self'; "
        "connect-src 'self'; base-uri 'none'; form-action 'none'; frame-ancestors 'none'"
    ),
    "X-Content-Type-Options": "nosniff",
    "Referrer-Policy": "no-referrer",
    "Cross-Origin-Opener-Policy": "same-origin",
    "Cross-Origin-Resource-Policy": "same-origin",
    "Cache-Control": "no-store",
}

Body = dict[str, Any]


class PageServer(http.server.ThreadingHTTPServer):
    daemon_threads = True

    def __init__(self, session: Session, port: int = 0) -> None:
        try:
            super().__init__((ADDRESS, port), Handler)
        except OSError as error:
            raise AdsAgentError(
                f"Port {port} is taken by another program. Leave --port out, or pick another."
            ) from error
        self.session = session
        self.key = secrets.token_urlsafe(24)
        self.port = int(self.server_address[1])
        self.url = f"http://{ADDRESS}:{self.port}/#key={self.key}"
        session.page_url = self.url

    def quit(self) -> None:
        threading.Thread(target=self.shutdown, daemon=True).start()  # not from its own thread

    def handle_error(self, request: Any, client_address: Any) -> None:
        """A tab closed in the middle of an answer is no news for the start window."""
        if not isinstance(sys.exc_info()[1], ConnectionError):
            super().handle_error(request, client_address)


class Handler(http.server.BaseHTTPRequestHandler):
    server: PageServer
    server_version, sys_version = "AdsAgent", ""

    def do_GET(self) -> None:
        path = urlsplit(self.path).path
        if path in FILES and self._is_our_host():
            name, kind = FILES[path]
            data = resources.files("ads_agent.web").joinpath("static", name).read_bytes()
            self._send(200, kind, data)
        else:
            self._answer(READS)

    def do_POST(self) -> None:
        self._answer(ACTIONS)

    # ------------------------------------------------------------- helpers

    def _is_our_host(self) -> bool:
        port = self.server.port
        return self.headers.get("Host") in (f"{ADDRESS}:{port}", f"localhost:{port}")

    def _is_our_page(self) -> bool:
        key = self.headers.get(KEY_HEADER, "")
        return self._is_our_host() and secrets.compare_digest(
            key.encode(), self.server.key.encode()
        )

    def _answer(self, routes: dict[str, Callable[[PageServer, Body], Any]]) -> None:
        parts = urlsplit(self.path)
        if not self._is_our_page():
            return self._json(403, {"error": "Open the link from the start window again."})
        action = routes.get(parts.path)
        if action is None:
            return self._json(404, {"error": "There is no such page."})
        try:
            body = self._body() if self.command == "POST" else _query(parts.query)
            return self._json(200, action(self.server, body) or {"ok": True})
        except ValidationError as error:
            first = error.errors()[0]
            why = first.get("ctx", {}).get("error") or "Please check this answer."
            return self._json(400, {"error": str(why), "field": str(first["loc"][0])})
        except (AdsAgentError, ValueError) as error:
            return self._json(400, {"error": str(error)})
        except httpx.TransportError:
            return self._json(502, {"error": NO_CONNECTION})
        except Exception:
            traceback.print_exc()
            return self._json(500, {"error": BROKEN})

    def _body(self) -> Body:
        try:
            size = int(self.headers.get("Content-Length") or 0)
        except ValueError:
            size = -1
        if not 0 <= size <= MAX_BODY:
            self.close_connection = True
            raise AdsAgentError("That file is too big to be the key file from Google.")
        try:
            data = json.loads(self.rfile.read(size) or b"{}")
        except ValueError as error:
            raise AdsAgentError("The page sent something unreadable. Reload it.") from error
        return data if isinstance(data, dict) else {}

    def _json(self, status: int, data: Any) -> None:
        self._send(status, "application/json; charset=utf-8", json.dumps(data).encode())

    def _send(self, status: int, kind: str, data: bytes) -> None:
        self.send_response(status)
        self.send_header("Content-Type", kind)
        self.send_header("Content-Length", str(len(data)))
        for name, value in HEADERS.items():
            self.send_header(name, value)
        self.end_headers()
        self.wfile.write(data)

    def log_message(self, format: str, *args: Any) -> None:  # keep the window quiet
        pass


# ------------------------------------------------------------------ routes


def _query(text: str) -> Body:
    return {name: values[0] for name, values in parse_qs(text).items()}


def _service(body: Body) -> Any:
    if body.get("service") not in SERVICES:
        raise AdsAgentError("Unknown connection.")
    return body["service"]


def _sign_in(server: PageServer, body: Body) -> Body:
    services = [_service(body)] if body.get("service") else None
    return {"url": server.session.sign_in(services)}


def _report(server: PageServer, body: Body) -> Body:
    report: Body = server.session.report(str(body.get("id") or "latest")).model_dump(mode="json")
    return report


READS: dict[str, Callable[[PageServer, Body], Any]] = {
    "/api/state": lambda server, body: server.session.state(),
    "/api/report": _report,
}
ACTIONS: dict[str, Callable[[PageServer, Body], Any]] = {
    "/api/key": lambda server, body: server.session.save_key(str(body.get("text", ""))),
    "/api/sign-in": _sign_in,
    "/api/check": lambda server, body: server.session.check(),
    "/api/choose": lambda server, body: server.session.choose(
        _service(body), str(body.get("id", ""))
    ),
    "/api/shop": lambda server, body: server.session.save_shop(ShopAnswers.model_validate(body)),
    "/api/report": lambda server, body: server.session.make_report(),
    "/api/suggest": lambda server, body: server.session.suggest(),
    "/api/quit": lambda server, body: server.quit(),
}


def serve(
    app: AppContext, *, port: int, open_browser: bool, say: Callable[[str], None] = print
) -> None:
    """Run the page until Ctrl+C or its Quit button."""
    server = PageServer(Session(app), port)
    say(f"Ads Agent is running. If no page opened in your browser, open this link:\n{server.url}\n")
    say("Keep this window open while you use it. To stop: Quit on the page, or Ctrl+C here.")
    if open_browser:
        webbrowser.open(server.url)
    try:
        server.serve_forever(poll_interval=0.2)
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
    say(f"Stopped. Nothing keeps running. To start again: {command('start')}")
