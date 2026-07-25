"""Tests for CanvasRenderer: KnowledgeGraph -> self-contained HTML canvas.

Mirrors the style of ``test_graph_export.py`` (small in-memory graphs,
no filesystem) and ``test_renderer.py`` (asserting on renderer output
shape) -- this renderer sits between the two: it consumes a
``KnowledgeGraph`` like the exporter, and returns a ``RenderResult``
like ``NotebookRenderer``.
"""

from __future__ import annotations

import json
import re

from handbook.graph import GraphBuilder
from handbook.models import Algorithm, Problem
from handbook.renderers.canvas_renderer import CanvasRenderer
from handbook.renderers.result import RenderResult

_ELEMENTS_SCRIPT_RE = re.compile(
    r'<script type="application/json" id="cy-elements">(.*?)</script>', re.DOTALL
)


def _embedded_json(html: str, element_id: str):
    pattern = re.compile(
        rf'<script type="application/json" id="{element_id}">(.*?)</script>',
        re.DOTALL,
    )
    match = pattern.search(html)
    assert match is not None, f"expected an embedded #{element_id} JSON script tag"
    return json.loads(match.group(1))


def _small_graph():
    algo = Algorithm(title="Binary Lifting")
    problem = Problem(
        title="LCA Queries",
        platform="Codeforces",
        contest="R1",
        index="A",
        algorithms=["Binary Lifting"],
    )
    return GraphBuilder([algo, problem]).build(), algo, problem


def _embedded_elements(html: str) -> list[dict]:
    match = _ELEMENTS_SCRIPT_RE.search(html)
    assert match is not None, "expected an embedded cy-elements JSON script tag"
    return json.loads(match.group(1))


def test_render_returns_a_render_result():
    graph, _, _ = _small_graph()

    result = CanvasRenderer().render(graph)

    assert isinstance(result, RenderResult)
    assert result.title  # non-empty default title
    assert result.html.startswith("<!doctype html>")


def test_custom_title_is_used():
    graph, _, _ = _small_graph()

    result = CanvasRenderer().render(graph, title="My Vault Canvas")

    assert result.title == "My Vault Canvas"
    assert "My Vault Canvas" in result.html


def test_html_is_self_contained_and_loads_cytoscape_from_cdn():
    graph, _, _ = _small_graph()

    html = CanvasRenderer().render(graph).html

    assert "cytoscape" in html
    assert "<script src=" in html
    assert html.rstrip().endswith("</html>")


def test_every_node_and_edge_is_present_as_a_cytoscape_element():
    graph, algo, problem = _small_graph()

    html = CanvasRenderer().render(graph).html
    elements = _embedded_elements(html)

    node_ids = {el["data"]["id"] for el in elements if "source" not in el["data"]}
    edge_els = [el for el in elements if "source" in el["data"]]

    assert node_ids == {algo.id, problem.id}
    assert len(edge_els) == 1
    assert edge_els[0]["data"]["source"] == problem.id
    assert edge_els[0]["data"]["target"] == algo.id
    assert edge_els[0]["data"]["type"] == "uses"


def test_node_element_carries_kind_and_label():
    graph, algo, _ = _small_graph()

    elements = _embedded_elements(CanvasRenderer().render(graph).html)
    algo_el = next(el for el in elements if el["data"].get("id") == algo.id)

    assert algo_el["data"]["label"] == "Binary Lifting"
    assert algo_el["data"]["kind"] == "algorithm"
    assert algo_el["data"]["is_shadow"] is False


def test_shadow_nodes_are_flagged():
    referencer = Algorithm(title="Ref", related_items=["Ghost"])
    graph = GraphBuilder([referencer]).build()

    elements = _embedded_elements(CanvasRenderer().render(graph).html)
    shadow_els = [el for el in elements if el["data"].get("is_shadow") is True]

    assert len(shadow_els) == 1
    assert shadow_els[0]["data"]["kind"] == "unknown"


def test_parallel_edges_get_distinct_element_ids():
    a = Algorithm(title="A", related_items=["B", "B"])
    b = Algorithm(title="B")
    graph = GraphBuilder([a, b]).build()

    elements = _embedded_elements(CanvasRenderer().render(graph).html)
    edge_els = [el for el in elements if "source" in el["data"]]

    assert len(edge_els) == 2
    assert edge_els[0]["data"]["id"] != edge_els[1]["data"]["id"]


def test_render_is_deterministic_across_calls():
    graph, _, _ = _small_graph()
    renderer = CanvasRenderer()

    first = renderer.render(graph).html
    second = renderer.render(graph).html

    assert first == second


def test_render_never_touches_the_filesystem(tmp_path, monkeypatch):
    """CanvasRenderer.render() takes an in-memory KnowledgeGraph and
    returns a RenderResult -- no vault path, no graph.json, no I/O.
    Writing the result out (if a caller wants that) is RenderResult.
    write()'s job, exercised separately below."""
    graph, _, _ = _small_graph()
    monkeypatch.chdir(tmp_path)

    CanvasRenderer().render(graph)

    assert list(tmp_path.iterdir()) == []


def test_render_result_write_produces_an_openable_file(tmp_path):
    graph, _, _ = _small_graph()

    result = CanvasRenderer().render(graph)
    path = result.write(tmp_path, filename="canvas.html")

    assert path == tmp_path / "canvas.html"
    assert path.read_text(encoding="utf-8") == result.html


# -- PR 4: position overlay + persist_url -----------------------------------


def test_default_render_has_no_saved_positions_and_no_persist_url():
    """The static/CLI render path (no server involved) must keep
    behaving exactly as it did before this PR: an empty overlay, and
    no persist URL for the client-side script to POST to."""
    graph, _, _ = _small_graph()

    html = CanvasRenderer().render(graph).html

    assert _embedded_json(html, "cy-positions") == {}
    assert _embedded_json(html, "cy-persist-url") is None
    assert "fetch(" in html  # the drag-persist code is always present...
    # ...but persistUrl is null, so the listener that calls it is never
    # registered -- covered by not asserting anything more here; the
    # actual gating is JS runtime behavior, not something a Python test
    # can observe without a browser. What Python *can* verify is the
    # contract this module promises callers: no positions, no URL.


def test_positions_overlay_is_embedded_for_known_nodes_only():
    graph, algo, problem = _small_graph()

    html = CanvasRenderer().render(
        graph, positions={algo.id: (12.5, -4.0)}
    ).html

    embedded = _embedded_json(html, "cy-positions")
    assert embedded == {algo.id: {"x": 12.5, "y": -4.0}}
    assert problem.id not in embedded


def test_persist_url_is_embedded_when_given():
    graph, _, _ = _small_graph()

    html = CanvasRenderer().render(graph, persist_url="/layout").html

    assert _embedded_json(html, "cy-persist-url") == "/layout"


def test_positions_and_persist_url_do_not_affect_element_data():
    """The overlay changes where a node starts out, not what it *is* --
    node/edge element data must be identical with or without it."""
    graph, _, _ = _small_graph()

    plain_elements = _embedded_elements(CanvasRenderer().render(graph).html)
    overlaid_elements = _embedded_elements(
        CanvasRenderer()
        .render(graph, positions={graph.nodes()[0].id: (1.0, 2.0)})
        .html
    )

    assert plain_elements == overlaid_elements


def test_render_with_positions_is_still_deterministic():
    graph, algo, _ = _small_graph()
    renderer = CanvasRenderer()
    positions = {algo.id: (5.0, 6.0)}

    first = renderer.render(graph, positions=positions, persist_url="/layout").html
    second = renderer.render(graph, positions=positions, persist_url="/layout").html

    assert first == second


def test_render_does_not_mutate_the_positions_argument():
    """A caller (the embedded server) may reuse its own positions dict
    across requests -- render() must treat it as read-only."""
    graph, algo, _ = _small_graph()
    positions = {algo.id: (5.0, 6.0)}
    original = dict(positions)

    CanvasRenderer().render(graph, positions=positions)

    assert positions == original
