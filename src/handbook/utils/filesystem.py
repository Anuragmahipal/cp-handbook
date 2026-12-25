"""Low-level filesystem helpers shared by the storage engine and index."""

from __future__ import annotations

import json
import os
import shutil
import tempfile
from pathlib import Path
from typing import Any

from handbook.exceptions import StorageError


def ensure_directory(path: Path) -> None:
    """Create ``path`` (and any missing parents) if it doesn't already exist."""
    path.mkdir(parents=True, exist_ok=True)


def atomic_write(path: Path, content: str, encoding: str = "utf-8") -> None:
    """Write ``content`` to ``path`` atomically.

    The content is written to a temporary file in the same directory as
    ``path``, then moved into place with :func:`os.replace`. That rename
    is atomic on both POSIX and Windows, so a reader can never observe a
    partially-written file, and a crash mid-write cannot corrupt whatever
    was already at ``path``. A file that already exists keeps its
    permissions.
    """
    ensure_directory(path.parent)

    fd, tmp_name = tempfile.mkstemp(
        dir=path.parent, prefix=f".{path.name}.", suffix=".tmp"
    )
    try:
        with os.fdopen(fd, "w", encoding=encoding) as tmp_file:
            tmp_file.write(content)
        if path.exists():
            shutil.copymode(path, tmp_name)
        os.replace(tmp_name, path)
    except BaseException:
        Path(tmp_name).unlink(missing_ok=True)
        raise


def read_json(path: Path) -> dict[str, Any]:
    """What one of the vault's bookkeeping files holds. Empty if there's no
    such file.

    Raises:
        StorageError: if it's damaged. None of these files is the only place
            anything is kept, so the message says how to go on without it.
    """
    if not path.exists():
        return {}
    try:
        content = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(content, dict):
            raise ValueError("it isn't an object")
    except ValueError as error:
        raise StorageError(
            f"{path} is damaged ({error}). Go back to an earlier copy of it, or "
            "delete it: the next sync puts it together again from your notes and "
            "Codeforces."
        ) from error
    return content
