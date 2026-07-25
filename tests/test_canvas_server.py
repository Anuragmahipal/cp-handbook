"""Tests for the embedded canvas HTTP server.

Starts the real server (via ``make_server``, not ``run_server`` --
see that function's docstring) on an OS-assigned port in a background
thread, talks to it with stdlib ``urllib`` (no new HTTP-client
dependency), and shuts it down after each test.
"""

from __future__ import annotations

import json
import threading
import urllib.error
import urllib.request
from contextlib import contextmanager
from pathlib import Path

from handbook.canvas import CanvasLayoutStore, make_server
from handbook.sync.codeforces import CodeforcesClient
from handbook.sync.pipeline import run_sync


def _client(payloads: list[dict]) -> CodeforcesClient:
    response = json.dumps({"status": "OK", "result": payloads}).encode()
    return CodeforcesClient(transport=lambda url: response)


@contextmanager
def _running_server(vault_root: Path):
    server = make_server(vault_root, port=0)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        host, port = server.server_address[:2]
        yield f"http://{host}:{port}"
    finally:
        server.shutdown()
        thread.join(timeout=5)
        server.server_close()


def _get(base_url: str, path: str = "/") -> tuple[int, bytes, str]:
    try:
        with urllib.request.urlopen(base_url + path) as response:
            return response.status, response.read(), response.headers.get(
                "Content-Type", ""
            )
    except urllib.error.HTTPError as error:
        return error.code, error.read(), ""


def _post(base_url: str, path: str, payload: object) -> tuple[int, bytes]:
    body = payload if isinstance(payload, bytes) else json.dumps(payload).encode()
    request = urllib.request.Request(
        base_url + path,
        data=body,
        method="POST",
        headers={"Content-Type": "application/json"},
    )
    try:
        with urllib.request.urlopen(request) as response:
            return response.status, response.read()
    except urllib.error.HTTPError as error:
        return error.code, error.read()


def _seed_vault(vault_root: Path, cf_submission_payload) -> str:
    """Sync one problem tagged "dp" and return the materialized
    Algorithm node's id, for tests that need a real node to move."""
    client = _client([cf_submission_payload(id=1, tags=("dp",))])
    run_sync("someone", vault_root=vault_root, client=client)
    return "Dynamic Programming"


# -- GET / --------------------------------------------------------------


def test_get_serves_rendered_canvas_html(vault_root: Path, cf_submission_payload):
    _seed_vault(vault_root, cf_submission_payload)

    with _running_server(vault_root) as base_url:
        status, body, content_type = _get(base_url, "/")

    assert status == 200
    assert "text/html" in content_type
    html = body.decode("utf-8")
    assert html.startswith("<!doctype html>")
    assert "cytoscape" in html
    assert "Sample Problem" in html


def test_get_on_a_never_synced_vault_still_serves_a_valid_canvas(vault_root: Path):
    with _running_server(vault_root) as base_url:
        status, body, _ = _get(base_url, "/")

    assert status == 200
    assert body.decode("utf-8").startswith("<!doctype html>")


def test_get_unknown_path_is_404(vault_root: Path):
    with _running_server(vault_root) as base_url:
        status, _, _ = _get(base_url, "/nonsense")

    assert status == 404


# -- POST /layout ---------------------------------------------------------


def test_post_layout_persists_a_position(vault_root: Path, cf_submission_payload):
    node_id = _seed_vault(vault_root, cf_submission_payload)

    with _running_server(vault_root) as base_url:
        status, body = _post(
            base_url, "/layout", {"node_id": node_id, "x": 12.5, "y": -3.0}
        )

    assert status == 200
    assert json.loads(body) == {"ok": True}
    saved = CanvasLayoutStore(vault_root).get(node_id)
    assert saved is not None
    assert (saved.x, saved.y) == (12.5, -3.0)


def test_get_after_post_embeds_the_saved_position(
    vault_root: Path, cf_submission_payload
):
    node_id = _seed_vault(vault_root, cf_submission_payload)

    with _running_server(vault_root) as base_url:
        _post(base_url, "/layout", {"node_id": node_id, "x": 42.0, "y": 7.0})
        _, body, _ = _get(base_url, "/")

    html = body.decode("utf-8")
    assert '"x": 42.0' in html or '"x":42.0' in html


def test_post_layout_with_malformed_json_is_400(vault_root: Path):
    with _running_server(vault_root) as base_url:
        status, _ = _post(base_url, "/layout", b"not json")

    assert status == 400


def test_post_layout_missing_a_field_is_400(vault_root: Path):
    with _running_server(vault_root) as base_url:
        status, _ = _post(base_url, "/layout", {"node_id": "x", "x": 1.0})

    assert status == 400


def test_post_unknown_path_is_404(vault_root: Path):
    with _running_server(vault_root) as base_url:
        status, _ = _post(base_url, "/nonsense", {})

    assert status == 404


# -- keeping the server dumb, on purpose -------------------------------


def test_server_module_never_references_graph_internals_or_cytoscape():
    """Locks in the explicit review requirement: this module must never
    import KnowledgeGraph/Node/Edge, never mention Cytoscape, and never
    touch the layout store's on-disk format -- it only calls the three
    existing, already-reviewed public APIs (``load_current_graph``,
    ``CanvasRenderer``, ``CanvasLayoutStore``) and passes their return
    values straight through.

    Checked against the module's actual code, not its own docstring --
    the docstring *names* these concepts to explain why they're absent,
    which would otherwise make this check trip on its own explanation.
    """
    source = (
        Path(__file__).parent.parent / "src" / "handbook" / "canvas" / "server.py"
    ).read_text(encoding="utf-8")
    # Strip the module's leading triple-quoted docstring: everything
    # after its closing `"""` is the real, executable module.
    _, _, code = source.partition('"""')
    _, _, code = code.partition('"""')

    assert "handbook.graph" not in code
    assert "cytoscape" not in code.lower()
    assert "layout.json" not in code
    assert "sort_keys" not in code
    assert "import json" in code  # only for this module's own wire format
