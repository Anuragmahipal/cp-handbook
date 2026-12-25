"""Public entry point for the handbook persistence engine."""

from __future__ import annotations

from collections.abc import Iterable
from datetime import datetime
from pathlib import Path

from handbook.core.folders import resolve_folder
from handbook.core.renderer import Renderer
from handbook.core.storage import StorageEngine
from handbook.exceptions import InvalidItemError
from handbook.models import Algorithm, KnowledgeItem
from handbook.notes import Note, read_note, refresh_note, typed_lines
from handbook.renderers.markdown_renderer import MarkdownRenderer
from handbook.settings import settings


class Handbook:
    """Wires together folder resolution, rendering, and storage.

    Callers never need to know about filenames, directories, templates,
    or duplicate handling -- they just hand over a model::

        hb = Handbook()
        hb.store(Algorithm(title="Binary Exponentiation"))
        hb.store(Problem(title="...", platform="Codeforces", ...))

    Args:
        root: Vault root directory. Defaults to
            :attr:`handbook.settings.settings.vault_path`. Passing this
            explicitly (e.g. a ``tmp_path`` in tests) keeps Handbook
            fully isolated from any real vault or config file.
        renderer: Output-format renderer. Defaults to
            :class:`~handbook.renderers.markdown_renderer.MarkdownRenderer`.
            Swapping in an HTML/JSON/PDF renderer later requires no
            changes to storage or to ``store()``.
    """

    def __init__(
        self, root: Path | str | None = None, renderer: Renderer | None = None
    ):
        self.root = Path(root) if root is not None else settings.vault_path
        self._renderer = renderer if renderer is not None else MarkdownRenderer()
        self._storage = StorageEngine(self.root)

    def store(self, item: KnowledgeItem, *, overwrite: bool = False) -> Path:
        """Persist any KnowledgeItem (Algorithm, Problem, Pattern, Mistake, ...).

        The folder, filename, and metadata (``created_at``/``updated_at``,
        preserving the item's existing ``id``) are all resolved
        automatically -- the caller supplies no path information.

        Args:
            item: The model instance to persist.
            overwrite: If a *different* item already occupies this
                item's title/slug, ``overwrite=True`` replaces it.
                Storing the same ``id`` again is always allowed
                regardless of this flag (see module docs on duplicate
                policy in :mod:`handbook.core.storage`).

        Returns:
            The absolute path the item was written to.

        Raises:
            InvalidItemError: if ``item`` is not a ``KnowledgeItem``.
            DuplicateItemError: on an unresolved title collision.
            StorageError: if a filename can't be derived from the title.
        """
        if not isinstance(item, KnowledgeItem):
            raise InvalidItemError(
                f"store() expects a KnowledgeItem instance, got "
                f"{type(item).__name__!r}."
            )

        folder_name = resolve_folder(item)
        extension = self._renderer.extension

        plan = self._storage.plan(
            item, folder_name=folder_name, extension=extension, overwrite=overwrite
        )
        content = self._renderer.render(plan.item)
        return self._storage.commit(plan, content)

    def note_path(self, item_id: str) -> Path | None:
        """Where the note for ``item_id`` is, or ``None`` if there isn't one
        (never written, or deleted by hand)."""
        return self._storage.path_of(item_id)

    def refresh(
        self,
        item: KnowledgeItem,
        *,
        previous: KnowledgeItem,
        path: Path | None = None,
    ) -> Path | None:
        """Bring an existing note up to date with ``item``, keeping every
        word that was typed into it.

        Where :meth:`store` writes a whole note, this changes only what the
        handbook itself generated -- see :mod:`handbook.notes.refresh`. The
        file is left untouched, timestamps included, when nothing it shows
        has changed.

        Args:
            item: What the note should say now. May carry a different id
                or title than ``previous``; the file is renamed along with
                the title unless a person already renamed it themselves.
            previous: The item exactly as the note was last written from
                it. This is what tells generated text from typed text, so
                it must not already include the changes.
            path: Which file to update, for a note that isn't filed under
                ``previous.id`` yet. From then on it belongs to ``item``.

        Returns:
            The note's path, or ``None`` if there's no note on disk. A
            note somebody deleted is not brought back.

        Raises:
            NoteError: if the note can't be read, or can't be updated
                without losing something typed. The file is unchanged.
            DuplicateItemError: if the new title's file name is taken by
                another note. The file is unchanged.
        """
        path = path or self._storage.path_of(previous.id)
        if path is None:
            return None
        note = read_note(path, self.root)
        written = _dates_in(note, item)
        old = self._renderer.render(previous.model_copy(update=written))
        text = refresh_note(
            note.text,
            previous=old,
            fresh=self._renderer.render(item.model_copy(update=written)),
        )
        still_generated_name = path.stem == previous.slug
        new_path = path.with_stem(item.slug) if still_generated_name else path
        if text == note.text and new_path == path:
            self._storage.claim(item, path)
            return path

        now = written | {"updated_at": datetime.now()}
        content = refresh_note(
            note.text,
            previous=old,
            fresh=self._renderer.render(item.model_copy(update=now)),
        )
        stored = item.model_copy(update=written)
        return self._storage.rewrite(
            stored, note.encode(content), path=path, new_path=new_path
        )

    def typed_into(self, note: Note, item: KnowledgeItem) -> list[str]:
        """Every line of ``note`` that a person typed or changed, given that
        it was generated from ``item``. Empty if there's nothing."""
        written = _dates_in(note, item) | {"id": note.properties.get("id", item.id)}
        return typed_lines(
            note.text, self._renderer.render(item.model_copy(update=written))
        )

    def set_aside(self, path: Path) -> Path:
        """Take a note out of the vault by moving it to
        ``.handbook/removed/``. Returns where it went."""
        return self._storage.set_aside(path)

    def follow(self, notes: Iterable[Note]) -> None:
        """Notice notes that were moved or renamed by hand since the last
        run, going by the ``id`` property each one carries."""
        found: dict[str, tuple[Path, datetime]] = {}
        for note in notes:
            item_id = note.properties.get("id")
            if isinstance(item_id, str) and item_id not in found:
                created = _as_datetime(note.properties.get("created"))
                found[item_id] = (note.path, created or datetime.now())
        self._storage.follow(found)

    def create_algorithm(self, title: str, **fields) -> Path:
        """Convenience wrapper over ``store()`` for the common case.

        Delegates entirely to :meth:`store` -- no filesystem logic lives
        here.
        """
        return self.store(Algorithm(title=title, **fields))


def _dates_in(note: Note, item: KnowledgeItem) -> dict[str, datetime]:
    """The dates printed in ``note``. They say when it was written, which
    the item it came from doesn't know, so they have to come from the file
    for its generated text to be reproduced exactly."""
    created = _as_datetime(note.properties.get("created"))
    updated = _as_datetime(note.properties.get("updated"))
    return {
        "created_at": created or item.created_at,
        "updated_at": updated or item.updated_at,
    }


def _as_datetime(value: object) -> datetime | None:
    if isinstance(value, datetime):
        return value
    if isinstance(value, str):
        try:
            return datetime.fromisoformat(value)
        except ValueError:
            return None
    return None
