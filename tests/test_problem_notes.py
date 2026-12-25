"""Tests for handbook.sync.problems: how a problem's note keeps up with
Codeforces, and how a note that already exists is found again."""

from __future__ import annotations

import json
import re
import shutil
from pathlib import Path

import pytest

from handbook.notes import read_note
from handbook.sync.pipeline import run_rebuild, run_sync
from handbook.sync.problems import problem_key_of
from handbook.sync.state import SyncState

APPROACH = "Write your approach here -- what was the key insight?"


@pytest.fixture
def sync(vault_root: Path, codeforces):
    def _sync(submissions: list[dict], **kwargs):
        client = codeforces(submissions)
        return run_sync("someone", vault_root=vault_root, client=client, **kwargs)

    return _sync


def _note(vault_root: Path, name: str = "sample-problem.md") -> Path:
    return vault_root / "Problems" / name


def _type_into(path: Path, old: str, new: str) -> None:
    text = path.read_text(encoding="utf-8")
    assert old in text
    path.write_text(text.replace(old, new, 1), encoding="utf-8")


# -- facts that arrive later -------------------------------------------------


def test_a_rating_and_tags_assigned_after_the_round_reach_the_note(
    vault_root: Path, sync, cf_submission_payload
):
    """Straight after a round, a problem has neither. Codeforces adds both
    later, and the note used to stay without them for good."""
    sync([cf_submission_payload(id=1, rating=None, tags=())])
    _type_into(_note(vault_root), APPROACH, "Sort first.")

    report = sync([cf_submission_payload(id=1, rating=1700, tags=("greedy",))])

    text = _note(vault_root).read_text()
    assert "rating: 1700" in text
    assert "**Rating:** 1700" in text
    assert "> - **Greedy**" in text
    assert "Sort first." in text
    assert [p.title for p in report.updated] == ["Sample Problem"]


def test_they_reach_the_revision_note_too(
    vault_root: Path, sync, cf_submission_payload, type_into
):
    """What it says under Recognition is just that: the tags and the rating.
    Synced on the day of the round, it used to stay a dash for good."""
    sync([cf_submission_payload(id=1, rating=None, tags=())])
    revision_note = vault_root / "Revision Notes" / "sample-problem.md"
    assert "> [!question]+ Recognition\n> —\n" in revision_note.read_text()
    type_into("Revision Notes/sample-problem.md", "Describe the core", "Sort. Then")
    footer = revision_note.read_text().rsplit("---", 1)[1]
    rated = cf_submission_payload(id=1, rating=1700, tags=("greedy",))

    sync([rated])

    text = revision_note.read_text()
    assert "> **Rating:** 1700  ·  **Source:** Contest\n> **Tags:** greedy\n" in text
    assert "> Tags: greedy — Rating 1700\n" in text and "—\n>" not in text
    assert "Sort. Then idea in 1-2 lines." in text
    assert text.endswith(footer)
    before = revision_note.stat().st_mtime_ns
    sync([rated])
    assert revision_note.stat().st_mtime_ns == before


def test_a_damaged_record_costs_a_revision_note_its_updates_and_nothing_else(
    vault_root: Path, sync, cf_submission_payload
):
    sync([cf_submission_payload(id=1, rating=None)])
    (record,) = (vault_root / ".handbook/sync/revision_notes").iterdir()
    record.write_text("<<<<<<< HEAD\n")
    revision_note = vault_root / "Revision Notes" / "sample-problem.md"
    before = revision_note.read_text()

    sync([cf_submission_payload(id=1, rating=1700)])

    assert revision_note.read_text() == before
    assert "rating: 1700" in _note(vault_root).read_text()


@pytest.mark.parametrize("chosen_name", ["Greedy one.md", None])
def test_a_revision_note_that_was_renamed_or_deleted_is_not_written_again(
    vault_root: Path, sync, cf_submission_payload, chosen_name: str | None
):
    sync([cf_submission_payload(id=1, rating=None)])
    folder = vault_root / "Revision Notes"
    revision_note = folder / "sample-problem.md"
    if chosen_name:
        revision_note.rename(folder / chosen_name)
    else:
        revision_note.unlink()

    sync([cf_submission_payload(id=1, rating=1700)])

    assert [p.name for p in folder.iterdir()] == ([chosen_name] if chosen_name else [])


def test_a_corrected_rating_is_not_corrected_back(
    vault_root: Path, sync, cf_submission_payload
):
    sync([cf_submission_payload(id=1, rating=None)])
    _type_into(_note(vault_root), "rating: null", "rating: 1500")

    sync([cf_submission_payload(id=1, rating=1700)])
    sync([cf_submission_payload(id=1, rating=1800)])

    assert "rating: 1500" in _note(vault_root).read_text()


def test_codeforces_forgetting_a_rating_is_not_news(
    vault_root: Path, sync, cf_submission_payload
):
    sync([cf_submission_payload(id=1, rating=1700, tags=("greedy",))])

    report = sync([cf_submission_payload(id=1, rating=None, tags=())])

    assert "rating: 1700" in _note(vault_root).read_text()
    assert report.updated == []


def test_solving_a_problem_at_last_updates_its_note_and_adds_a_revision_note(
    vault_root: Path, sync, cf_submission_payload
):
    failed = cf_submission_payload(
        id=1, verdict="WRONG_ANSWER", creation_time=1_700_000_000
    )
    solved = cf_submission_payload(
        id=2, creation_time=1_700_100_000, participant_type="PRACTICE"
    )
    first = sync([failed])
    assert first.imported == []
    assert "❌ Unsolved" in _note(vault_root).read_text()

    report = sync([failed, solved])

    text = _note(vault_root).read_text()
    assert "✅ Solved  ·  **Attempts:** 2" in text
    assert "solved: true" in text
    assert 'source: "Practice"' in text
    assert [s.item.title for s in report.imported] == ["Sample Problem"]
    assert (vault_root / "Revision Notes" / "sample-problem.md").exists()
    assert len(list((vault_root / "Problems").iterdir())) == 1


@pytest.mark.parametrize("not_yet", [None, "TESTING"])
def test_a_verdict_that_was_not_in_yet_is_picked_up_later(
    vault_root: Path, sync, cf_submission_payload, not_yet: str | None
):
    """Same submission, same id: it was still being judged the first time."""
    sync([cf_submission_payload(id=1, verdict=not_yet)])
    assert "❌ Unsolved" in _note(vault_root).read_text()

    report = sync([cf_submission_payload(id=1)])

    assert "✅ Solved  ·  **Attempts:** 1" in _note(vault_root).read_text()
    assert [s.item.title for s in report.imported] == ["Sample Problem"]
    assert (report.newly_accepted, report.already_known) == (1, 0)
    assert sync([cf_submission_payload(id=1)]).newly_accepted == 0


def test_a_solution_that_fails_the_system_tests_is_not_solved_any_more(
    vault_root: Path, sync, cf_submission_payload, type_into
):
    """During a round, "OK" only means the pretests."""
    sync([cf_submission_payload(id=1)])
    revision_note = "Revision Notes/sample-problem.md"
    type_into(revision_note, "Describe the core idea in 1-2 lines.", "Sort first.")

    report = sync([cf_submission_payload(id=1, verdict="WRONG_ANSWER")])

    text = _note(vault_root).read_text()
    assert "❌ Unsolved  ·  **Attempts:** 1" in text
    assert "solved: false" in text
    assert [p.title for p in report.updated] == ["Sample Problem"]
    assert "Sort first." in (vault_root / revision_note).read_text()


def test_a_state_that_only_knew_submission_ids_learns_the_rest(
    vault_root: Path, sync, cf_submission_payload
):
    """Early versions kept no more than the ids. That used to end in a
    ``KeyError``, or in counting nothing but the newest attempts."""
    submissions = [
        cf_submission_payload(id=1, verdict="WRONG_ANSWER", creation_time=10**9),
        cf_submission_payload(id=2, creation_time=10**9 + 60),
    ]
    sync(submissions)
    path = vault_root / ".handbook" / "sync" / "state.json"
    state = json.loads(path.read_text())
    del state["submissions"]
    for item in state["items"].values():
        del item["submissions"]
    path.write_text(json.dumps(state))
    before = _note(vault_root).read_text()

    report = sync(submissions)

    assert len(SyncState(vault_root).all_submissions()) == 2
    assert _note(vault_root).read_text() == before
    assert (report.imported, report.newly_accepted) == ([], 0)


def test_moments_without_a_time_zone_can_be_put_in_order_with_the_others(
    vault_root: Path, sync, cf_submission_payload
):
    """Early versions saved them like that, and mixing the two failed."""
    first = cf_submission_payload(id=1)
    sync([first])
    log = vault_root / ".handbook" / "evolution" / "events.jsonl"
    for path in (vault_root / ".handbook" / "materialize" / "state.json", log):
        text = path.read_text()
        path.write_text(re.sub(r'(T\d\d:\d\d:\d\d(?:\.\d+)?)Z"', r'\1"', text))
        assert path.read_text() != text

    sync([first, cf_submission_payload(id=2, index="B", name="Other")])

    assert run_rebuild("someone", vault_root=vault_root).deterministic


def test_solving_it_again_does_not_change_how_it_was_first_solved(
    vault_root: Path, sync, cf_submission_payload
):
    in_the_round = cf_submission_payload(id=1, relative_time=600)
    years_later = cf_submission_payload(
        id=2,
        creation_time=1_790_000_000,
        participant_type="PRACTICE",
        relative_time=2**31 - 1,
    )
    sync([in_the_round])

    sync([in_the_round, years_later], count=1)  # only the newest is fetched

    text = _note(vault_root).read_text()
    assert 'source: "Contest"' in text
    assert "**Attempts:** 2  ·  **Time spent:** 10m" in text
    revision_note = vault_root / "Revision Notes" / "sample-problem.md"
    assert "**Solved:** Nov 14, 2023" in revision_note.read_text()


@pytest.mark.parametrize(
    "where",
    [
        "handbook.sync.problems.ProblemNotes._clear_leftovers",
        "handbook.sync.pipeline._derive",
    ],
)
def test_a_sync_that_breaks_off_halfway_does_not_confuse_the_next_one(
    vault_root: Path, sync, cf_submission_payload, monkeypatch, where: str
):
    """The note is written by then, and what it was written from has to be on
    record. Otherwise the new rating looks like one that was typed."""

    def _break_off(*_):
        raise KeyboardInterrupt

    sync([cf_submission_payload(id=1, rating=None)])
    with monkeypatch.context() as patched, pytest.raises(KeyboardInterrupt):
        patched.setattr(where, _break_off)
        sync([cf_submission_payload(id=1, rating=800)])
    assert "rating: 800" in _note(vault_root).read_text()

    sync([cf_submission_payload(id=1, rating=900)])

    text = _note(vault_root).read_text()
    assert re.findall(r"rating:.*|\*\*Rating:\*\* \S+", text) == [
        "rating: 900",
        "**Rating:** 900",
    ]


def test_a_sync_with_nothing_new_does_not_touch_a_single_note(
    vault_root: Path, sync, cf_submission_payload
):
    submissions = [cf_submission_payload(id=1), cf_submission_payload(id=2, index="B")]
    sync(submissions)
    before = {p: p.stat().st_mtime_ns for p in vault_root.rglob("*.md")}

    sync(submissions)

    assert {p: p.stat().st_mtime_ns for p in vault_root.rglob("*.md")} == before


# -- two problems, one title ----------------------------------------------------


def test_two_problems_with_the_same_title_keep_their_own_notes(
    vault_root: Path, sync, cf_submission_payload
):
    submissions = [
        cf_submission_payload(id=1, contest_id=1, name="Sum", rating=None),
        cf_submission_payload(
            id=2, contest_id=2, name="Sum", rating=None, creation_time=1_700_000_001
        ),
    ]
    sync(submissions)
    names = {p.name for p in (vault_root / "Problems").iterdir()}
    assert names == {"sum.md", "sum-cf-2a.md"}

    for submission in submissions:
        submission["problem"]["rating"] = 900
    sync(submissions)

    assert {p.name for p in (vault_root / "Problems").iterdir()} == names
    assert all("rating: 900" in _note(vault_root, name).read_text() for name in names)


def test_a_title_that_is_only_symbols_still_gets_a_note(
    vault_root: Path, sync, cf_submission_payload
):
    report = sync([cf_submission_payload(id=1, name="<<<")])

    assert report.warnings == []
    assert [p.name for p in (vault_root / "Problems").iterdir()] == ["cf-1000a.md"]


def test_running_out_of_free_names_costs_the_note_not_the_sync(
    vault_root: Path, sync, cf_submission_payload
):
    folder = vault_root / "Problems"
    folder.mkdir(parents=True)
    for name in ("sum.md", "sum-cf-1000a.md"):
        (folder / name).write_text("platform: none of your business")

    report = sync([cf_submission_payload(id=1, name="Sum")])

    assert report.total_known_problems == 1
    assert len(report.warnings) == 1 and "Sum" in report.warnings[0]
    assert {p.read_text() for p in folder.iterdir()} == {
        "platform: none of your business"
    }


# -- finding a note that's already there ----------------------------------------


def test_a_half_edited_note_is_found_again_and_caught_up_once_it_is_whole(
    vault_root: Path, sync, cf_submission_payload
):
    sync([cf_submission_payload(id=1, rating=None)])
    _type_into(_note(vault_root), "---\n\n# ", "\n# ")
    half_edited = _note(vault_root).read_text()
    shutil.rmtree(vault_root / ".handbook")

    report = sync([cf_submission_payload(id=1, rating=1700)])

    assert _note(vault_root).read_text() == half_edited
    assert report.total_known_problems == 1
    assert len(report.warnings) == 1

    _note(vault_root).write_text(half_edited.replace("\n# ", "---\n\n# ", 1))
    sync([cf_submission_payload(id=1, rating=1700)])
    assert "rating: 1700" in _note(vault_root).read_text()


def test_losing_the_bookkeeping_costs_nothing(
    vault_root: Path, sync, cf_submission_payload
):
    """``.handbook`` is easy to lose: a fresh clone, a sync service that
    skips dotfiles. The notes themselves are all still there, so the next
    sync has to find them again instead of writing over them."""
    submissions = [
        cf_submission_payload(id=1, name="Sum", rating=None),
        cf_submission_payload(id=2, name="Max", index="B"),
    ]
    sync(submissions)
    _type_into(_note(vault_root, "sum.md"), APPROACH, "Prefix sums.")
    _type_into(_note(vault_root, "max.md"), "rating: 1200", "rating: 1000")
    revision = vault_root / "Revision Notes" / "sum.md"
    _type_into(revision, "Describe the core idea in 1-2 lines.", "Prefix sums!")
    before = {p: p.read_text() for p in vault_root.rglob("*.md")}
    ids = [p.id for p in SyncState(vault_root).known_items()]
    shutil.rmtree(vault_root / ".handbook")

    sync(submissions)

    assert {p: p.read_text() for p in vault_root.rglob("*.md")} == before
    assert [p.id for p in SyncState(vault_root).known_items()] == ids


def test_a_note_that_only_its_id_still_ties_to_the_problem_is_found_too(
    vault_root: Path, sync, cf_submission_payload
):
    """The bookkeeping is gone *and* somebody tidied away the properties
    that say which problem it is. Its derived id still says so."""
    sync([cf_submission_payload(id=1)])
    _type_into(_note(vault_root), APPROACH, "Sort first.")
    text = _note(vault_root).read_text()
    for name in ("platform", "contest", "index", "contest_id", "url"):
        text = re.sub(rf"^{name}: .*\n", "", text, count=1, flags=re.MULTILINE)
    _note(vault_root).write_text(text)
    shutil.rmtree(vault_root / ".handbook")

    report = sync([cf_submission_payload(id=1)])

    assert _note(vault_root).read_text() == text
    assert report.total_known_problems == 1


def test_blanks_in_a_note_found_again_are_filled_in(
    vault_root: Path, sync, cf_submission_payload
):
    sync([cf_submission_payload(id=1, rating=None, tags=())])
    _type_into(_note(vault_root), APPROACH, "Sort first.")
    shutil.rmtree(vault_root / ".handbook")

    sync([cf_submission_payload(id=1, rating=1700, tags=("greedy",))])

    text = _note(vault_root).read_text()
    assert "rating: 1700" in text
    assert "> - **Greedy**" in text
    assert "Sort first." in text


def test_a_renamed_or_moved_note_is_still_the_problems_note(
    vault_root: Path, sync, cf_submission_payload
):
    sync([cf_submission_payload(id=1, rating=None)])
    moved = vault_root / "Problems" / "Div 2" / "Sorting practice.md"
    moved.parent.mkdir()
    _note(vault_root).rename(moved)

    sync([cf_submission_payload(id=1, rating=1700)])

    assert "rating: 1700" in moved.read_text()
    assert list((vault_root / "Problems").rglob("*.md")) == [moved]


@pytest.mark.parametrize("run", ["sync", "rebuild"])
def test_a_renamed_note_without_its_id_is_still_the_problems_note(
    vault_root: Path, sync, cf_submission_payload, run: str
):
    """A rebuild used to write a second one."""
    sync([cf_submission_payload(id=1, rating=None)])
    note = _note(vault_root)
    _type_into(note, APPROACH, "Sort first.")
    note.write_text(re.sub(r"^id: .*\n", "", note.read_text(), flags=re.MULTILINE))
    renamed = note.rename(note.with_name("Sorting practice.md"))
    before = renamed.read_text()

    if run == "rebuild":
        assert run_rebuild("someone", vault_root=vault_root).restored == []
        assert renamed.read_text() == before
    sync([cf_submission_payload(id=1, rating=1700)])

    assert list((vault_root / "Problems").iterdir()) == [renamed]
    assert "rating: 1700" in renamed.read_text()
    assert "Sort first." in renamed.read_text()


def test_two_notes_that_trade_names_keep_their_own_facts(
    vault_root: Path, sync, cf_submission_payload
):
    def _submissions(*ratings):
        return [
            cf_submission_payload(id=1, name="Sum", index="A", rating=ratings[0]),
            cf_submission_payload(id=2, name="Max", index="B", rating=ratings[1]),
        ]

    sync(_submissions(None, None))
    one, other = _note(vault_root, "sum.md"), _note(vault_root, "max.md")
    aside = one.rename(vault_root / "aside")
    other.rename(one)
    aside.rename(other)

    sync(_submissions(800, 2400))

    assert 'title: "Max"' in one.read_text() and "rating: 2400" in one.read_text()
    assert 'title: "Sum"' in other.read_text() and "rating: 800" in other.read_text()


def test_a_note_copied_from_another_one_does_not_merge_two_problems(
    vault_root: Path, sync, cf_submission_payload
):
    """Duplicating a note is a natural way to start the next one -- and it
    copies the first one's id along."""
    first = cf_submission_payload(id=1, name="Sum")
    sync([first])
    copy = _note(vault_root, "Max by hand.md")
    text = _note(vault_root, "sum.md").read_text()
    copy.write_text(
        text.replace('index: "A"', 'index: "B"').replace("/problem/A", "/problem/B")
    )

    sync([first, cf_submission_payload(id=2, name="Max", index="B")])

    ids = [p.id for p in SyncState(vault_root).known_items()]
    assert len(set(ids)) == 2
    assert {p.name for p in (vault_root / "Problems").iterdir()} == {
        "sum.md",
        "Max by hand.md",
    }


@pytest.mark.parametrize(
    ("title", "item_id"),
    [("Sum", "../../../../outside"), ("?!", "../../../outside")],
    ids=["what a revision note is written from", "a page for a title of symbols"],
)
def test_an_id_that_looks_like_a_path_stays_in_the_vault(
    vault_root: Path, sync, cf_submission_payload, title: str, item_id: str
):
    """Both are called by the id, and both used to end up next to the vault."""
    note = _note(vault_root, "by hand.md")
    note.parent.mkdir(parents=True)
    note.write_text(
        f"---\nid: {item_id}\n"
        "url: https://codeforces.com/contest/1000/problem/A\n---\nmine\n"
    )

    sync([cf_submission_payload(id=1, name=title)])

    assert [p.name for p in vault_root.parent.iterdir()] == ["vault"]
    assert (vault_root / ".handbook/sync/revision_notes/outside.json").exists()
    assert note.read_text().endswith("mine\n")


def test_a_note_that_cannot_be_updated_is_left_alone_and_named(
    vault_root: Path, sync, cf_submission_payload
):
    sync([cf_submission_payload(id=1, rating=None)])
    _type_into(_note(vault_root), "---\n\n# ", "\n# ")  # half-edited
    before = _note(vault_root).read_text()

    report = sync([cf_submission_payload(id=1, rating=1700)])

    assert _note(vault_root).read_text() == before
    assert len(report.warnings) == 1
    assert report.warnings[0].startswith("Problems/sample-problem.md ")

    # Once it's fixed, the next sync catches up.
    _note(vault_root).write_text(before.replace("\n# ", "---\n\n# ", 1))
    assert sync([cf_submission_payload(id=1, rating=1700)]).warnings == []
    assert "rating: 1700" in _note(vault_root).read_text()


@pytest.mark.parametrize(
    ("properties", "key"),
    [
        ('contest_id: "1520"\nindex: F1', "1520F1"),
        ("url: https://codeforces.com/contest/1520/problem/F1", "1520F1"),
        ("url: https://codeforces.com/problemset/problem/4/A", "4A"),
        ("url: https://codeforces.com/gym/102700/problem/B", "102700B"),
        ("contest: acmsguru\nindex: 101", "acmsguru-101"),
        ('title: Problem 1520F1\ncontest_id: "1520"\nindex: A', "1520F1"),
        ("title: Problem acmsguru-101\ncontest: gym\nindex: A", "acmsguru-101"),
        ("title: Problem A\ncontest: Final 2020\nindex: A", "Final 2020-A"),
        ('platform: AtCoder\ncontest_id: "300"\nindex: A', None),
        ("title: Watermelon", None),
    ],
)
def test_problem_key_of_reads_a_notes_properties(
    tmp_path: Path, properties: str, key: str | None
):
    path = tmp_path / "note.md"
    path.write_text(f"---\n{properties}\n---\n")

    assert problem_key_of(read_note(path, tmp_path)) == key
