"""Tests for handbook.utils.filesystem: how every file of the vault is
written, and its bookkeeping read."""

from __future__ import annotations

import os
from pathlib import Path

import pytest

from handbook import Handbook
from handbook.exceptions import StorageError
from handbook.models import Algorithm
from handbook.notes import read_note
from handbook.utils.filesystem import atomic_write, read_json


def test_line_endings_are_written_as_they_are(tmp_path: Path, monkeypatch):
    """On Windows, a file opened as text turns "\\n" into "\\r\\n" -- and so
    the "\\r\\n" of a note into "\\r\\r\\n", one more for every sync."""
    opened: list[str] = []
    fdopen = os.fdopen

    def _fdopen(fd: int, mode: str, **options):
        opened.append(mode)
        return fdopen(fd, mode, **options)

    monkeypatch.setattr(os, "fdopen", _fdopen)
    path = tmp_path / "note.md"

    atomic_write(path, "one\r\ntwo\né\n")

    assert path.read_bytes() == "one\r\ntwo\né\n".encode()
    assert opened == ["wb"]


@pytest.mark.parametrize("flush", [True, False])
def test_what_cannot_be_written_leaves_the_file_alone(tmp_path: Path, flush: bool):
    path = tmp_path / "note.md"
    atomic_write(path, "before", flush=flush)

    with pytest.raises(UnicodeEncodeError):
        atomic_write(path, "half an emoji: \ud83d", flush=flush)

    assert path.read_text() == "before"
    assert [p.name for p in tmp_path.iterdir()] == ["note.md"]


def test_a_note_is_on_the_disk_before_the_old_one_goes(
    hb: Handbook, vault_root: Path, monkeypatch
):
    """Whatever replaces a note somebody may have written in, that is."""
    before = Algorithm(title="Hashing", id="a")
    path = hb.store(before)
    steps: list[str] = []
    for name in ("fsync", "replace"):
        step = getattr(os, name)
        monkeypatch.setattr(
            os, name, lambda *a, name=name, step=step: (steps.append(name), step(*a))
        )

    hb.append(read_note(path, vault_root), "mine")
    assert steps == ["fsync", "replace"]

    steps.clear()
    hb.refresh(before.model_copy(update={"tags": ["x"]}), previous=before)
    assert steps[:2] == ["fsync", "replace"]


@pytest.mark.parametrize("damaged", ["", "{", "<<<<<<< HEAD\n{}", "[1]", "\x00"])
def test_a_damaged_file_is_reported_by_name(tmp_path: Path, damaged: str):
    path = tmp_path / "state.json"
    path.write_text(damaged)

    with pytest.raises(StorageError, match=r"state\.json is damaged .* delete it"):
        read_json(path)


def test_a_missing_file_holds_nothing(tmp_path: Path):
    assert read_json(tmp_path / "state.json") == {}
