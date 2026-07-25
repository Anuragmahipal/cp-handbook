"""Backward-compatible re-export.

``RenderResult`` moved to :mod:`handbook.renderers.result` once
``CanvasRenderer`` became a second consumer of the same shape (see that
module's docstring). This shim keeps every existing import of
``handbook.renderers.notebook.result.RenderResult`` and
``handbook.renderers.notebook.RenderResult`` working unchanged.
"""

from __future__ import annotations

from handbook.renderers.result import RenderResult

__all__ = ["RenderResult"]
