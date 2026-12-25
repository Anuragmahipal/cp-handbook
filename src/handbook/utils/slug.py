from slugify import slugify

_LONGEST_FILE_NAME = 200
"""File systems allow 255 bytes, counting the extension and what a file is
called for a moment while it's written."""


def note_slug(title: str) -> str:
    return slugify(title)


def file_name(title: str) -> str:
    """What the note about ``title`` is called on disk, without its
    extension. Empty if the title is nothing but symbols."""
    return note_slug(title)[:_LONGEST_FILE_NAME].rstrip("-")
