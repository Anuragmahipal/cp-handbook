"""``CanvasRenderer``: turns a ``KnowledgeGraph`` into a self-contained,
interactive HTML canvas.

::

    from handbook.graph import GraphBuilder
    from handbook.renderers.canvas_renderer import CanvasRenderer

    graph = GraphBuilder(items).build()
    result = CanvasRenderer().render(graph)
    result.write(Path("./out"), filename="canvas.html")  # open in a browser

Where this sits
----------------
The canvas is a second *Renderer* of the same knowledge everything else
already reads -- a sibling of ``MarkdownRenderer`` and
``NotebookRenderer``, not a new pipeline stage and not a new copy of
the knowledge. Per ``docs/ARCHITECTURE.md``, "the graph is the source
of truth" and "renderers are disposable" -- this module takes that
literally: it accepts an in-memory :class:`~handbook.graph.graph.
KnowledgeGraph` (never a path, never ``graph.json``) and produces
output; it never reads or writes the vault, and discarding its output
loses nothing that ``KnowledgeGraph`` didn't already know. Reading
``graph.json`` off disk and building a ``KnowledgeGraph`` from it (or
from a freshly-built vault) is a caller's job -- see the ``canvas`` CLI
command, added in a follow-up PR -- not this module's.

Deliberately not a subclass of ``handbook.core.renderer.Renderer``, for
the same reason ``NotebookRenderer`` isn't (see that module's
docstring): that interface is ``render(item: KnowledgeItem) -> str``,
built for one domain-model type producing one string. This renderer
takes a whole graph and returns a :class:`~handbook.renderers.result.
RenderResult`, the same output shape ``NotebookRenderer`` already
returns.

Cytoscape is an implementation detail of this module only
------------------------------------------------------------
Node/edge data is converted into `Cytoscape.js <https://js.cytoscape.
org/>`_'s ``{"data": {...}}`` element shape *inside* ``_elements()``
below, and that JSON is embedded directly into the returned HTML
document. Nothing outside this module ever constructs, receives, or
depends on a Cytoscape-shaped object -- swapping the underlying
visualization library later means rewriting this one module's HTML/JS
template, not anything that calls ``CanvasRenderer``.

What this PR does *not* do
----------------------------
This is the smallest slice that proves "the canvas is a read-only
projection of the graph" end to end: it lays out the graph fresh every
time and embeds the result in a static page, exactly like
``NotebookRenderer``'s "no server, no build step" HTML. It does
**not** persist node positions, does not serve anything over HTTP, and
is not wired into the CLI yet -- those are separate, independently
reviewable PRs (a JSON layout-overlay store, an embedded dev server,
and a ``cp-handbook canvas`` command) precisely so this module's
contract stays provable in isolation before anything else builds on
it.

Position overlay and ``persist_url`` (added for the embedded server)
----------------------------------------------------------------------
``render()`` optionally accepts ``positions`` (a plain ``{node_id:
(x, y)}`` mapping) and ``persist_url``. Both are deliberately plain
data -- ``positions`` is *not* a ``CanvasLayoutStore``, and this module
has no import of, or dependency on, ``handbook.canvas`` at all. Only
the caller (the embedded server) knows a layout store exists; this
renderer just knows "some nodes may already have a position, and if a
URL is given, dragging one should try to POST to it." What "applying a
position overlay" or "POSTing on drag" *means* in Cytoscape terms is
still entirely this module's business -- see ``_CANVAS_SCRIPT`` --
same as everything else Cytoscape-shaped.
"""

from __future__ import annotations

import json
from html import escape

from handbook.graph.edge import Edge
from handbook.graph.graph import KnowledgeGraph
from handbook.graph.node import Node
from handbook.renderers.result import RenderResult

_CYTOSCAPE_CDN_URL = "https://cdn.jsdelivr.net/npm/cytoscape@3.30.2/dist/cytoscape.min.js"

_DEFAULT_TITLE = "CP Handbook — Canvas"

# One color per KnowledgeItem.KIND (plus "unknown" for shadow nodes),
# so every node type is visually distinct without inspecting the
# specific graph's contents first -- an unmatched selector is simply
# never applied, so this stays correct for any vault.
_KIND_COLORS = {
    "algorithm": "#4C6EF5",
    "problem": "#12B886",
    "pattern": "#F59F00",
    "mistake": "#E03131",
    "contest": "#7048E8",
    "topic": "#1098AD",
    "knowledge_item": "#868E96",
    "unknown": "#ADB5BD",  # shadow nodes
}

# One color per RelationType value the graph currently emits (see
# handbook.models.enums.RelationType). Kept as plain strings, not the
# enum itself, since this is purely a display concern.
_EDGE_COLORS = {
    "prerequisite": "#E03131",
    "uses": "#4C6EF5",
    "used_in": "#4C6EF5",
    "appears_in": "#12B886",
    "contains": "#495057",
    "part_of": "#495057",
    "generalizes": "#7048E8",
    "specializes": "#7048E8",
    "variant_of": "#F59F00",
    "similar_to": "#1098AD",
    "contrasts_with": "#E8590C",
    "related": "#868E96",
}

_DEFAULT_NODE_COLOR = "#868E96"
_DEFAULT_EDGE_COLOR = "#868E96"


class CanvasRenderer:
    """Renders a ``KnowledgeGraph`` as a static, self-contained,
    interactive HTML canvas."""

    def render(
        self,
        graph: KnowledgeGraph,
        *,
        title: str = _DEFAULT_TITLE,
        positions: dict[str, tuple[float, float]] | None = None,
        persist_url: str | None = None,
    ) -> RenderResult:
        """Render one ``KnowledgeGraph``.

        Layout is computed fresh on every render (Cytoscape's built-in
        ``breadthfirst`` layout, chosen because prerequisite-style
        chains -- the highest-value relationship in this domain -- read
        naturally top-to-bottom, without pulling in an extra layout
        plugin). ``positions``, if given, is applied as an *overlay* on
        top of that computed layout -- only the nodes present in it are
        moved; everything else stays exactly where ``breadthfirst`` put
        it. That mirrors the architecture spec's own framing (a saved
        arrangement is a delta over the computed default, not a
        replacement for it) and sidesteps the harder "reconcile a full
        saved layout against a changed graph" problem entirely, which
        is deliberately out of scope for this PR.

        ``persist_url``, if given, makes each node also POST its new
        ``{node_id, x, y}`` there after being dragged (best-effort;
        failures are swallowed client-side). Leave it unset for a fully
        static render -- e.g. the ``cp-handbook canvas`` CLI command's
        default, file-based output, where there's nothing listening on
        the other end.
        """
        elements = self._elements(graph)
        css = _build_css()
        html = self._wrap_document(
            title, elements, css, positions=positions or {}, persist_url=persist_url
        )
        return RenderResult(title=title, html=html, css=css)

    # -- graph -> Cytoscape elements (implementation detail) --------------

    def _elements(self, graph: KnowledgeGraph) -> list[dict]:
        """Nodes first, then edges -- both sorted by id so the same
        graph always serializes to the same JSON, which keeps this
        renderer's output byte-for-byte reproducible and its tests
        order-independent of ``KnowledgeGraph``'s internal storage."""
        nodes = sorted(graph.nodes(), key=lambda n: n.id)
        edges = sorted(graph.edges(), key=lambda e: (e.source, e.target, e.type.value))

        elements = [self._node_element(node) for node in nodes]
        elements += [
            self._edge_element(edge, index) for index, edge in enumerate(edges)
        ]
        return elements

    @staticmethod
    def _node_element(node: Node) -> dict:
        return {
            "data": {
                "id": node.id,
                "label": node.title,
                "kind": node.kind,
                "is_shadow": node.is_shadow,
            }
        }

    @staticmethod
    def _edge_element(edge: Edge, index: int) -> dict:
        # Edge has no id of its own (KnowledgeGraph supports parallel
        # edges between the same pair -- see handbook.graph.edge), so a
        # positional suffix keeps every element id unique for Cytoscape
        # without inventing meaning the graph layer doesn't assert.
        edge_id = f"{edge.source}->{edge.target}:{edge.type.value}:{index}"
        return {
            "data": {
                "id": edge_id,
                "source": edge.source,
                "target": edge.target,
                "type": edge.type.value,
            }
        }

    # -- HTML shell ---------------------------------------------------------

    def _wrap_document(
        self,
        title: str,
        elements: list[dict],
        css: str,
        *,
        positions: dict[str, tuple[float, float]],
        persist_url: str | None,
    ) -> str:
        elements_json = json.dumps(elements, ensure_ascii=False)
        positions_json = json.dumps(
            {node_id: {"x": x, "y": y} for node_id, (x, y) in positions.items()},
            ensure_ascii=False,
        )
        persist_url_json = json.dumps(persist_url)
        return (
            "<!doctype html>\n"
            '<html lang="en">\n'
            "<head>\n"
            '<meta charset="utf-8">\n'
            '<meta name="viewport" content="width=device-width, initial-scale=1">\n'
            f"<title>{escape(title)}</title>\n"
            f"<style>{css}</style>\n"
            f'<script src="{_CYTOSCAPE_CDN_URL}"></script>\n'
            "</head>\n"
            '<body class="canvas-page">\n'
            f'<h1 class="canvas-title">{escape(title)}</h1>\n'
            '<div id="cy"></div>\n'
            '<script type="application/json" id="cy-elements">'
            f"{elements_json}</script>\n"
            '<script type="application/json" id="cy-positions">'
            f"{positions_json}</script>\n"
            '<script type="application/json" id="cy-persist-url">'
            f"{persist_url_json}</script>\n"
            f"<script>{_CANVAS_SCRIPT}</script>\n"
            "</body>\n"
            "</html>"
        )


def _build_css() -> str:
    return (
        "html, body { margin: 0; padding: 0; }\n"
        "body.canvas-page {\n"
        "  font-family: -apple-system, BlinkMacSystemFont, 'Segoe UI', sans-serif;\n"
        "}\n"
        ".canvas-title {\n"
        "  margin: 0; padding: 12px 16px; font-size: 16px;\n"
        "  border-bottom: 1px solid #DEE2E6;\n"
        "}\n"
        "#cy {\n"
        "  width: 100%; height: calc(100vh - 49px); display: block;\n"
        "}\n"
    )


_CANVAS_SCRIPT = f"""
(function () {{
  var elements = JSON.parse(document.getElementById('cy-elements').textContent);
  var savedPositions = JSON.parse(document.getElementById('cy-positions').textContent);
  var persistUrl = JSON.parse(document.getElementById('cy-persist-url').textContent);
  var kindColors = {json.dumps(_KIND_COLORS)};
  var edgeColors = {json.dumps(_EDGE_COLORS)};
  var defaultNodeColor = {json.dumps(_DEFAULT_NODE_COLOR)};
  var defaultEdgeColor = {json.dumps(_DEFAULT_EDGE_COLOR)};

  var style = [
    {{
      selector: 'node',
      style: {{
        'label': 'data(label)',
        'background-color': function (el) {{
          return kindColors[el.data('kind')] || defaultNodeColor;
        }},
        'border-width': function (el) {{ return el.data('is_shadow') ? 2 : 0; }},
        'border-style': 'dashed',
        'border-color': '#495057',
        'color': '#212529',
        'font-size': 10,
        'text-valign': 'bottom',
        'text-margin-y': 4,
        'width': 24,
        'height': 24,
      }},
    }},
    {{
      selector: 'edge',
      style: {{
        'width': 1.5,
        'line-color': function (el) {{
          return edgeColors[el.data('type')] || defaultEdgeColor;
        }},
        'target-arrow-color': function (el) {{
          return edgeColors[el.data('type')] || defaultEdgeColor;
        }},
        'target-arrow-shape': 'triangle',
        'curve-style': 'bezier',
        'opacity': 0.85,
      }},
    }},
    {{ selector: '.canvas-faded', style: {{ 'opacity': 0.15 }} }},
  ];

  var cy = cytoscape({{
    container: document.getElementById('cy'),
    elements: elements,
    style: style,
    layout: {{ name: 'breadthfirst', directed: true, spacingFactor: 1.2 }},
  }});

  // A saved position is an *overlay* on top of the computed layout --
  // only nodes present in savedPositions move; every other node stays
  // exactly where breadthfirst put it. Applied after layout runs
  // (breadthfirst is synchronous), so this always has the last word.
  Object.keys(savedPositions).forEach(function (nodeId) {{
    var node = cy.getElementById(nodeId);
    if (node.nonempty()) {{
      node.position(savedPositions[nodeId]);
    }}
  }});

  // Selecting a node highlights just its ego network (itself, its
  // edges, and its direct neighbors) by fading everything else --
  // the one interaction this PR ships beyond pan/zoom, since it needs
  // no state beyond what's already on screen.
  cy.on('tap', 'node', function (evt) {{
    var node = evt.target;
    var ego = node.closedNeighborhood();
    cy.elements().difference(ego).addClass('canvas-faded');
    ego.removeClass('canvas-faded');
  }});

  cy.on('tap', function (evt) {{
    if (evt.target === cy) {{
      cy.elements().removeClass('canvas-faded');
    }}
  }});

  // Only registered when a server is actually listening on the other
  // end (persistUrl is null for the static, file-based render) --
  // dragging a node in a plain file:// canvas should not attempt a
  // network call at all.
  if (persistUrl) {{
    cy.on('dragfree', 'node', function (evt) {{
      var node = evt.target;
      var pos = node.position();
      fetch(persistUrl, {{
        method: 'POST',
        headers: {{ 'Content-Type': 'application/json' }},
        body: JSON.stringify({{ node_id: node.id(), x: pos.x, y: pos.y }}),
      }}).catch(function () {{ /* best-effort; a lost save just means
        the next reload falls back to the computed layout for this
        node, which is never wrong, only less convenient */ }});
    }});
  }}
}})();
"""
