"""Storage engine: the only code in the handbook that touches the filesystem.

StorageEngine owns *where* and *how* rendered content is persisted. It
receives an opaque ``content: str`` plus the metadata needed to place it,
and is responsible for:

  * creating directories
  * generating filenames (via slug)
  * detecting duplicates (by id and by title/slug)
  * atomic, crash-safe writes
  * returning the final stored path

It contains no rendering logic whatsoever -- it never inspects or
understands the *content* it's asked to write. That separation is what
lets future renderers (HTML, JSON, PDF, ...) reuse this engine unchanged.

Duplicate policy
-----------------
Storage makes writes idempotent and predictable using three rules,
checked in this order:

1. **Same id (UUID) as an existing item -> same object.**
   This is treated as an update-in-place: the file is rewritten,
   ``created_at`` is preserved from the first time this id was stored,
   and ``updated_at`` is refreshed. If the title changed since the last
   store (and so the slug/filename changed), the item is relocated and
   its old file is removed -- there is never more than one file per id.

2. **Same title/slug as an existing item, but a different id -> a
   collision.** Two different objects want the same filename.

   * ``overwrite=False`` (the default): the write is rejected with
     :class:`~handbook.exceptions.DuplicateItemError`. Nothing on disk
     is touched.
   * ``overwrite=True``: the existing file is replaced entirely by the
     new item (the old id is forgotten at that path).

3. **A file is already there that the index has never heard of -> also a
   collision.** Somebody wrote that note by hand (or the index was lost).
   Either way it isn't ours to replace, so it's treated exactly like
   rule 2.

4. **No id match, no slug collision -> a brand new item.** It's written
   as-is.

Notes that already exist
-------------------------
``plan()``/``commit()`` write a whole file from rendered content, which
is right for a new note and wrong for one a person has been writing in.
Changing part of an existing note goes through :meth:`StorageEngine.
rewrite` instead, with content that was merged by
:mod:`handbook.notes.refresh` first. A note that has to go is never
deleted, only moved to ``.handbook/removed/`` (:meth:`StorageEngine.
set_aside`).
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

from handbook.core.index import StorageIndex
from handbook.exceptions import DuplicateItemError, StorageError
from handbook.models import KnowledgeItem
from handbook.utils.filesystem import atomic_write, ensure_directory
from handbook.utils.slug import file_name

_REMOVED_FOLDER = Path(".handbook") / "removed"


@dataclass(frozen=True, slots=True)
class StoragePlan:
    """Where an item will be written and what its persisted metadata is.

    Produced by :meth:`StorageEngine.plan` *before* anything is rendered,
    so the renderer can embed the final, correct ``created_at`` /
    ``updated_at`` values. Handed back to :meth:`StorageEngine.commit`
    once the caller has rendered content for ``item``.
    """

    item: KnowledgeItem
    absolute_path: Path
    relative_path: str
    is_update: bool
    stale_relative_path: str | None = None
    """Old location to delete, if this item moved because its title changed."""


class StorageEngine:
    """Production storage layer for one vault root."""

    def __init__(self, root: Path):
        self.root = Path(root)
        self._index = StorageIndex(self.root)

    def plan(
        self,
        item: KnowledgeItem,
        *,
        folder_name: str,
        extension: str,
        overwrite: bool,
    ) -> StoragePlan:
        """Resolve the destination and metadata for ``item`` without writing it.

        Raises:
            StorageError: if a filesystem-safe filename can't be derived
                from the item's title.
            DuplicateItemError: if a different item -- or a file the
                index doesn't know -- already owns this title's slot and
                ``overwrite`` is ``False``.
        """
        name = file_name(item.title)
        if not name:
            raise StorageError(
                f"Could not derive a filename from title {item.title!r}: "
                "it produced an empty slug."
            )

        relative_path = f"{folder_name}/{name}{extension}"
        now = datetime.now()

        existing = self._index.get_by_id(item.id)
        if existing is not None:
            if existing.relative_path != relative_path and not overwrite:
                self._refuse_if_taken(item, relative_path)
            resolved = item.model_copy(
                update={"created_at": existing.created_at, "updated_at": now}
            )
            stale = (
                existing.relative_path
                if existing.relative_path != relative_path
                else None
            )
            return StoragePlan(
                item=resolved,
                absolute_path=self.root / relative_path,
                relative_path=relative_path,
                is_update=True,
                stale_relative_path=stale,
            )

        if self._is_taken(item, relative_path):
            if not overwrite:
                self._refuse_if_taken(item, relative_path)
            resolved = item.model_copy(update={"updated_at": now})
            return StoragePlan(
                item=resolved,
                absolute_path=self.root / relative_path,
                relative_path=relative_path,
                is_update=True,
            )

        resolved = item.model_copy(update={"updated_at": now})
        return StoragePlan(
            item=resolved,
            absolute_path=self.root / relative_path,
            relative_path=relative_path,
            is_update=False,
        )

    def _is_taken(self, item: KnowledgeItem, relative_path: str) -> bool:
        """Is there a file at ``relative_path`` that isn't ``item``'s? Where
        a note was deleted by hand, its place is free again."""
        if not (self.root / relative_path).exists():
            return False
        return self._index.get_owner(relative_path) != item.id

    def _refuse_if_taken(self, item: KnowledgeItem, relative_path: str) -> None:
        if self._is_taken(item, relative_path):
            raise DuplicateItemError(
                f"An item titled {item.title!r} already exists at "
                f"'{relative_path}'. Pass overwrite=True to replace it, "
                "or change the title."
            )

    def commit(self, plan: StoragePlan, content: str) -> Path:
        """Write ``content`` to disk according to ``plan`` and update the index.

        Returns the absolute path the content was written to.
        """
        ensure_directory(plan.absolute_path.parent)
        atomic_write(plan.absolute_path, content)

        if plan.stale_relative_path is not None:
            (self.root / plan.stale_relative_path).unlink(missing_ok=True)
            self._index.drop_path(plan.stale_relative_path)

        owner_id = self._index.get_owner(plan.relative_path)
        if owner_id is not None and owner_id != plan.item.id:
            self._index.drop_path(plan.relative_path)

        self._index.upsert(plan.item.id, plan.relative_path, plan.item.created_at)
        return plan.absolute_path

    # -- notes that already exist ------------------------------------------
    def path_of(self, item_id: str) -> Path | None:
        """Where ``item_id``'s note is, or ``None`` if it has none on disk
        -- it was never written, or a person deleted it."""
        record = self._index.get_by_id(item_id)
        if record is None:
            return None
        path = self.root / record.relative_path
        return path if path.exists() else None

    def claim(self, item: KnowledgeItem, path: Path) -> None:
        """Record that the note at ``path`` belongs to ``item``."""
        relative_path = path.relative_to(self.root).as_posix()
        if self._index.get_owner(relative_path) != item.id:
            self._index.upsert(item.id, relative_path, item.created_at)

    def rewrite(
        self, item: KnowledgeItem, content: str, *, path: Path, new_path: Path
    ) -> Path:
        """Replace the note at ``path`` with ``content``, moving it to
        ``new_path`` if that's different.

        ``content`` must already hold everything a person typed into the
        old file -- this only writes, it doesn't check.

        Raises:
            DuplicateItemError: if ``new_path`` is some other note.
        """
        relative_path = new_path.relative_to(self.root).as_posix()
        if new_path != path:
            self._refuse_if_taken(item, relative_path)
        ensure_directory(new_path.parent)
        atomic_write(new_path, content, flush=True)
        if new_path != path:
            path.unlink(missing_ok=True)
        self._index.upsert(item.id, relative_path, item.created_at)
        return new_path

    def overwrite(self, path: Path, content: str) -> None:
        """Replace the note at ``path``, which stays whose it is. As with
        :meth:`rewrite`, ``content`` must hold everything typed into it."""
        atomic_write(path, content, flush=True)

    def set_aside(self, path: Path) -> Path:
        """Take a note out of the vault without deleting it: the file moves
        to ``.handbook/removed/``, under the same folder and name."""
        relative_path = path.relative_to(self.root)
        target = self.root / _REMOVED_FOLDER / relative_path
        count = 1
        while target.exists():
            count += 1
            target = target.with_name(f"{relative_path.stem}-{count}{path.suffix}")
        ensure_directory(target.parent)
        path.replace(target)
        self._index.drop_path(relative_path.as_posix())
        return target

    def follow(self, notes: dict[str, tuple[Path, datetime]]) -> None:
        """Catch up with notes a person moved or renamed.

        ``notes`` maps an item id to its ``(path, created_at)`` as found on
        disk. A file that is still where the index says it is stays put,
        even if a copy of it carries the same id -- but not if it is another
        item's note by now, because two of them traded names.
        """
        known = self._index.paths()
        found = {
            item_id: (path.relative_to(self.root).as_posix(), created_at)
            for item_id, (path, created_at) in notes.items()
        }
        whose = {place: item_id for item_id, (place, _) in found.items()}
        self._index.follow(
            {
                item_id: place
                for item_id, place in found.items()
                if item_id not in known
                or not (self.root / known[item_id]).exists()
                or whose.get(known[item_id], item_id) != item_id
            }
        )
