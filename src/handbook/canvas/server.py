"""``CanvasServer``: the thinnest possible HTTP front door onto
``CanvasRenderer`` and ``CanvasLayoutStore``.

Where this sits
----------------
This is the last piece of the Canvas MVP sequence: it's what actually
makes "drag a node, reload the page, it's still there" true end to
end, by wiring three already-existing, independently-reviewed pieces
together over HTTP:

::

    GET  /        -> load_current_graph()  -> CanvasRenderer.render()  -> serve html
    POST /layout  -> parse {node_id, x, y} -> CanvasLayoutStore.set()  -> 204

This module is deliberately stupid on purpose, per explicit review
feedback: it does not know, and must never come to know:

- **KnowledgeGraph internals** -- it calls
  :func:`~handbook.sync.pipeline.load_current_graph` and hands the
  result straight to ``CanvasRenderer``; it never calls
  ``graph.nodes()``/``.edges()`` or inspects a ``Node``/``Edge`` itself.
- **Rendering logic** -- it calls ``CanvasRenderer().render(...)`` and
  serves whatever ``.html`` comes back; it has no idea what's inside
  that string.
- **Cytoscape** -- not imported, not referenced, not mentioned. That
  knowledge lives entirely in ``handbook.renderers.canvas_renderer``.
- **The layout store's storage format** -- it calls
  ``CanvasLayoutStore.all()`` and ``.set(node_id, x, y)``; it never
  touches ``layout.json``, never sees a ``version`` field, and would
  work identically if that store were swapped for SQLite tomorrow.

The one piece of "format" this module *does* touch is its own HTTP
API's request/response bodies (parsing ``{"node_id": ..., "x": ...,
"y": ...}`` out of a POST body) -- that's this module's own wire
contract, not the layout store's on-disk one, and there's no way for
an HTTP server to avoid parsing its own requests. Everything past that
parse is handed off immediately as plain values.

Built on ``http.server`` (stdlib, no new dependency), matching the
"keep the embedded server as small as possible" guidance -- this is a
development/runtime utility, not a production web server: single-
threaded-per-request via ``ThreadingHTTPServer`` only so one slow
request (e.g. a large graph rebuild) can't block a concurrent one,
nothing more elaborate than that.
"""

from __future__ import annotations

import json
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from handbook.canvas.layout_store import CanvasLayoutStore
from handbook.renderers.canvas_renderer import CanvasRenderer
from handbook.sync.pipeline import load_current_graph

_LAYOUT_PATH = "/layout"


def _make_handler(vault_root: Path) -> type[BaseHTTPRequestHandler]:
    """Build a request handler closed over ``vault_root``.

    A closure rather than passing ``vault_root`` through
    ``ThreadingHTTPServer``'s constructor, since ``BaseHTTPRequestHandler``
    subclasses are instantiated per-request by the server internals,
    not by our code -- this is the standard ``http.server`` pattern for
    handing a handler class any state it needs.
    """

    class CanvasRequestHandler(BaseHTTPRequestHandler):
        def log_message(self, format: str, *args: object) -> None:  # noqa: A002
            pass  # `run_server` prints its own start/stop messages; a
            # request-per-line access log adds noise without value for
            # a single-user local dev utility.

        def do_GET(self) -> None:  # noqa: N802 - stdlib-mandated name
            if self.path not in ("/", ""):
                self.send_error(404)
                return

            graph = load_current_graph(vault_root)
            positions = {
                node_id: (position.x, position.y)
                for node_id, position in CanvasLayoutStore(vault_root).all().items()
            }
            html = CanvasRenderer().render(
                graph, positions=positions, persist_url=_LAYOUT_PATH
            ).html
            self._respond(200, html.encode("utf-8"), "text/html; charset=utf-8")

        def do_POST(self) -> None:  # noqa: N802 - stdlib-mandated name
            if self.path != _LAYOUT_PATH:
                self.send_error(404)
                return

            node_id, x, y = self._read_layout_request()
            if node_id is None:
                return  # _read_layout_request() already sent the error

            CanvasLayoutStore(vault_root).set(node_id, x, y)
            self._respond(200, b'{"ok": true}', "application/json")

        def _read_layout_request(
            self,
        ) -> tuple[str, float, float] | tuple[None, None, None]:
            """Parse this handler's own ``{node_id, x, y}`` wire
            contract out of the request body. On failure, sends a 400
            itself and returns ``(None, None, None)`` as a sentinel for
            the caller to bail out on -- keeps the parsing/erroring
            together in one place rather than raising an exception type
            ``do_POST`` would need to know about.
            """
            try:
                length = int(self.headers.get("Content-Length", 0))
                payload = json.loads(self.rfile.read(length))
                return str(payload["node_id"]), float(payload["x"]), float(payload["y"])
            except (json.JSONDecodeError, KeyError, TypeError, ValueError):
                self.send_error(
                    400, 'expected {"node_id": str, "x": number, "y": number}'
                )
                return None, None, None

        def _respond(self, status: int, body: bytes, content_type: str) -> None:
            self.send_response(status)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

    return CanvasRequestHandler


def make_server(
    vault_root: Path, *, host: str = "127.0.0.1", port: int = 8765
) -> ThreadingHTTPServer:
    """Construct (but do not run) the server for ``vault_root``.

    Split out from :func:`run_server` so tests can start it on an
    OS-assigned port (``port=0``), issue a few requests, and shut it
    down cleanly -- ``run_server`` itself blocks forever by design and
    isn't something a test should call directly.
    """
    return ThreadingHTTPServer((host, port), _make_handler(vault_root))


def run_server(vault_root: Path, *, host: str = "127.0.0.1", port: int = 8765) -> None:
    """Serve the canvas for ``vault_root`` until interrupted (Ctrl+C).

    Blocking, by design -- this is a foreground dev utility, the same
    way ``python -m http.server`` is; it isn't meant to be run as a
    background daemon or imported into a long-lived process.
    """
    server = make_server(vault_root, host=host, port=port)
    try:
        server.serve_forever()
    finally:
        server.server_close()
