"""Persists a :class:`~handbook.sync.revision_note.RevisionNote` to disk.

Two files per note, matching the existing "internal bookkeeping vs.
human-visible content" split already used by ``handbook.core.index``
and ``handbook.core.storage``:

* A human-readable Markdown preview, in the vault proper, next to
  Algorithms/Problems/etc. -- for a person to actually look at while
  converting it into a handwritten note.
* The canonical JSON intermediate representation, under the vault's
  ``.handbook/`` directory -- for a future handwriting renderer (or any
  other tool) to consume as data, without re-parsing Markdown.

Uses the *existing* Jinja rendering engine
(:func:`handbook.template_engine.render`) and the *existing* atomic
write helper (:func:`handbook.utils.filesystem.atomic_write`) rather
than inventing new ones.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from handbook.exceptions import NoteError, StorageError
from handbook.notes import read_note, refresh_note
from handbook.sync.revision_note import RevisionNote
from handbook.template_engine import render as render_jinja_template
from handbook.utils.filesystem import atomic_write, read_json
from handbook.utils.slug import file_name

REVISION_NOTES_FOLDER = "Revision Notes"
_TEMPLATE_NAME = "sync/revision_note.md.j2"
_JSON_SUBDIR = Path(".handbook") / "sync" / "revision_notes"


@dataclass(frozen=True, slots=True)
class WrittenNote:
    """Where one :class:`RevisionNote` ended up on disk."""

    markdown_path: Path
    json_path: Path


def write_revision_note(vault_root: Path, note: RevisionNote) -> WrittenNote:
    """Render and persist ``note``, returning both output paths.

    Idempotent by construction: both paths are derived deterministically
    from the note's problem (its slug and its id), so re-running this
    for the same problem overwrites the same two files rather than
    accumulating duplicates. Only generated text is ever overwritten: if
    somebody has written in the Markdown file, their text stays.
    """
    payload = note.model_dump(mode="json")
    paths = _paths(vault_root, note)
    markdown = render_jinja_template(_TEMPLATE_NAME, **payload)
    if paths.markdown_path.exists():
        _update(paths, markdown, vault_root)
    else:
        atomic_write(paths.markdown_path, markdown)
    _record(paths, payload)
    return paths


def refresh_revision_note(vault_root: Path, note: RevisionNote) -> None:
    """Bring a revision note that was written before up to date with
    ``note``: a problem only gets its rating and its tags after the round,
    for one thing. What was typed into it stays.

    One that was deleted stays deleted, and one that was renamed stays as it
    is.
    """
    paths = _paths(vault_root, note)
    written_from = _written_from(paths)
    if not written_from or not paths.markdown_path.exists():
        return
    payload = note.model_dump(mode="json")
    payload["generated_at"] = written_from["generated_at"]
    if payload == written_from:
        return
    if _update(paths, render_jinja_template(_TEMPLATE_NAME, **payload), vault_root):
        _record(paths, payload)


def has_revision_note(vault_root: Path, problem_id: str) -> bool:
    """Has a revision note ever been written for this problem? Still true
    after its Markdown file was deleted."""
    return _json_path(vault_root, problem_id).exists()


def _paths(vault_root: Path, note: RevisionNote) -> WrittenNote:
    name = file_name(note.problem_title) or file_name(note.problem_id)
    return WrittenNote(
        markdown_path=vault_root / REVISION_NOTES_FOLDER / f"{name}.md",
        json_path=_json_path(vault_root, note.problem_id),
    )


def _json_path(vault_root: Path, problem_id: str) -> Path:
    # An id is whatever a note says it is, so it could be "../../x" as well.
    return vault_root / _JSON_SUBDIR / f"{file_name(problem_id)}.json"


def _written_from(paths: WrittenNote) -> dict[str, Any]:
    """What the note was last written from. Empty if nobody can tell: there's
    no record of it, or it's damaged. All that depends on it is whether the
    note can be updated, so that's no reason to stop."""
    try:
        return read_json(paths.json_path)
    except StorageError:
        return {}


def _record(paths: WrittenNote, payload: dict[str, Any]) -> None:
    """Keep what the note was just written from."""
    text = json.dumps(payload, indent=2, ensure_ascii=False)
    atomic_write(paths.json_path, text)


def _update(paths: WrittenNote, markdown: str, vault_root: Path) -> bool:
    """Merge ``markdown`` into the file that's already there. Without the
    JSON record there's no telling what in it was generated, and then the
    file simply stays as it is -- as it does if it's half-edited. Returns
    whether it's up to date now."""
    written_from = _written_from(paths)
    if not written_from:
        return False
    previous = render_jinja_template(_TEMPLATE_NAME, **written_from)
    try:
        current = read_note(paths.markdown_path, vault_root)
        text = refresh_note(current.text, previous=previous, fresh=markdown)
    except NoteError:
        return False
    if text != current.text:
        atomic_write(paths.markdown_path, current.encode(text), flush=True)
    return True
