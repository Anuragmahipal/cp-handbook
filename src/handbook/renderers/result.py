"""``RenderResult``: what a renderer produces, independent of what kind
of renderer produced it.

Originally lived inside ``handbook.renderers.notebook`` with a note
that it should be "lifted out to a shared location" the day a second
renderer needed the same shape. ``CanvasRenderer`` is that second
renderer -- it returns a standalone HTML document exactly the way
``NotebookRenderer`` does, so this class moved here rather than being
duplicated. ``handbook.renderers.notebook.result`` still re-exports it
for backward compatibility; nothing about ``NotebookRenderer``'s public
behavior changed.
"""

from __future__ import annotations

from pathlib import Path

from pydantic import BaseModel, ConfigDict

from handbook.utils.filesystem import atomic_write


class RenderResult(BaseModel):
    """The output of rendering one artifact: a standalone HTML document,
    its stylesheet (both combined into ``html`` via an inline
    ``<style>`` tag, and also exposed separately for programmatic
    reuse), and any binary assets it references.
    """

    model_config = ConfigDict(frozen=True)

    title: str
    html: str
    """A complete, standalone HTML document -- opening it directly in
    a browser (no server, no build step) reproduces the full output,
    including styling."""
    css: str
    """The stylesheet, already inlined into ``html``'s ``<style>``
    tag. Exposed separately so a caller that wants to reuse the same
    visual language across several renders (a shared stylesheet file)
    doesn't have to extract it by parsing ``html`` back out."""
    assets: dict[str, bytes] = {}
    """Binary assets (fonts, icons) this render references by name.
    Empty today -- everything currently produced by either renderer is
    inline SVG/JSON and CSS, so nothing external is needed yet."""

    def write(self, directory: Path, *, filename: str = "output.html") -> Path:
        """Write ``html`` to ``directory / filename`` and any
        ``assets`` alongside it. Returns the path written to.

        Uses the same atomic-write primitive
        ``handbook.core.storage.StorageEngine`` uses, without going
        through ``StorageEngine`` itself -- this writes a rendered
        *artifact* for a person to open in a browser, not a
        knowledge-base entry for :class:`~handbook.core.storage.
        StorageEngine` to track and deduplicate.
        """
        target = Path(directory) / filename
        atomic_write(target, self.html)
        for asset_name, data in self.assets.items():
            (Path(directory) / asset_name).write_bytes(data)
        return target
