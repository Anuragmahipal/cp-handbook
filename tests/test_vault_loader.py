"""Tests for handbook.sync.vault: what somebody writes in Obsidian reaches
the notebook, the graph and everything else that reads the vault."""

from __future__ import annotations

import re
import shutil
from html import unescape
from pathlib import Path

import pytest

from handbook.materialize import MaterializeState
from handbook.materialize.engine import without_provenance
from handbook.models import KnowledgeItem
from handbook.sync.pipeline import load_current_graph, run_rebuild, run_sync
from handbook.sync.state import SyncState
from handbook.sync.vault import load_vault

NUMBERS = "Problems/ordinary-numbers.md"
APPROACH = "Write your approach here -- what was the key insight?"
NO_MISTAKES = "- None yet -- nice."
NO_PATTERNS = "**Patterns:**\n> - None recorded yet."


@pytest.fixture
def submissions(cf_submission_payload) -> list[dict]:
    round_719 = {"contest_id": 1520, "creation_time": 1_620_226_000}
    return [
        cf_submission_payload(
            id=1, index="B", name="Ordinary Numbers", tags=("math",), **round_719
        ),
        cf_submission_payload(
            id=2, index="D", name="Same Differences", tags=("hashing",), **round_719
        ),
    ]


@pytest.fixture
def sync(vault_root: Path, codeforces, submissions):
    def _sync():
        client = codeforces(submissions)
        return run_sync("someone", vault_root=vault_root, client=client)

    return _sync


@pytest.fixture
def page(vault_root: Path):
    """The words on one notebook page, without the timeline next to it."""

    def _page(name: str) -> str:
        html = (vault_root / "Notebook" / f"{name}.html").read_text("utf-8")
        body = html.split('<div class="site-main">')[1]
        return unescape(re.sub(r"<[^>]+>", " ", body))

    return _page


def _card(vault_root: Path, label: str) -> int:
    """One of the numbers at the top of the dashboard."""
    dashboard = (vault_root / "Notebook" / "index.html").read_text("utf-8")
    card = rf'stat-value">(\d+)</div><div class="site-stat-label">{label}<'
    return int(re.search(card, dashboard)[1])


def _item(vault_root: Path, title: str):
    return next(i for i in load_vault(vault_root).items if i.title == title)


# -- hand-written sections ---------------------------------------------------------

ORDINARY = "Problems/ordinary-numbers"
SECTIONS = [
    (NUMBERS, APPROACH, ORDINARY, "Approach"),
    *(
        ("Revision Notes/ordinary-numbers.md", prompt, ORDINARY, heading)
        for prompt, heading in (
            ("Describe the core idea in 1-2 lines.", "Core Idea"),
            ("State the time/space complexity.", "Complexity"),
            ("What was the one insight that unlocked this?", "Key Observation"),
            (
                "Any fiddly implementation detail worth remembering?",
                "Implementation Trick",
            ),
        )
    ),
    *(
        ("Algorithms/math.md", prompt, "Algorithms/math", heading)
        for prompt, heading in (
            ("Explain the core idea in your own words.", "Intuition"),
            (
                "Notes on implementing it -- gotchas, invariants, template code.",
                "Implementation",
            ),
            ("_None recorded yet._", "Pitfalls"),
            ("**Time:** `?`", "Complexity"),
            ("add the real intuition", "Notes"),
        )
    ),
    (
        "Patterns/digit-counting.md",
        "Describe the pattern and when it applies.",
        "Patterns/digit-counting",
        "Intuition",
    ),
    (
        "Patterns/digit-counting.md",
        "_None recorded yet._",
        "Patterns/digit-counting",
        "Recognition Cues",
    ),
    (
        "Mistakes/overflow.md",
        "Describe the mistake -- what went wrong and why.",
        "Mistakes/overflow",
        "Root Cause",
    ),
    (
        "Mistakes/overflow.md",
        "How will you avoid this next time?",
        "Mistakes/overflow",
        "Prevention",
    ),
    ("Contests/1520.md", "add the real intuition", "Contests/1520", "Reflection"),
    ("Contests/1520.md", "_None recorded yet._", "Contests/1520", "Takeaways"),
]


@pytest.mark.parametrize("note, prompt, page_name, heading", SECTIONS)
def test_what_is_typed_in_a_section_reaches_the_notebook(
    sync, type_into, page, note: str, prompt: str, page_name: str, heading: str
):
    """Confirmed on 83061fd: text typed between the markers survived a sync
    and never showed up anywhere."""
    sync()
    type_into(NUMBERS, NO_MISTAKES, "- Overflow")
    type_into(NUMBERS, NO_PATTERNS, "**Patterns:**\n> - Digit counting")
    sync()
    typed = "**Time:** `typed by hand`" if "Time" in prompt else "typed *by* hand"
    type_into(note, prompt, typed)

    sync()

    text = " ".join(page(page_name).split())
    assert re.search(rf"{heading}\b.*typed by hand", text)


def test_text_outside_every_section_reaches_the_notebook(sync, type_into, page):
    sync()
    type_into(NUMBERS, "\n## Follow-up\n\nTry it with *digit DP*.\n")

    sync()

    text = " ".join(page(ORDINARY).split())
    assert "Notes Follow-up Try it with digit DP ." in text


def test_formatting_and_links_work_in_the_notebook(sync, type_into, vault_root: Path):
    sync()
    type_into(
        NUMBERS,
        APPROACH,
        "Like [[Same Differences]], but **shorter**; see https://codeforces.com/x.\n"
        "> ```cpp\n> int a < b;\n> ```",
    )

    sync()

    html = (vault_root / "Notebook" / f"{ORDINARY}.html").read_text("utf-8")
    assert '<a class="lir-link" href="../Problems/same-differences.html">' in html
    assert "<strong>shorter</strong>" in html
    assert 'href="https://codeforces.com/x"' in html
    assert '<span class="tok-kw">int</span> a &lt; b;' in html


def test_the_line_materialization_leaves_behind_is_not_shown(sync, type_into, page):
    """It asks somebody to fill the note in. It isn't about the subject."""
    sync()
    type_into(NUMBERS, NO_MISTAKES, "- Overflow")
    sync()

    assert "Auto-materialized" not in page("Mistakes/overflow")
    assert "recorded 1 time" in page("Mistakes/overflow")
    assert "Auto-materialized" not in page("Contests/1520")


# -- properties --------------------------------------------------------------------


@pytest.mark.parametrize(
    "old, new, field, value",
    [
        ("rating: 1200", "rating: 1000", "rating", 1000),
        ("rating: 1200", "rating:", "rating", None),
        ("tags:\n  - math", "tags: [math, digits]", "tags", ["math", "digits"]),
        ("tags:\n  - math", 'tags:\n  - "#digits"', "tags", ["digits"]),
        ("aliases: []", "aliases: [Repdigits]", "aliases", ["Repdigits"]),
        ('difficulty: "Easy"', "difficulty: hard", "difficulty", "Hard"),
        ('status: "Active"', "status: mastered", "status", "Mastered"),
        ('contest: "1520"', "contest: 719", "contest", "719"),
        ("rating: 1200", "rating: 1200\nReferences: [a, b]", "references", ["a", "b"]),
        ("rating: 1200", "rating: 1200\npatterns: [Digits]", "patterns", ["Digits"]),
    ],
)
def test_a_corrected_property_wins(
    sync, type_into, vault_root: Path, old: str, new: str, field: str, value: object
):
    sync()
    type_into(NUMBERS, old, new)

    sync()

    found = getattr(_item(vault_root, "Ordinary Numbers"), field)
    if field == "patterns":
        found = [relation.target for relation in found]
    assert found == value


def test_facts_about_submissions_are_not_open_to_correction(
    sync, type_into, vault_root: Path
):
    sync()
    before = _item(vault_root, "Ordinary Numbers")
    type_into(NUMBERS, "solved: true", "solved: false\nattempts: 9")
    type_into(NUMBERS, "solved: false", "solved: false\nsolved_at: 2020-01-01")
    type_into(NUMBERS, 'created: "2', 'created: "1')

    sync()

    after = _item(vault_root, "Ordinary Numbers")
    for name in ("solved", "attempts", "solved_at", "created_at", "updated_at"):
        assert getattr(after, name) == getattr(before, name)


def test_what_the_handbook_keeps_for_itself_cannot_be_typed(
    sync, type_into, vault_root: Path
):
    sync()
    before = {title: _item(vault_root, title) for title in ("Ordinary Numbers", "Math")}
    for note in (NUMBERS, "Algorithms/math.md"):
        type_into(note, "aliases: []", "submissions: []\ncreated_at: 2001-01-01")

    vault = load_vault(vault_root)

    assert vault.warnings == []
    after = {item.title: item for item in vault.items}
    assert after["Math"].created_at == before["Math"].created_at
    numbers = after["Ordinary Numbers"]
    assert numbers.submissions == before["Ordinary Numbers"].submissions != []


@pytest.mark.parametrize(
    "old, new",
    [
        ('title: "Ordinary Numbers"', "title: Repdigits: the Return"),
        ("# 🧩 Ordinary Numbers", "# Repdigits: the Return"),
    ],
)
def test_a_new_title_moves_the_page_and_the_old_name_still_leads_there(
    sync, type_into, vault_root: Path, old: str, new: str
):
    sync()
    other = "Problems/same-differences.md"
    type_into(other, APPROACH, "Not like [[Ordinary Numbers]].")
    type_into(NUMBERS, old, new)

    sync()

    pages = vault_root / "Notebook" / "Problems"
    assert {p.name for p in pages.iterdir()} == {
        "repdigits-the-return.html",
        "same-differences.html",
    }
    assert 'href="../Problems/repdigits-the-return.html"' in (
        pages / "same-differences.html"
    ).read_text("utf-8")
    assert (vault_root / NUMBERS).exists()  # what the file is called is up to them


def test_a_renamed_file_can_be_linked_to_by_its_new_name(
    sync, type_into, vault_root: Path
):
    sync()
    path = vault_root / NUMBERS
    path.rename(path.with_name("Repdigits.md"))
    type_into("Problems/same-differences.md", APPROACH, "Not like [[Repdigits]].")

    sync()

    graph = load_current_graph(vault_root)
    linked = [node.title for _, node in graph.related("Same Differences")]
    assert "Ordinary Numbers" in linked
    assert sorted(p.name for p in path.parent.iterdir()) == [
        "Repdigits.md",
        "same-differences.md",
    ]


# -- links to other items ----------------------------------------------------------


def test_a_mistake_typed_into_a_problem_becomes_a_note_with_a_page(
    sync, type_into, vault_root: Path, page
):
    sync()
    for problem in (NUMBERS, "Problems/same-differences.md"):
        type_into(problem, NO_MISTAKES, "- Overflow — needs `long long`")

    sync()

    assert (vault_root / "Mistakes" / "overflow.md").exists()
    assert "Ordinary Numbers" in page("Mistakes/overflow")
    assert "Overflow (2×)" in page("index")
    assert "(needs long long )" in " ".join(page(ORDINARY).split())


def test_a_whole_sentence_in_a_list_does_not_become_a_note(
    sync, type_into, vault_root: Path, page
):
    sentence = (
        "I should have seen from the constraints that trying every length and "
        "every digit is already fast enough here"
    )
    sync()
    type_into(NUMBERS, NO_MISTAKES, f"- {sentence}")

    sync()

    assert not (vault_root / "Mistakes").exists()
    assert sentence in page(ORDINARY)


@pytest.mark.parametrize(
    "sentence",
    [
        "忘记考虑边界情况导致数组越界应该先检查输入的大小再决定循环的范围以后要注意",
        "यह नहीं देखा कि उत्तर एक सामान्य पूर्णांक में नहीं आता इसलिए ओवरफ्लो हुआ",
    ],
)
def test_nor_does_one_in_another_script(
    sync, type_into, vault_root: Path, page, sentence: str
):
    """Fewer letters say as much there. The file such a "name" would get was
    longer than a file system allows, and every sync failed because of it."""
    sync()
    type_into(NUMBERS, NO_MISTAKES, f"- {sentence}")

    sync()

    assert not (vault_root / "Mistakes").exists()
    assert sentence in page(ORDINARY)


def test_a_link_to_a_note_with_a_long_name_is_still_a_link(
    sync, type_into, vault_root: Path
):
    name = "数" * 60
    sync()
    (vault_root / "Mistakes").mkdir()
    (vault_root / "Mistakes" / f"{name}.md").write_text("mine\n", "utf-8")
    type_into(NUMBERS, NO_MISTAKES, f"- [[{name}]]")

    sync()

    (mistake,) = _item(vault_root, "Ordinary Numbers").mistakes
    assert mistake.target == name
    assert [p.name for p in (vault_root / "Mistakes").iterdir()] == [f"{name}.md"]


def test_links_somebody_removed_stay_removed(sync, type_into, vault_root: Path):
    sync()
    type_into(NUMBERS, "> - **Math**\n", "")

    sync()

    assert _item(vault_root, "Ordinary Numbers").algorithms == []
    graph = load_current_graph(vault_root)
    assert "Math" not in [n.title for _, n in graph.related("Ordinary Numbers")]


def test_a_link_in_a_sentence_is_an_edge_in_the_graph(sync, type_into, vault_root):
    sync()
    link = "See [[Same Differences|this]]."
    type_into("Algorithms/math.md", "add the real", f"{link} Add")

    sync()

    graph = load_current_graph(vault_root)
    linking = {node.title for _, node in graph.backlinks("Same Differences")}
    assert linking == {"1520", "Math"}


# -- notes the handbook didn't write -----------------------------------------------


def test_a_note_written_by_hand_is_an_item_like_any_other(sync, vault_root: Path, page):
    sync()
    note = vault_root / "Algorithms" / "Trees" / "Fenwick Tree.md"
    note.parent.mkdir()
    note.write_text(
        "---\ntags: data-structures\ntime complexity: O(log n)\n---\n"
        "Prefix sums, but with updates.\n\n## Pitfalls\n- it's 1-indexed\n"
    )
    before = note.read_bytes()

    sync()

    assert note.read_bytes() == before
    text = " ".join(page("Algorithms/fenwick-tree").split())
    assert "it's 1-indexed" in text and "Time: O(log n)" in text
    assert "Prefix sums, but with updates." in text
    node = load_current_graph(vault_root).get("Fenwick Tree")
    assert (node.kind, node.tags, node.is_shadow) == (
        "algorithm",
        ["data-structures"],
        False,
    )


def test_every_folder_makes_its_own_kind(sync, vault_root: Path):
    sync()
    for folder in ("Algorithms", "Patterns", "Mistakes", "Contests", "Topics"):
        (vault_root / folder).mkdir(exist_ok=True)
        (vault_root / folder / f"My {folder}.md").write_text("mine\n")

    report = sync()

    assert report.warnings == []
    kinds = {i.title: i.kind for i in load_vault(vault_root).items}
    assert kinds["My Algorithms"] == "algorithm"
    assert kinds["My Patterns"] == "pattern"
    assert kinds["My Mistakes"] == "mistake"
    assert kinds["My Contests"] == "contest"
    assert kinds["My Topics"] == "topic"


def test_a_problem_from_another_judge_can_be_written_down(sync, vault_root: Path, page):
    sync()
    (vault_root / "Problems" / "Frog 1.md").write_text(
        "---\nplatform: AtCoder\ncontest: DP Contest\nindex: A\nrating: 800\n"
        "solved_at: 2026-05-01\nalgorithms: [Dynamic Programming]\n---\nOne-line DP.\n"
    )

    sync()

    text = " ".join(page("Problems/frog-1").split())
    assert "AtCoder · Contest DP Contest · Problem A · rated 800" in text
    assert "One-line DP." in text
    assert (vault_root / "Algorithms" / "dynamic-programming.md").exists()
    dashboard = (vault_root / "Notebook" / "index.html").read_text("utf-8")
    assert "Solved Frog 1" in dashboard


def test_the_timeline_dates_a_topic_by_its_first_problem(sync, vault_root: Path):
    """It used the day its note was written. After the first sync of a real
    account that was the same day for a hundred contests, and there was no
    room left for a single solve."""
    sync()
    (vault_root / "Mistakes").mkdir()
    (vault_root / "Mistakes" / "Old one.md").write_text(
        "---\ncreated: 2019-03-01\n---\nmine\n"
    )

    sync()

    dashboard = (vault_root / "Notebook" / "index.html").read_text("utf-8")
    timeline = dashboard.split('<div class="site-main">')[0]
    months = re.findall(r'timeline-month">([^<]+)<', timeline)
    assert months == ["March 2019", "May 2021"]
    for label in ("Solved Ordinary Numbers", "Learned Math", "Contest: 1520"):
        assert label in timeline


def test_a_problem_nothing_is_said_about_has_no_question_marks(
    sync, vault_root: Path, page
):
    sync()
    (vault_root / "Problems" / "Some idea.md").write_text("Count subarrays.\n")

    sync()

    assert "?" not in page("Problems/some-idea").replace("Some idea?", "")


@pytest.mark.parametrize(
    ("properties", "says", "listed_under"),
    [
        ("rating: 800", None, None),
        ("attempts: 3", "3 attempts.", None),
        ("solved:", None, None),
        ("solved: true", "Solved.", "Recently Solved"),
        ("solved_at: 2026-05-01", "Solved.", "Recently Solved"),
        ("solved: true\nattempts: 3", "Solved in 3 attempt(s).", "Recently Solved"),
        ("solved: false", "Not yet solved.", "Upsolve"),
        (
            "solved: false\nattempts: 2",
            "Not yet solved (2 attempt(s) so far).",
            "Upsolve",
        ),
    ],
)
def test_only_what_the_note_says_is_said_about_solving_it(
    sync, vault_root: Path, page, properties: str, says: str, listed_under: str
):
    """It used to be "Solved in 1 attempt(s)", whatever the note said, and was
    counted and dated like that, too."""
    sync()
    solved_before = _card(vault_root, "Problems Solved")
    (vault_root / "Problems" / "Frog 1.md").write_text(f"---\n{properties}\n---\nx\n")

    report = sync()

    text = " ".join(page("Problems/frog-1").split())
    assert says in text if says else "olved" not in text and "ttempt" not in text
    assert "source" not in text
    dashboard = (vault_root / "Notebook" / "index.html").read_text("utf-8")
    lists = dict(re.findall(r"<h2>([\w ]+)</h2>(.*?)</section>", dashboard, re.S))
    where = [name for name in ("Recently Solved", "Upsolve") if "Frog" in lists[name]]
    assert where == ([listed_under] if listed_under else [])
    is_solved = listed_under == "Recently Solved"
    assert _card(vault_root, "Problems Solved") == solved_before + is_solved
    events = [e.summary for e in report.evolution.learning_events]
    timeline = dashboard.split('<div class="site-main">')[0]
    if listed_under is None:
        assert events == [] and "Frog 1" not in timeline
    else:
        assert events == [f"{'Solved' if is_solved else 'Attempted'} Frog 1"]
        assert events[0] in timeline


def test_a_hand_written_note_answers_to_a_tag_by_any_of_its_names(
    sync, vault_root: Path, submissions, cf_submission_payload
):
    """Without this, each of them would get a second, empty note."""
    sync()
    (vault_root / "Algorithms" / "DP.md").write_text(
        "---\naliases: [Dynamic Programming]\n---\nmine\n"
    )
    (vault_root / "Patterns").mkdir()
    (vault_root / "Patterns" / "Two Pointers.md").write_text("mine\n")
    submissions.append(
        cf_submission_payload(
            id=3, index="E", name="New", tags=("dp", "two pointers"), contest_id=1520
        )
    )

    report = sync()

    assert report.materialization.created == []
    assert report.materialization.warnings == []
    graph = load_current_graph(vault_root)
    assert {n.title for _, n in graph.related("New", direction="out")} == {
        "DP",
        "Two Pointers",
    }


def test_the_same_note_gets_the_same_id_every_time(sync, vault_root: Path):
    sync()
    note = vault_root / "Algorithms" / "Fenwick Tree.md"
    note.write_text("mine\n")
    sync()
    first = _item(vault_root, "Fenwick Tree")

    note.write_text("# Binary Indexed Tree\n\nmine, and retitled\n")
    sync()
    retitled = _item(vault_root, "Binary Indexed Tree")
    assert (retitled.id, retitled.created_at) == (first.id, first.created_at)

    note.write_text("mine\n")
    shutil.rmtree(vault_root / ".handbook")
    sync()
    assert _item(vault_root, "Fenwick Tree").id == first.id


def test_a_second_note_about_the_same_thing_is_added_to_the_first(
    sync, type_into, vault_root: Path, page
):
    sync()
    type_into("Algorithms/math.md", "Explain the core idea in your own words.", "One.")
    second = vault_root / "Algorithms" / "math (from the camp).md"
    second.write_text("# Math\n\n## Intuition\nTwo.\n\n## Pitfalls\n- signs\n")

    assert sync().warnings == []

    text = page("Algorithms/math")
    assert all(word in text for word in ("One.", "Two.", "signs"))
    assert [i.title for i in load_vault(vault_root).items].count("Math") == 1


def test_a_copy_of_a_note_with_another_title_is_another_item(
    sync, type_into, vault_root: Path
):
    """The quickest way to a new note is duplicating one, id and all."""
    sync()
    copy = vault_root / "Algorithms" / "math 1.md"
    shutil.copy(vault_root / "Algorithms" / "math.md", copy)
    type_into("Algorithms/math 1.md", 'title: "Math"', "title: Geometry")

    sync()

    items = {i.title: i.id for i in load_vault(vault_root).items}
    assert items["Geometry"] != items["Math"]
    pages = (vault_root / "Notebook" / "Algorithms").iterdir()
    assert {p.stem for p in pages} >= {"math", "geometry"}


def test_two_problems_with_the_same_name_each_get_a_page(sync, vault_root: Path, page):
    sync()
    for judge in ("CSES", "AtCoder"):
        path = vault_root / "Problems" / judge / "Ordinary Numbers.md"
        path.parent.mkdir()
        path.write_text(f"---\nplatform: {judge}\n---\nfrom {judge}\n")

    sync()

    assert "Codeforces" in page(ORDINARY)
    others = page(f"{ORDINARY}-2") + page(f"{ORDINARY}-3")
    assert "from CSES" in others and "from AtCoder" in others


# -- notes that are gone, or broken ------------------------------------------------


def test_a_deleted_note_stays_deleted_and_its_item_stays_known(
    sync, vault_root: Path, page
):
    sync()
    (vault_root / "Algorithms" / "math.md").unlink()
    (vault_root / NUMBERS).unlink()

    report = sync()

    assert report.warnings == []
    assert not (vault_root / "Algorithms" / "math.md").exists()
    assert not (vault_root / NUMBERS).exists()
    assert "Math" in page(ORDINARY)


BROKEN = {
    "not text": b"\xff\xfe\x00broken",
    "never closed": b"---\ntitle: Math\nrating: 3\n\nmine\n",
    "not yaml": b"---\naliases: [a, b\ntitle: Math\n---\nmine\n",
    "not properties": b"---\njust a sentence\n---\nmine\n",
    "no such difficulty": b"---\ndifficulty: medum\n---\nmine\n",
    "not a list": b"---\ntags: {a: 1}\ncategory: [x]\n---\nmine\n",
}


@pytest.mark.parametrize("content", BROKEN.values(), ids=BROKEN)
@pytest.mark.parametrize("name", ["math", "By Hand"], ids=["generated", "hand-written"])
@pytest.mark.parametrize("run", ["sync", "rebuild"])
def test_a_broken_note_is_named_and_nothing_else_is_affected(
    sync, vault_root: Path, content: bytes, name: str, run: str, page
):
    sync()
    path = vault_root / "Algorithms" / f"{name}.md"
    path.write_bytes(content)

    if run == "sync":
        report = sync()
    else:
        report = run_rebuild("someone", vault_root=vault_root)

    assert path.read_bytes() == content
    assert len(report.warnings) == 1
    assert report.warnings[0].startswith(f"Algorithms/{name}.md")
    assert "Math" in page(ORDINARY)
    if content.endswith(b"mine\n"):
        pages = (vault_root / "Notebook" / "Algorithms").glob("*.html")
        assert any(">mine<" in path.read_text("utf-8") for path in pages)


def test_a_value_that_does_not_fit_is_quoted_in_the_warning(sync, type_into):
    sync()
    type_into(NUMBERS, "rating: 1200", "rating: hard")

    (warning,) = sync().warnings

    assert warning.startswith(f"{NUMBERS}: `rating: hard` was ignored")


def test_a_revision_note_about_nothing_known_is_reported(sync, vault_root: Path):
    sync()
    (vault_root / "Revision Notes" / "Week 12.md").write_text("mine\n")

    (warning,) = sync().warnings

    assert warning.startswith("Revision Notes/Week 12.md: there's no problem")


# -- reading, and nothing else -------------------------------------------------------


def _snapshot(root: Path) -> dict[Path, tuple[bytes, int]]:
    return {
        path: (path.read_bytes(), path.stat().st_mtime_ns)
        for path in root.rglob("*")
        if path.is_file()
    }


def _saved(vault_root: Path) -> dict[str, KnowledgeItem]:
    problems = SyncState(vault_root).known_items()
    return {i.id: i for i in [*problems, *MaterializeState(vault_root).known_items()]}


@pytest.mark.parametrize("written_by", ["this version", "the previous one"])
def test_a_vault_nobody_wrote_in_reads_exactly_as_it_was_saved(
    vault_root: Path, codeforces, legacy_vault, legacy_submissions, written_by: str
):
    """Otherwise the handbook would take its own words for somebody's."""
    if written_by == "this version":
        client = codeforces(legacy_submissions)
        run_sync("someone", vault_root=vault_root, client=client)
    else:
        legacy_vault("healthy")

    items = {item.id: item for item in load_vault(vault_root).items}

    for item_id, saved in _saved(vault_root).items():
        notes = without_provenance(saved.notes)
        assert items[item_id] == saved.model_copy(update={"notes": notes})


def test_loading_a_vault_writes_nothing(sync, type_into, vault_root: Path):
    sync()
    type_into(NUMBERS, NO_MISTAKES, "- Overflow")
    (vault_root / "Algorithms" / "By Hand.md").write_text("mine\n")
    before = _snapshot(vault_root)

    vault = load_vault(vault_root)
    load_current_graph(vault_root)

    assert _snapshot(vault_root) == before
    assert {i.title for i in vault.items} >= {"By Hand", "Ordinary Numbers"}


def test_what_the_vault_holds_does_not_depend_on_having_synced_it(
    sync, type_into, vault_root: Path
):
    sync()
    type_into(NUMBERS, APPROACH, "Count digits.")
    unsynced = _item(vault_root, "Ordinary Numbers")

    sync()

    assert unsynced == _item(vault_root, "Ordinary Numbers")
    assert unsynced.notes == "Count digits."


def test_a_rebuild_of_an_edited_vault_is_deterministic(
    sync, type_into, vault_root: Path
):
    sync()
    type_into(NUMBERS, APPROACH, "Like [[Same Differences]].")
    type_into(NUMBERS, NO_MISTAKES, "- Overflow")
    type_into(NUMBERS, 'status: "Active"', "status: Needs Review")
    (vault_root / "Problems" / "By Hand.md").write_text("mine\n")
    (vault_root / "Algorithms" / "By Hand.md").write_text("mine\n")

    report = run_rebuild("someone", vault_root=vault_root)

    assert report.deterministic is True
    assert report.warnings == []
    assert report.problems_rebuilt == 2


def test_an_empty_folder_is_an_empty_vault(tmp_path: Path):
    vault = load_vault(tmp_path / "nothing here")

    assert (vault.items, vault.notes, vault.warnings) == ([], {}, [])


# -- the review queue --------------------------------------------------------------


def _queue(vault_root: Path) -> list[str]:
    html = (vault_root / "Notebook" / "index.html").read_text("utf-8")
    card = html.split('id="review-queue"')[1].split("</section>")[0]
    return re.findall(r"<li>(?:<a[^>]*>)?([^<]+)", card)


def test_the_review_queue_lists_what_somebody_marked(sync, type_into, vault_root: Path):
    """It was always empty: nothing ever set the status it looks for."""
    sync()
    assert _queue(vault_root) == []
    type_into(NUMBERS, 'status: "Active"', "status: Needs Review")

    sync()

    assert _queue(vault_root) == ["Ordinary Numbers"]
    page = (vault_root / "Notebook" / f"{ORDINARY}.html").read_text("utf-8")
    assert "lir-review-due" in page


def test_the_review_queue_lists_topics_the_solve_count_calls_due(
    sync, type_into, vault_root: Path, submissions, cf_submission_payload
):
    for number in range(3, 6):
        submissions.append(
            cf_submission_payload(
                id=number, index=f"X{number}", name=f"P{number}", tags=("hashing",)
            )
        )
    sync()
    assert _queue(vault_root) == ["Hashing"]

    type_into("Algorithms/hashing.md", 'status: "Active"', "status: Mastered")
    sync()

    assert _queue(vault_root) == []
