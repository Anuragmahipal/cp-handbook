"""Tests for handbook.notes.note: reading one Markdown file back as data."""

from __future__ import annotations

from datetime import date
from pathlib import Path

import pytest

from handbook.exceptions import NoteError
from handbook.notes import read_note
from handbook.notes.note import property_chunks


def _read(tmp_path: Path, text: str | bytes):
    path = tmp_path / "Problems" / "some-note.md"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(text if isinstance(text, bytes) else text.encode("utf-8"))
    return read_note(path, tmp_path)


def test_properties_and_body_are_separated(tmp_path: Path):
    note = _read(tmp_path, "---\ntitle: Sum\nrating: 800\n---\n\n# Sum\n\ntext\n")

    assert note.properties == {"title": "Sum", "rating": 800}
    assert note.body == "\n# Sum\n\ntext\n"
    assert note.relative_path == "Problems/some-note.md"
    assert note.problems == []


def test_a_note_without_properties_is_all_body(tmp_path: Path):
    note = _read(tmp_path, "# Segment Tree\n\nmy own words\n")

    assert note.properties == {}
    assert note.body == "# Segment Tree\n\nmy own words\n"
    assert note.problems == []


def test_a_horizontal_rule_in_the_body_is_not_mistaken_for_properties(tmp_path: Path):
    note = _read(tmp_path, "---\ntitle: A\n---\nintro\n\n---\n\nmore: text\n")

    assert note.properties == {"title": "A"}
    assert note.body == "intro\n\n---\n\nmore: text\n"


def test_an_empty_file_is_an_empty_note(tmp_path: Path):
    note = _read(tmp_path, "")

    assert (note.properties, note.body, note.problems) == ({}, "", [])


def test_one_broken_property_does_not_take_the_others_down(tmp_path: Path):
    note = _read(
        tmp_path,
        "---\naliases: [Sum, the sum\nrating: 1500\nstatus: Mastered\n---\nbody\n",
    )

    assert note.properties == {"rating": 1500, "status": "Mastered"}
    assert note.problems == ["not valid YAML, so ignored: `aliases`"]
    assert note.body == "body\n"


@pytest.mark.parametrize(
    "typed, meant",
    [
        ('title: "The "Quoted" Problem"', 'The "Quoted" Problem'),
        ('title: "The "Quoted" Problem"  # check', 'The "Quoted" Problem'),
        ("title: Sum: the Return", "Sum: the Return"),
        ("title: Sum: the Return  # check", "Sum: the Return"),
        ("title: *special", "*special"),
        ("title: @home", "@home"),
        ('title: "Problem #1 "x""', 'Problem #1 "x"'),
        ('title: "ends with a \\"', "ends with a \\"),
    ],
)
def test_a_broken_line_that_is_still_clear_is_read_as_it_looks(
    tmp_path: Path, typed: str, meant: str
):
    note = _read(tmp_path, f"---\n{typed}\nrating: 1500\n---\nbody\n")

    assert note.properties == {"title": meant, "rating": 1500}
    assert note.problems == ["not valid YAML, so read as plain text: `title`"]
    assert note.may_be_misquoted


@pytest.mark.parametrize(
    "typed, meant",
    [
        ("tags:\n  - *special\n  - dp", ["*special", "dp"]),
        ("tags:\n- *special  # odd\n- dp", ["*special", "dp"]),
        ("tags:\n  - a: b\n  - yes\n  - 1520\n  - dp", ["a: b", "yes", "1520", "dp"]),
        ('tags:\n  - "a: b"\n  - 2021-05-05', ["a: b", "2021-05-05"]),
        ("tags: [yes, 1520, dp]", ["True", "1520", "dp"]),
        ("tags: [dp, greedy]", ["dp", "greedy"]),
        ("tags:\n  - dp\n  -", ["dp"]),
    ],
)
def test_tags_are_always_text(tmp_path: Path, typed: str, meant: list[str]):
    note = _read(tmp_path, f"---\n{typed}\n---\nbody\n")

    assert note.properties == {"tags": meant}


def test_properties_that_are_never_closed_are_still_read_and_reported(tmp_path: Path):
    note = _read(tmp_path, "---\ntitle: Sum\nid: abc\n\n# Sum\n\nmy text\n")

    assert note.properties == {"title": "Sum", "id": "abc"}
    assert "my text" in note.body
    assert len(note.problems) == 1
    assert "never closed" in note.problems[0]


def test_text_that_is_not_properties_is_reported_not_raised(tmp_path: Path):
    note = _read(tmp_path, "---\njust a sentence\n---\nbody\n")

    assert note.properties == {}
    assert note.body == "body\n"
    assert note.problems


@pytest.mark.parametrize("value", ["2021-13-45", "[unclosed", "{a: b", "&a *other"])
def test_unusable_values_never_raise(tmp_path: Path, value: str):
    note = _read(tmp_path, f"---\ncreated: {value}\ntitle: Kept\n---\nbody\n")

    assert note.properties.get("title") == "Kept"
    assert note.body == "body\n"


def test_dates_come_back_as_dates(tmp_path: Path):
    note = _read(tmp_path, "---\ncreated: 2021-05-05\n---\n")

    assert note.properties == {"created": date(2021, 5, 5)}


def test_windows_line_endings_are_read_and_restored(tmp_path: Path):
    note = _read(tmp_path, b"---\r\ntitle: Sum\r\n---\r\none\r\ntwo\r\n")

    assert note.properties == {"title": "Sum"}
    assert note.body == "one\ntwo\n"
    assert note.encode(note.text) == "---\r\ntitle: Sum\r\n---\r\none\r\ntwo\r\n"


def test_one_pasted_line_does_not_change_all_the_others(tmp_path: Path):
    note = _read(tmp_path, b"---\ntitle: Sum\n---\none\npasted\r\n")

    assert note.body == "one\npasted\n"
    assert "\r" not in note.encode(note.text)


def test_a_byte_order_mark_does_not_hide_the_properties(tmp_path: Path):
    note = _read(tmp_path, b"\xef\xbb\xbf---\ntitle: Sum\n---\nbody\n")

    assert note.properties == {"title": "Sum"}
    assert note.encode(note.text).startswith("\ufeff---")


def test_a_file_that_is_not_text_raises_a_readable_error(tmp_path: Path):
    with pytest.raises(NoteError, match="isn't UTF-8 text"):
        _read(tmp_path, b"\xff\xfe\x00binary")


def test_a_missing_file_raises_a_readable_error(tmp_path: Path):
    with pytest.raises(NoteError, match="can't be read"):
        read_note(tmp_path / "gone.md", tmp_path)


def test_property_chunks_reassemble_to_the_original_text():
    frontmatter = (
        "# my own comment\n"
        "title: X\n"
        "tags:\n"
        "- not indented\n"
        "- second\n"
        "\n"
        "# about the rating\n"
        "rating: 800  # felt harder\n"
        "summary: |\n"
        "  line one\n"
        "\n"
        "  line two\n"
        "Date solved: today\n"
    )

    chunks = property_chunks(frontmatter)

    assert "\n".join(text for _, text in chunks) == frontmatter
    assert [name for name, _ in chunks if name] == [
        "title",
        "tags",
        "rating",
        "summary",
        "Date solved",
    ]
    assert dict(chunks)["summary"] == "summary: |\n  line one\n\n  line two"
