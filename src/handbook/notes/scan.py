"""Finding the vault's Markdown notes on disk."""

from __future__ import annotations

from collections.abc import Iterable
from pathlib import Path

from handbook.exceptions import NoteError
from handbook.notes.note import Note, read_note


def read_notes(
    vault_root: Path, folders: Iterable[str]
) -> tuple[list[Note], list[str]]:
    """Read every note in ``folders``, subfolders included, sorted by path.

    Returns ``(notes, warnings)``. A file that can't be read at all is
    named in a warning and skipped; it never stops the others from being
    read. Hidden files and folders are left out, and so are Excalidraw
    drawings, which only look like Markdown.
    """
    notes: list[Note] = []
    warnings: list[str] = []
    for folder in folders:
        root = vault_root / folder
        for path in sorted(root.rglob("*.md")):
            inside = path.relative_to(root)
            if any(part.startswith(".") for part in inside.parts):
                continue
            if path.name.endswith(".excalidraw.md") or not path.is_file():
                continue
            try:
                notes.append(read_note(path, vault_root))
            except NoteError as error:
                warnings.append(f"{path.relative_to(vault_root).as_posix()} {error}")
    return notes, warnings
