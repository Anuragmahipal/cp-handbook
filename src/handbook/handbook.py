"""Public entry point for the handbook persistence engine."""

from __future__ import annotations

from collections.abc import Callable, Mapping
from datetime import datetime
from pathlib import Path

from handbook.config import Config
from handbook.core.folders import resolve_folder
from handbook.core.renderer import Renderer
from handbook.core.storage import StorageEngine
from handbook.exceptions import DuplicateItemError, InvalidItemError
from handbook.models import Algorithm, KnowledgeItem
from handbook.notes import Note, read_note, refresh_note, typed_text
from handbook.notes.overlay import written_at
from handbook.renderers.markdown_renderer import MarkdownRenderer
from handbook.utils.slug import file_name


class Handbook:
    """Wires together folder resolution, rendering, and storage.

    Callers never need to know about filenames, directories, templates,
    or duplicate handling -- they just hand over a model::

        hb = Handbook()
        hb.store(Algorithm(title="Binary Exponentiation"))
        hb.store(Problem(title="...", platform="Codeforces", ...))

    Args:
        root: Vault root directory. Defaults to the vault in the settings
            (:mod:`handbook.config`), or ``./vault`` if there is none, so
            ``Handbook()`` works with zero setup. Passing this explicitly
            (e.g. a ``tmp_path`` in tests) keeps Handbook fully isolated
            from any real vault or config file.
        renderer: Output-format renderer. Defaults to
            :class:`~handbook.renderers.markdown_renderer.MarkdownRenderer`.
            Swapping in an HTML/JSON/PDF renderer later requires no
            changes to storage or to ``store()``.
    """

    def __init__(
        self, root: Path | str | None = None, renderer: Renderer | None = None
    ):
        if root is None:
            root = Config.load().vault_path or Path.cwd() / "vault"
        self.root = Path(root)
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

    def create(self, item: KnowledgeItem) -> Path:
        """:meth:`store` for an item that has no note yet.

        ``store()`` writes a note anew when it's given an item it knows,
        and with it goes everything typed into that note. Whatever runs
        without somebody watching uses this instead: it only ever adds a
        file, and leaves changing one to :meth:`refresh`.

        Raises:
            DuplicateItemError: if the item has a note, or its place is
                taken by another one.
        """
        path = self.note_path(item.id)
        if path is not None:
            raise DuplicateItemError(f"{item.title!r} already has a note at '{path}'.")
        return self.store(item)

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
        name, new_path = file_name(item.title), path
        if name and path.stem == file_name(previous.title):  # nobody renamed it
            new_path = path.with_stem(name)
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

    def edit(self, path: Path, change: Callable[[Note], str]) -> Note:
        """Rewrite an existing note with what ``change`` makes of it.

        The note is read again right before, so whatever was typed into it
        a second ago is there. If ``change`` raises, the file stays as it
        is. Returns the note as it is then.
        """
        note = read_note(path, self.root)
        self._storage.overwrite(path, note.encode(change(note)))
        return read_note(path, self.root)

    def append(self, note: Note, text: str) -> Note:
        """Add ``text`` at the end of an existing note. Returns the note as
        it is then."""
        return self.edit(
            note.path, lambda now: f"{now.text.rstrip()}\n\n{text.strip()}\n"
        )

    def typed_into(self, note: Note, item: KnowledgeItem) -> str:
        """Everything a person typed or changed in ``note``, given that it
        was generated from ``item``. Empty if there's nothing."""
        written = _dates_in(note, item) | {"id": note.properties.get("id", item.id)}
        return typed_text(
            note.text, self._renderer.render(item.model_copy(update=written))
        )

    def set_aside(self, note: Note) -> Path | None:
        """Take a note out of the vault by moving it to
        ``.handbook/removed/``. Returns where it went.

        ``None`` means it's still there, because it was changed since it was
        read. Whoever decided that it can go didn't know what it says now.
        """
        if read_note(note.path, self.root).text != note.text:
            return None
        return self._storage.set_aside(note.path)

    def follow(self, notes: Mapping[str, Note]) -> None:
        """Take in where the notes in ``notes`` are, by item id: those that
        were moved or renamed by hand since the last run, and those that
        somebody wrote themselves."""
        self._storage.follow(
            {item_id: (note.path, written_at(note)) for item_id, note in notes.items()}
        )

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
