"""Tests for handbook.notes.refresh: updating what was generated without
ever losing what was typed. The second half of that is the rule the whole
handbook rests on, so it's also checked against random edits."""

from __future__ import annotations

import random
import re
from pathlib import Path

import pytest

from handbook import Handbook
from handbook.exceptions import DuplicateItemError, NoteError
from handbook.models import Contest, Problem
from handbook.notes import read_note, refresh_note, typed_lines
from handbook.renderers.markdown_renderer import MarkdownRenderer

RENDER = MarkdownRenderer().render


def _problem(**fields) -> Problem:
    defaults = dict(
        id="p-1",
        title="Ordinary Numbers",
        platform="Codeforces",
        contest="1520",
        index="B",
        contest_id="1520",
        tags=["math"],
        algorithms=["Math"],
        solved=False,
        attempts=1,
        created_at="2021-05-05T14:40:00Z",
        updated_at="2021-05-05T14:40:00Z",
    )
    return Problem(**(defaults | fields))


BEFORE = _problem()
AFTER = _problem(
    tags=["math", "brute force"],
    algorithms=["Math", "Brute Force"],
    rating=800,
    difficulty="Trivial",
    solved=True,
    attempts=3,
)


def _refresh(text: str, before=BEFORE, after=AFTER) -> str:
    return refresh_note(text, previous=RENDER(before), fresh=RENDER(after))


# -- a note nobody has edited ----------------------------------------------


def test_an_untouched_note_becomes_exactly_the_fresh_one():
    assert _refresh(RENDER(BEFORE)) == RENDER(AFTER)


def test_nothing_changes_when_there_is_nothing_new():
    text = RENDER(BEFORE).replace("Unsolved", "Unsolved, for now")

    assert refresh_note(text, previous=RENDER(BEFORE), fresh=RENDER(BEFORE)) == text


def test_refreshing_twice_is_the_same_as_refreshing_once():
    once = _refresh(RENDER(BEFORE).replace("> - None recorded yet.", "> - Sieve"))

    assert refresh_note(once, previous=RENDER(AFTER), fresh=RENDER(AFTER)) == once


# -- typed text -------------------------------------------------------------


def test_text_in_an_editable_section_survives_while_the_facts_move_on():
    text = RENDER(BEFORE).replace(
        "> Write your approach here -- what was the key insight?",
        "> Only 9 per length.\n>\n> So count lengths.",
    )

    result = _refresh(text)

    assert "> Only 9 per length.\n>\n> So count lengths." in result
    assert "✅ Solved  ·  **Attempts:** 3" in result
    assert "❌ Unsolved" not in result


def test_text_outside_every_marker_survives():
    mine = "\n## Later\n\n- try with strings\n\n```python\nprint(9)\n```\n"

    assert _refresh(RENDER(BEFORE) + mine).endswith(mine)


def test_a_bullet_added_to_a_generated_list_stays_next_to_the_new_ones():
    text = RENDER(BEFORE).replace("> - **Math**", "> - **Math**\n> - **Digits**")

    result = _refresh(text)

    assert "> - **Math**\n> - **Brute Force**\n> - **Digits**\n" in result


def test_a_bullet_typed_over_the_placeholder_is_kept_when_the_list_fills_up():
    before = _problem(tags=[], algorithms=[])
    text = RENDER(before).replace(
        "> **Algorithms:**\n> - None recorded yet.",
        "> **Algorithms:**\n> - Counting by length",
    )

    result = _refresh(text, before=before)

    assert "> - Counting by length" in result
    assert "> - **Brute Force**" in result


def test_a_generated_line_somebody_changed_is_theirs_now():
    text = RENDER(BEFORE).replace("❌ Unsolved", "❌ Unsolved (ran out of time)")

    result = _refresh(text)

    assert "❌ Unsolved (ran out of time)" in result
    assert "✅ Solved  ·  **Attempts:** 3" in result


def test_a_callout_somebody_deleted_is_not_brought_back():
    lines = RENDER(BEFORE).split("\n")
    start = next(i for i, line in enumerate(lines) if "Algorithms & Patterns" in line)
    end = next(i for i in range(start, len(lines)) if not lines[i])
    text = "\n".join(lines[:start] + lines[end + 1 :])

    assert "Algorithms & Patterns" not in _refresh(text)


def test_a_retyped_title_is_not_joined_by_the_generated_one():
    text = RENDER(BEFORE).replace("# 🧩 Ordinary Numbers", "# Repdigits")

    result = _refresh(text, after=_problem(title="Ordinary Numbers (CF 1520B)"))

    assert "# Repdigits" in result
    assert "# 🧩" not in result


# -- properties ----------------------------------------------------------------


def test_a_corrected_property_wins_over_a_new_value():
    text = RENDER(BEFORE).replace("rating: null", "rating: 1100")

    result = _refresh(text)

    assert "rating: 1100" in result
    assert "rating: 800" not in result
    assert 'difficulty: "Trivial"' in result  # not corrected, so it moves on


def test_properties_a_person_added_stay_where_they_are():
    text = RENDER(BEFORE).replace(
        "rating: null", "rating: null\ncssclasses: [wide]\n# redo in June\nmood: ok"
    )

    result = _refresh(text)

    assert "rating: 800\ncssclasses: [wide]\n# redo in June\nmood: ok\n" in result


def test_a_deleted_property_stays_deleted():
    text = RENDER(BEFORE).replace("rating: null\n", "")

    assert "rating:" not in _refresh(text).split("---")[1]


def test_a_remark_behind_a_property_outlives_its_value():
    text = RENDER(BEFORE).replace("rating: null", "rating: null  # not rated yet")

    assert "rating: 800  # not rated yet" in _refresh(text)


def test_text_that_was_never_escaped_is_not_an_edit():
    before = _problem(title='The "Quoted" Problem', tags=["*special", "yes"])
    broken = RENDER(before).replace(r"\"Quoted\"", '"Quoted"')
    broken = broken.replace('  - "*special"\n  - "yes"', "  - *special\n  - yes")
    assert broken != RENDER(before)

    assert _refresh(broken, before, before) == RENDER(before)
    assert _refresh(broken.replace(' Problem"', ' Problem"  # typed'), before, before)
    assert typed_lines(broken, RENDER(before)) == []


def test_a_remark_behind_a_broken_property_outlives_it_too():
    before = _problem(title='The "Quoted" Problem')
    broken = RENDER(before).replace(
        r'"The \"Quoted\" Problem"', '"The "Quoted" Problem"  # check'
    )

    result = _refresh(broken, before, before)

    assert r'title: "The \"Quoted\" Problem"  # check' in result
    assert typed_lines(broken, RENDER(before)) != []


def test_obsidian_reformatting_a_property_is_not_an_edit():
    text = RENDER(BEFORE).replace("rating: null", "rating:")
    text = text.replace("tags:\n  - math", "tags: [math]")

    result = _refresh(text)

    assert "rating: 800" in result
    assert "tags:\n  - math\n  - brute force" in result


def test_a_list_with_a_comment_in_it_is_left_alone():
    text = RENDER(BEFORE).replace("  - math", "  - math\n  # - greedy? not sure")

    assert "# - greedy? not sure" in _refresh(text)


def test_a_note_whose_properties_were_deleted_keeps_working():
    body = RENDER(BEFORE).split("---\n", 2)[2]

    result = _refresh(body)

    assert not result.startswith("---")
    assert "✅ Solved" in result


def test_a_half_edited_note_is_refused_rather_than_guessed_at():
    text = RENDER(BEFORE).replace("---\n\n# 🧩", "\n# 🧩", 1)

    with pytest.raises(NoteError, match="never closed"):
        _refresh(text)


# -- "does this note hold anything of theirs?" --------------------------------


def test_an_untouched_note_holds_nothing_typed():
    assert typed_lines(RENDER(BEFORE), RENDER(BEFORE)) == []


def test_dates_and_submission_facts_are_not_typed_text():
    older = _problem(
        solved=True, attempts=7, created_at="2020-01-01", updated_at="2020-02-02"
    )

    assert typed_lines(RENDER(older), RENDER(BEFORE)) == []


@pytest.mark.parametrize(
    ("old", "new"),
    [
        ("what was the key insight?", "what was the key insight? count lengths"),
        ("❌ Unsolved", "❌ Unsolved!"),
        ("**Attempts:** 1", "**Attempts:** 1 (too many)"),
        ("> - None yet -- nice.", "> - None yet -- nice.\n> - overflow"),
        ("LIST", "LIST"),
        ("rating: null", "rating: 900"),
        ("rating: null", "rating: null  # check"),
        ("rating: null", "rating: null\nmood: good"),
        ("---\n\n# 🧩", "# a comment\n---\n\n# 🧩"),
        ("FROM \"Problems\"", "FROM \"Problems\" AND #redo"),
    ],
)
def test_any_edit_at_all_counts_as_typed(old: str, new: str):
    text = RENDER(BEFORE).replace(old, new, 1)

    assert bool(typed_lines(text, RENDER(BEFORE))) is (old != new)


# -- the rule itself, against random edits ----------------------------------------


def _random_edit(rng: random.Random, lines: list[str], tag: str) -> list[str]:
    """One plausible thing a person might do to a note in an editor."""
    lines = list(lines)
    at = rng.randrange(len(lines) + 1)
    quoted = at < len(lines) and lines[at].startswith(">")
    mine = f"{'> ' if quoted and rng.random() < 0.8 else ''}typed {tag}"
    action = rng.choice(["insert", "replace", "append", "delete", "paste"])
    if action == "insert":
        lines.insert(at, mine)
    elif action == "paste":
        lines[at:at] = [mine, "", f"- typed {tag} too", "```", f"typed({tag})", "```"]
    elif at < len(lines) and lines[at].strip() not in ("", "---", ">"):
        if action == "replace":
            lines[at] = mine
        elif action == "append":
            lines[at] += f" typed {tag}"
        elif "typed" not in lines[at]:
            del lines[at]
    return lines


@pytest.mark.parametrize("seed", range(300))
def test_no_typed_line_is_ever_lost_whatever_was_edited(seed: int):
    rng = random.Random(seed)
    versions = [
        BEFORE,
        AFTER,
        _problem(title="Renamed", algorithms=[], tags=[], rating=2000),
        _problem(patterns=["Two Pointers", "Digits"], mistakes=["Overflow"], url="x"),
    ]
    head, body = RENDER(BEFORE).split("---\n\n# ", 1)
    lines = ("# " + body).split("\n")
    for number in range(rng.randint(1, 8)):
        lines = _random_edit(rng, lines, f"{seed}-{number}")
    text = f"{head}---\n\n" + "\n".join(lines)

    current = BEFORE
    for _ in range(3):
        following = rng.choice(versions)
        text = refresh_note(text, previous=RENDER(current), fresh=RENDER(following))
        current = following

    for line in lines:
        if "typed" in line:
            assert line in text.split("\n")


def _random_property_edit(rng: random.Random, lines: list[str], tag: str) -> list[str]:
    lines = list(lines)
    at = rng.randrange(len(lines))
    action = rng.choice(["remark", "comment", "property", "value", "entry", "delete"])
    if action == "remark":
        lines[at] += f"  # typed {tag}"
    elif action == "comment":
        lines.insert(at, f"# typed {tag}")
    elif action == "property":
        lines.insert(at, f"mood-{tag}: typed {tag}")
    elif action == "value" and ":" in lines[at]:
        lines[at] = f"{lines[at].split(':')[0]}: typed {tag}"
    elif action == "entry":
        lines.insert(at + 1, f"  - typed {tag}")
    elif "typed" not in lines[at]:
        del lines[at]
    return lines


@pytest.mark.parametrize("seed", range(300))
def test_no_typed_property_is_ever_lost_whatever_was_edited(seed: int):
    rng = random.Random(seed)
    odd = _problem(title='a "b" \\ c: d', tags=["*special", "x: y"], algorithms=[])
    versions = [BEFORE, AFTER, odd, _problem(tags=[], url="x", difficulty="Hard")]
    current = rng.choice([BEFORE, odd])
    _, top, body = RENDER(current).split("---\n", 2)
    if rng.random() < 0.5:  # as it was written before text was escaped
        top = top.replace("\\\\", "\\").replace('\\"', '"').replace('"x: y"', "x: y")
    lines = top.rstrip("\n").split("\n")
    for number in range(rng.randint(1, 6)):
        lines = _random_property_edit(rng, lines, f"{seed}-{number}")
    text = "---\n" + "\n".join(lines) + "\n---\n" + body

    for _ in range(3):
        following = rng.choice(versions)
        text = refresh_note(text, previous=RENDER(current), fresh=RENDER(following))
        current = following

    kept = text.split("\n---\n")[0]
    for line in lines:
        for typed in re.findall(r"typed \d+-\d+", line):
            assert typed in kept


# -- Handbook.refresh: the same, on disk ------------------------------------------


def test_refresh_leaves_the_file_alone_when_nothing_changed(
    hb: Handbook, vault_root: Path
):
    path = hb.store(BEFORE)
    path.write_text(path.read_text() + "\nmine\n")
    before = path.stat().st_mtime_ns, path.read_text()

    assert hb.refresh(BEFORE, previous=BEFORE) == path
    assert (path.stat().st_mtime_ns, path.read_text()) == before


def test_refresh_renames_the_file_along_with_a_new_title(
    hb: Handbook, vault_root: Path
):
    contest = Contest(id="c", title="1520", platform="Codeforces")
    old_path = hb.store(contest)
    old_path.write_text(
        old_path.read_text().replace("How did it go?", "Went well. How did it go?")
    )
    named = contest.model_copy(update={"title": "Codeforces Round 719 (Div. 3)"})

    path = hb.refresh(named, previous=contest)

    assert path == vault_root / "Contests" / "codeforces-round-719-div-3.md"
    assert not old_path.exists()
    assert "Went well. How did it go?" in path.read_text()
    assert "# 🏆 Codeforces Round 719 (Div. 3)" in path.read_text()
    assert hb.note_path("c") == path


def test_refresh_keeps_a_file_name_somebody_chose(hb: Handbook, vault_root: Path):
    path = hb.store(BEFORE)
    chosen = path.with_name("Repdigits.md")
    path.rename(chosen)
    hb.follow({BEFORE.id: read_note(chosen, vault_root)})

    refreshed = hb.refresh(
        BEFORE.model_copy(update={"title": "New Title"}), previous=BEFORE
    )

    assert refreshed == chosen
    assert [p.name for p in chosen.parent.iterdir()] == ["Repdigits.md"]


def test_refresh_follows_a_note_that_was_moved_to_a_subfolder(
    hb: Handbook, vault_root: Path
):
    path = hb.store(BEFORE)
    moved = path.parent / "Div 3" / path.name
    moved.parent.mkdir()
    path.rename(moved)
    hb.follow({BEFORE.id: read_note(moved, vault_root)})

    assert hb.refresh(AFTER, previous=BEFORE) == moved
    assert "✅ Solved" in moved.read_text()
    assert not path.exists()


def test_refresh_never_takes_over_another_note(hb: Handbook, vault_root: Path):
    hb.store(BEFORE)
    taken = vault_root / "Problems" / "taken.md"
    taken.write_text("somebody's own note")

    with pytest.raises(DuplicateItemError):
        hb.refresh(BEFORE.model_copy(update={"title": "Taken"}), previous=BEFORE)

    assert taken.read_text() == "somebody's own note"


def test_refresh_does_not_bring_back_a_deleted_note(hb: Handbook):
    hb.store(BEFORE).unlink()

    assert hb.refresh(AFTER, previous=BEFORE) is None


def test_refresh_keeps_windows_line_endings_and_permissions(hb: Handbook):
    path = hb.store(BEFORE)
    path.write_bytes(path.read_bytes().replace(b"\n", b"\r\n"))
    path.chmod(0o644)

    hb.refresh(AFTER, previous=BEFORE)

    raw = path.read_bytes()
    assert raw.count(b"\r\n") == raw.count(b"\n")
    assert path.stat().st_mode & 0o777 == 0o644


def test_a_note_set_aside_can_still_be_found(hb: Handbook, vault_root: Path):
    aside = hb.set_aside(hb.store(BEFORE))

    assert aside == vault_root / ".handbook/removed/Problems/ordinary-numbers.md"
    assert aside.exists()
    assert hb.set_aside(hb.store(BEFORE)).name == "ordinary-numbers-2.md"
