"""Every stored note's properties must be valid YAML that says exactly
what the item says.

The templates used to paste text between two quotes and hope. A title
with a quote in it, or Codeforces' own tag ``*special``, gave a note that
neither Obsidian nor this package could read.
"""

from __future__ import annotations

import random
from pathlib import Path

import pytest

from handbook import Handbook
from handbook.models import Algorithm, Contest, Mistake, Pattern, Problem, Topic
from handbook.models.base import KnowledgeItem
from handbook.notes import read_note
from handbook.sync.pipeline import run_rebuild, run_sync

AWKWARD = [
    'The "Quoted" Problem',
    'ends with a quote"',
    "back\\slash",
    "C:\\new\\table",
    "trailing backslash\\",
    "colon: space",
    "hash # tag",
    "it's",
    "'single'",
    "*special",
    "&anchor",
    "!bang",
    "%percent",
    "@at",
    "`tick`",
    "- dash",
    "? question",
    "| pipe",
    "> greater",
    "[bracket",
    "{brace: 1}",
    "---",
    "null",
    "~",
    "yes",
    "1520",
    "1e3",
    "2021-05-05",
    "Быстрое возведение",
    "積分 😀",
    "tab\there",
    "nel\x85 ls\u2028 ps\u2029 bom\ufeff del\x7f",
]


def _items(text: str) -> list[KnowledgeItem]:
    """One item of each type, with ``text`` everywhere a property shows it."""
    common = dict(title=text, aliases=[f"alias {text}", "plain"], tags=[text, "dp"])
    return [
        Algorithm(**common),
        Pattern(**common),
        Mistake(**common),
        Topic(**common),
        Contest(**common, platform="Codeforces", url=text),
        Problem(
            **common,
            platform="Codeforces",
            contest=text,
            index=text,
            contest_id=text,
            url=text,
        ),
    ]


def _assert_round_trip(item: KnowledgeItem, tmp_path: Path) -> None:
    from handbook.renderers.markdown_renderer import MarkdownRenderer

    path = tmp_path / "note.md"
    path.write_text(MarkdownRenderer().render(item), encoding="utf-8")
    note = read_note(path, tmp_path)

    assert note.problems == []
    data = item.model_dump(mode="json")
    renamed = {"created": "created_at", "updated": "updated_at"}
    for name, value in note.properties.items():
        expected = data[renamed.get(name, name)]
        assert value == expected or (value == "" and expected is None), name


@pytest.mark.parametrize("text", AWKWARD)
def test_awkward_text_survives_in_every_type_of_note(text: str, tmp_path: Path):
    for item in _items(text):
        _assert_round_trip(item, tmp_path)


@pytest.mark.parametrize("seed", range(150))
def test_random_text_survives(seed: int, tmp_path: Path):
    rng = random.Random(seed)
    alphabet = "ab \"'\\:#*&!|>%@`-?[]{},~=\t0159\u00e9\u2028\x85\u202e😀é"
    text = "".join(rng.choices(alphabet, k=rng.randint(1, 25))).strip() or "x"
    for item in _items(text):
        _assert_round_trip(item, tmp_path)


@pytest.mark.parametrize(
    "item", _items("Plain"), ids=lambda item: type(item).__name__
)
def test_a_note_without_tags_or_aliases_has_empty_lists(item, tmp_path: Path):
    bare = item.model_copy(update={"tags": [], "aliases": []})

    _assert_round_trip(bare, tmp_path)


def test_ordinary_notes_look_the_way_they_always_did(hb: Handbook):
    path = hb.store(
        Problem(
            title="Ordinary Numbers",
            platform="Codeforces",
            contest="1520",
            index="B",
            tags=["brute force", "2-sat", "meet-in-the-middle"],
            rating=800,
        )
    )

    text = path.read_text()
    assert 'title: "Ordinary Numbers"\n' in text
    assert "tags:\n  - brute force\n  - 2-sat\n  - meet-in-the-middle\n" in text
    assert 'platform: "Codeforces"\ncontest: "1520"\nindex: "B"\n' in text


# -- notes that were already stored with broken properties ------------------------


@pytest.mark.parametrize("run", ["sync", "rebuild"])
def test_broken_properties_in_an_existing_vault_are_mended(
    legacy_vault, codeforces, legacy_submissions, run: str
):
    vault_root = legacy_vault("healthy")
    path = vault_root / "Problems" / "the-quoted-problem.md"
    assert read_note(path, vault_root).problems

    if run == "sync":
        client = codeforces(legacy_submissions)
        run_sync("anurag", vault_root=vault_root, client=client)
    else:
        run_rebuild("anurag", vault_root=vault_root)

    note = read_note(path, vault_root)
    assert note.problems == []
    assert note.properties["title"] == 'The "Quoted" \\ Problem'
    assert note.properties["tags"] == ["*special", "dp"]


def test_mending_keeps_everything_else_in_the_note(
    legacy_vault, codeforces, legacy_submissions
):
    vault_root = legacy_vault("healthy")
    path = vault_root / "Problems" / "the-quoted-problem.md"
    text = path.read_text().replace("rating: 1500", "rating: 1400\nmood: puzzled")
    text = text.replace("what was the key insight?", "what was the key insight? None!")
    path.write_text(text + "\nmy own line\n")

    run_sync("anurag", vault_root=vault_root, client=codeforces(legacy_submissions))

    result = path.read_text()
    assert "rating: 1400\nmood: puzzled\n" in result
    assert "what was the key insight? None!" in result
    assert result.endswith("\nmy own line\n")
    assert read_note(path, vault_root).problems == []


def test_a_title_somebody_quoted_properly_themselves_is_left_alone(
    legacy_vault, codeforces, legacy_submissions
):
    vault_root = legacy_vault("healthy")
    path = vault_root / "Problems" / "the-quoted-problem.md"
    mine = "title: 'The \"Quoted\" \\ Problem'"
    path.write_text(
        path.read_text().replace('title: "The "Quoted" \\ Problem"', mine)
    )

    run_sync("anurag", vault_root=vault_root, client=codeforces(legacy_submissions))

    assert mine in path.read_text()


def test_a_backslash_that_happened_to_be_an_escape_is_mended_too(
    vault_root: Path, codeforces, cf_submission_payload
):
    """``title: "a\\new"`` *is* valid YAML. It just means something else."""
    submissions = [cf_submission_payload(id=1, name="a\\new", tags=("x: y", "yes"))]
    run_sync("someone", vault_root=vault_root, client=codeforces(submissions))
    path = next((vault_root / "Problems").glob("*.md"))
    text = path.read_text()
    text = text.replace('title: "a\\\\new"', 'title: "a\\new"')
    text = text.replace('  - "x: y"\n  - "yes"', "  - x: y\n  - yes")
    assert text != path.read_text()
    path.write_text(text)

    run_sync("someone", vault_root=vault_root, client=codeforces(submissions))

    note = read_note(path, vault_root)
    assert note.properties["title"] == "a\\new"
    assert note.properties["tags"] == ["x: y", "yes"]
