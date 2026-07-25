"""Tests for CanvasLayoutStore: a persisted node_id -> (x, y) overlay.

Mirrors the spirit of how ``handbook.core.index.StorageIndex`` is
exercised elsewhere -- a small persisted key/value store, tested
directly against the filesystem rather than through a higher-level
pipeline.
"""

from __future__ import annotations

import json
from pathlib import Path

from handbook.canvas import CanvasLayoutStore, NodePosition


def test_unknown_node_has_no_position(vault_root: Path):
    store = CanvasLayoutStore(vault_root)

    assert store.get("some-node-id") is None
    assert store.all() == {}


def test_set_then_get_round_trips(vault_root: Path):
    store = CanvasLayoutStore(vault_root)

    store.set("node-a", 10.5, -3.0)

    assert store.get("node-a") == NodePosition(x=10.5, y=-3.0)


def test_positions_persist_across_instances(vault_root: Path):
    """The whole point of this store: a second process/instance opening
    the same vault sees what the first one saved."""
    CanvasLayoutStore(vault_root).set("node-a", 1.0, 2.0)

    reopened = CanvasLayoutStore(vault_root)

    assert reopened.get("node-a") == NodePosition(x=1.0, y=2.0)


def test_set_overwrites_a_previous_position(vault_root: Path):
    store = CanvasLayoutStore(vault_root)
    store.set("node-a", 1.0, 2.0)

    store.set("node-a", 99.0, 100.0)

    assert store.get("node-a") == NodePosition(x=99.0, y=100.0)


def test_all_returns_every_saved_position(vault_root: Path):
    store = CanvasLayoutStore(vault_root)
    store.set("node-a", 1.0, 2.0)
    store.set("node-b", 3.0, 4.0)

    assert store.all() == {
        "node-a": NodePosition(x=1.0, y=2.0),
        "node-b": NodePosition(x=3.0, y=4.0),
    }


def test_discard_forgets_one_node_without_touching_others(vault_root: Path):
    store = CanvasLayoutStore(vault_root)
    store.set("node-a", 1.0, 2.0)
    store.set("node-b", 3.0, 4.0)

    store.discard("node-a")

    assert store.get("node-a") is None
    assert store.get("node-b") == NodePosition(x=3.0, y=4.0)


def test_discard_on_an_unknown_node_is_a_harmless_no_op(vault_root: Path):
    store = CanvasLayoutStore(vault_root)

    store.discard("never-existed")  # must not raise

    assert store.all() == {}


def test_reset_clears_every_position(vault_root: Path):
    store = CanvasLayoutStore(vault_root)
    store.set("node-a", 1.0, 2.0)
    store.set("node-b", 3.0, 4.0)

    store.reset()

    assert store.all() == {}
    # ... and the empty state is itself durable, not just in-memory.
    assert CanvasLayoutStore(vault_root).all() == {}


def test_file_is_written_under_dot_handbook_canvas(vault_root: Path):
    CanvasLayoutStore(vault_root).set("node-a", 1.0, 2.0)

    layout_path = vault_root / ".handbook" / "canvas" / "layout.json"
    assert layout_path.exists()


def test_file_contents_are_deterministic_regardless_of_insertion_order(
    vault_root: Path,
):
    """Two stores with the same positions inserted in a different order
    must serialize to the exact same bytes -- keeps this file's diffs
    meaningful in version control."""
    first_path = vault_root / "a"
    second_path = vault_root / "b"

    first = CanvasLayoutStore(first_path)
    first.set("node-a", 1.0, 2.0)
    first.set("node-b", 3.0, 4.0)

    second = CanvasLayoutStore(second_path)
    second.set("node-b", 3.0, 4.0)
    second.set("node-a", 1.0, 2.0)

    first_bytes = (first_path / ".handbook" / "canvas" / "layout.json").read_text()
    second_bytes = (second_path / ".handbook" / "canvas" / "layout.json").read_text()
    assert first_bytes == second_bytes


def test_persisted_json_has_a_version_field(vault_root: Path):
    CanvasLayoutStore(vault_root).set("node-a", 1.0, 2.0)

    layout_path = vault_root / ".handbook" / "canvas" / "layout.json"
    raw = json.loads(layout_path.read_text(encoding="utf-8"))

    assert raw["version"] == 1
    assert raw["positions"]["node-a"] == {"x": 1.0, "y": 2.0}


def test_a_missing_layout_file_behaves_like_an_empty_store(vault_root: Path):
    """A vault that's never had a node dragged has no layout.json at
    all yet -- the store must treat that exactly like an empty one,
    never raise."""
    store = CanvasLayoutStore(vault_root)

    assert store.all() == {}
    assert not (vault_root / ".handbook" / "canvas" / "layout.json").exists()
