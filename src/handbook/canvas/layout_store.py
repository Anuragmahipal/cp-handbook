"""``CanvasLayoutStore``: a persisted node-position overlay for one
vault's canvas.

Where this sits
----------------
This is view-state, not knowledge -- see ``docs/ARCHITECTURE_NOTES_
CANVAS.md``. It stores nothing but *where a node sits on the canvas*,
keyed by the same node id :class:`~handbook.graph.node.Node` already
uses. It knows nothing about ``KnowledgeGraph``, ``CanvasRenderer``, or
any node's content -- deleting this file entirely (or calling
:meth:`reset`) never loses knowledge; the next render simply falls
back to the renderer's computed layout for every node. That's the
regenerability contract this whole architecture is built around,
demonstrated here as an actual file a person could delete by hand and
have nothing break.

Persisted as plain JSON at ``<vault_root>/.handbook/canvas/
layout.json``, following the exact pattern
:class:`~handbook.core.index.StorageIndex` already uses one directory
up: atomic writes, a ``version`` field, deterministic serialization
(keys sorted, so the file doesn't churn in a diff for reasons
unrelated to what actually moved).

Deliberately narrow for this PR: a node id maps to an ``(x, y)`` pair,
nothing else. No camera position, no groups, no annotations -- those
are later, separately-scoped pieces of the full View described in the
architecture spec, not this store's job yet. Wiring this into
``CanvasRenderer`` or a server is a separate PR too; this module by
itself has no way to be reached from the CLI, and doesn't need one to
be tested and reviewed on its own.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path

from handbook.utils.filesystem import atomic_write

_LAYOUT_DIR = Path(".handbook") / "canvas"
_LAYOUT_FILENAME = "layout.json"


@dataclass(frozen=True, slots=True)
class NodePosition:
    """Where one node currently sits on the canvas."""

    x: float
    y: float


class CanvasLayoutStore:
    """Persisted ``node_id -> (x, y)`` overlay for one vault's canvas."""

    def __init__(self, vault_root: Path):
        self._layout_path = vault_root / _LAYOUT_DIR / _LAYOUT_FILENAME
        self._positions: dict[str, dict[str, float]] = {}
        self._load()

    def _load(self) -> None:
        if not self._layout_path.exists():
            return
        raw = json.loads(self._layout_path.read_text(encoding="utf-8"))
        self._positions = raw.get("positions", {})

    def _save(self) -> None:
        payload = {"version": 1, "positions": self._positions}
        atomic_write(
            self._layout_path,
            json.dumps(payload, indent=2, ensure_ascii=False, sort_keys=True),
        )

    def get(self, node_id: str) -> NodePosition | None:
        """Return ``node_id``'s saved position, or ``None`` if it's
        never been moved (or was moved, then reset/discarded)."""
        raw = self._positions.get(node_id)
        if raw is None:
            return None
        return NodePosition(x=raw["x"], y=raw["y"])

    def set(self, node_id: str, x: float, y: float) -> None:
        """Record that ``node_id`` was moved to ``(x, y)``."""
        self._positions[node_id] = {"x": x, "y": y}
        self._save()

    def all(self) -> dict[str, NodePosition]:
        """Every saved position, keyed by node id."""
        return {
            node_id: NodePosition(x=raw["x"], y=raw["y"])
            for node_id, raw in self._positions.items()
        }

    def discard(self, node_id: str) -> None:
        """Forget one node's saved position.

        For when a node it referred to has been renamed or removed
        upstream -- the overlay shouldn't keep pointing at an id the
        current graph no longer has. Reconciling *which* ids have gone
        stale against a live graph is a caller's job (a future PR); this
        method only does the forgetting once told to.
        """
        self._positions.pop(node_id, None)
        self._save()

    def reset(self) -> None:
        """Discard every saved position -- the "reset to auto-layout"
        action from the architecture spec. The next render has nothing
        to overlay and falls back entirely to the renderer's computed
        layout, which is exactly the point.
        """
        self._positions = {}
        self._save()
