"""Reading hand-written notes back, and updating notes without losing them.

::

    from handbook.notes import read_note, refresh_note

    note = read_note(path, vault_root)      # -> Note: properties + body
    note.problems                           # what couldn't be read, in words

The vault's Markdown files belong to the person writing in them. This
package is where the rest of the handbook learns what they wrote
(:mod:`handbook.notes.note`) and the only way a generated part of an
existing note is ever changed (:mod:`handbook.notes.refresh`).
"""

from __future__ import annotations

from handbook.notes.note import Note, read_note
from handbook.notes.refresh import refresh_note, typed_lines
from handbook.notes.scan import read_notes

__all__ = ["Note", "read_note", "read_notes", "refresh_note", "typed_lines"]
