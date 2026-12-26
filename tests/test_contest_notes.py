"""Tests for handbook.sync.contests: one note per contest, under its real
name, with every problem of it linked."""

from __future__ import annotations

import json
import re
from pathlib import Path

import pytest
from conftest import LEGACY_CONTESTS

from handbook.models import Contest
from handbook.models.enums import ContestType
from handbook.sync.codeforces import CodeforcesClient
from handbook.sync.pipeline import load_current_graph, run_rebuild, run_sync
from handbook.sync.vault import load_vault

ROUND_719 = (1520, "Codeforces Round 719 (Div. 3)")
NOTE = "Contests/codeforces-round-719-div-3.md"
REFLECTION = "Auto-materialized by the Materialization Engine"


@pytest.fixture
def problem(cf_submission_payload):
    """A submission to a problem of contest 1520."""

    def _problem(index: str, name: str, **fields) -> dict:
        number = sum(ord(letter) for letter in f"{index}{name}")
        defaults = dict(id=number, contest_id=1520, index=index, name=name)
        return cf_submission_payload(**defaults | fields)

    return _problem


@pytest.fixture
def sync(vault_root: Path, codeforces):
    def _sync(submissions: list[dict], contests=(ROUND_719,)):
        client = codeforces(submissions, contests=contests)
        report = run_sync("someone", vault_root=vault_root, client=client)
        _sync.asked = [url for url in client.requests if "contest.list" in url]
        return report

    return _sync


def _notes(vault_root: Path) -> list[str]:
    return sorted(p.name for p in (vault_root / "Contests").glob("**/*.md"))


def _linked(vault_root: Path, note: str = NOTE) -> list[str]:
    text = (vault_root / note).read_text("utf-8")
    return re.findall(r"^> - \[\[(.*)\]\]$", text, re.MULTILINE)


def _contest(vault_root: Path) -> Contest:
    (contest,) = (i for i in load_vault(vault_root).items if isinstance(i, Contest))
    return contest


# -- one note, under its real name -------------------------------------------------


def test_a_contest_gets_one_note_with_its_name_and_its_problems(
    sync, problem, vault_root: Path
):
    """Confirmed on 83061fd: it got two. "1520.md", which everything linked
    to, and one under its name, which nothing did."""
    sync([problem("F1", "Zero"), problem("B", "Numbers"), problem("A", "Distracted")])

    assert _notes(vault_root) == ["codeforces-round-719-div-3.md"]
    text = (vault_root / NOTE).read_text("utf-8")
    assert 'title: "Codeforces Round 719 (Div. 3)"\n' in text
    assert 'aliases:\n  - "1520"\n' in text
    assert "duration_minutes: 120" in text
    assert "**Started:** May 05, 2021  ·  **Duration:** 2h" in text
    assert _linked(vault_root) == [
        "Problems/distracted|A. Distracted",
        "Problems/numbers|B. Numbers",
        "Problems/zero|F1. Zero",
    ]
    assert 'out2["B. Numbers"]' in text


def test_the_notebook_and_the_graph_use_that_one(sync, problem, vault_root: Path):
    sync([problem("A", "Distracted")])

    pages = vault_root / "Notebook"
    assert [p.name for p in (pages / "Contests").iterdir()] == [
        "codeforces-round-719-div-3.html"
    ]
    page = (pages / "Problems" / "distracted.html").read_text("utf-8")
    assert 'href="../Contests/codeforces-round-719-div-3.html"' in page
    assert "<strong>Codeforces Round 719 (Div. 3)</strong></a>" in page
    graph = load_current_graph(vault_root)
    assert graph.get("1520") == graph.get("Codeforces Round 719 (Div. 3)")


def test_the_report_calls_it_by_its_name(sync, problem):
    report = sync([problem("A", "Distracted")])

    created = [m.item.title for m in report.materialization.created]
    assert "Codeforces Round 719 (Div. 3)" in created
    assert "1520" not in created


@pytest.mark.parametrize("verdict", ["OK", "WRONG_ANSWER"])
def test_a_problem_tried_later_is_added(
    sync, problem, type_into, vault_root: Path, verdict: str
):
    """Confirmed on 83061fd: the list stayed as it was on the first sync."""
    first = problem("A", "Distracted")
    sync([first])
    type_into(NOTE, REFLECTION, "Went well.\n> Auto")

    report = sync([first, problem("D", "Differences", verdict=verdict)])

    assert report.warnings == []
    assert _linked(vault_root) == [
        "Problems/distracted|A. Distracted",
        "Problems/differences|D. Differences",
    ]
    assert "Went well." in (vault_root / NOTE).read_text("utf-8")


def test_a_link_follows_its_problem(sync, problem, type_into, vault_root: Path):
    submissions = [problem("A", "Distracted"), problem("B", "Numbers")]
    sync(submissions)
    problems = vault_root / "Problems"
    (problems / "Div 3").mkdir()
    (problems / "distracted.md").rename(problems / "Div 3" / "Repeats.md")
    type_into("Problems/numbers.md", 'title: "Numbers"', "title: Digits [easy]")

    sync(submissions)

    assert _linked(vault_root) == [
        "Problems/Div 3/Repeats|A. Distracted",
        "Problems/numbers|B. Digits (easy)",
    ]


def test_a_title_somebody_chose_stays(sync, problem, type_into, vault_root: Path):
    sync([problem("A", "Distracted")], contests=None)
    type_into("Contests/1520.md", 'title: "1520"', "title: My first Div. 3")

    sync([problem("A", "Distracted")])

    contest = _contest(vault_root)
    assert contest.title == "My first Div. 3"
    assert set(contest.aliases) >= {"1520"}


def test_two_contests_with_the_same_name_each_keep_a_note(
    sync, problem, vault_root: Path
):
    contests = [(100001, "Training"), (100002, "Training")]
    submissions = [
        problem("A", "One", contest_id=100001),
        problem("A", "Two", contest_id=100002, id=7),
    ]

    for _ in range(2):
        assert sync(submissions, contests=contests).warnings == []
        assert _notes(vault_root) == ["training-cf-100002.md", "training.md"]


@pytest.mark.parametrize(
    "name, scoring, expected",
    [
        ("Educational Codeforces Round 15", "ICPC", ContestType.EDUCATIONAL),
        ("Codeforces Round 719 (Div. 3)", "ICPC", ContestType.RATED),
        ("Codeforces Global Round 14", "CF", ContestType.RATED),
        ("April Fools Day Contest 2021", "ICPC", ContestType.UNRATED),
    ],
)
def test_the_type_goes_by_the_name_before_the_scoring_rules(
    name: str, scoring: str, expected: ContestType
):
    """ICPC rules say how a round is scored, not whether it's rated."""
    from handbook.sync.mapping import build_contest_item

    client = CodeforcesClient(
        transport=lambda url: json.dumps(
            {"status": "OK", "result": [{"id": 1, "name": name, "type": scoring}]}
        ).encode()
    )

    (contest,) = client.fetch_contests()

    assert build_contest_item(contest).contest_type is expected


# -- asking Codeforces -------------------------------------------------------------


def test_names_are_asked_for_once(sync, problem):
    """``contest.list`` is some megabytes, and Codeforces wants two seconds
    between requests."""
    sync([problem("A", "Distracted")])
    assert [url.split("?")[1] for url in sync.asked] == ["gym=false"]

    sync([problem("A", "Distracted")])
    assert sync.asked == []

    gym = problem("A", "Winner", contest_id=100952)
    sync([problem("A", "Distracted"), gym], contests=[(100952, "Amman 2016")])
    assert [url.split("?")[1] for url in sync.asked] == ["gym=true"]


def test_a_contest_codeforces_does_not_list_goes_by_its_number(
    sync, problem, vault_root: Path
):
    """A private gym or a mashup, say."""
    for asked in (1, 0):
        report = sync([problem("A", "Mashup", contest_id=300000)], contests=[])
        assert report.warnings == []
        assert len(sync.asked) == asked
        assert _notes(vault_root) == ["300000.md"]


def test_without_the_names_the_sync_goes_on_and_a_later_one_catches_up(
    problem, sync, type_into, vault_root: Path
):
    submissions = [problem("A", "Distracted")]
    (warning,) = sync(submissions, contests=None).warnings
    assert "Call limit exceeded" in warning
    assert _notes(vault_root) == ["1520.md"]
    type_into("Contests/1520.md", "- _None recorded yet._", "- read the limits")

    assert sync(submissions).warnings == []

    assert _notes(vault_root) == ["codeforces-round-719-div-3.md"]
    assert "- read the limits" in (vault_root / NOTE).read_text("utf-8")
    assert not (vault_root / "Notebook" / "Contests" / "1520.html").exists()


def test_a_rebuild_knows_the_names_without_asking(sync, problem, vault_root: Path):
    submissions = [problem("A", "Distracted"), problem("B", "Numbers")]
    sync(submissions)
    before = (vault_root / NOTE).read_bytes()

    report = run_rebuild("someone", vault_root=vault_root)

    assert report.deterministic is True
    assert (vault_root / NOTE).read_bytes() == before
    assert _notes(vault_root) == ["codeforces-round-719-div-3.md"]


# -- moving a vault over that has two notes per contest ----------------------------


@pytest.fixture
def old_vault(legacy_vault, codeforces, legacy_submissions):
    """A vault the previous version wrote, and a sync of it with this one."""
    vault_root = legacy_vault("healthy")

    def _sync():
        client = codeforces(legacy_submissions, contests=LEGACY_CONTESTS)
        return run_sync("anurag", vault_root=vault_root, client=client)

    return _sync


OLD = "Contests/1520.md"
IN_OLD = "> **Kind:** contest"
IN_NAMED = "How did it go? What would you do differently?"


def test_two_untouched_notes_become_one(old_vault, vault_root: Path):
    assert len(_notes(vault_root)) == 6

    report = old_vault()

    assert report.warnings == []
    assert _notes(vault_root) == [
        "april-fools-day-contest-2021.md",
        "codeforces-round-578-div-2.md",
        "codeforces-round-719-div-3.md",
    ]
    assert _linked(vault_root)[0] == (
        "Problems/do-not-be-distracted|A. Do Not Be Distracted!"
    )
    contests = [i for i in load_vault(vault_root).items if isinstance(i, Contest)]
    assert len(contests) == 3
    pages = vault_root / "Notebook" / "Contests"
    assert not (pages / "1520.html").exists()


@pytest.mark.parametrize(
    "typed_in",
    [{OLD}, {NOTE}, {OLD, NOTE}],
    ids=["the numbered one", "the named one", "both"],
)
def test_whichever_note_was_written_in_everything_ends_up_in_one(
    old_vault, vault_root: Path, type_into, typed_in: set[str]
):
    lines: list[str] = []
    if OLD in typed_in:
        type_into(OLD, REFLECTION, "Three solved.\n> Auto")
        type_into(OLD, "- _None recorded yet._", "- start with D")
        type_into(OLD, "rank: null", "rank: 512")
        type_into(OLD, "\nWritten below the numbered one.\n")
        lines += ["Three solved.", "- start with D", "rank: 512"]
        lines += ["Written below the numbered one."]
    if NOTE in typed_in:
        type_into(NOTE, IN_NAMED, "Tired.\n> ```cpp\n> int x;\n> ```")
        type_into(NOTE, "rating_change: null", "rating_change: -20")
        type_into(NOTE, "\nWritten below the named one.\n")
        lines += ["Tired.", "int x;", "rating_change: -20"]
        lines += ["Written below the named one."]

    report = old_vault()

    assert report.warnings == []
    assert _notes(vault_root)[-1] == "codeforces-round-719-div-3.md"
    assert len(_notes(vault_root)) == 3
    text = (vault_root / NOTE).read_text("utf-8")
    for line in lines:
        assert line in text
    page = vault_root / "Notebook" / NOTE.replace(".md", ".html")
    shown = re.sub(r"<[^>]+>", "", page.read_text("utf-8"))
    for line in lines:
        if ": " not in line:
            assert line.removeprefix("- ") in shown

    assert ("## From " in text) is (typed_in == {OLD, NOTE})

    before = text
    assert old_vault().warnings == []
    assert (vault_root / NOTE).read_text("utf-8") == before


@pytest.mark.parametrize("contest", LEGACY_CONTESTS, ids=lambda contest: contest[1])
def test_the_note_nobody_wrote_in_is_the_one_that_goes(
    old_vault, vault_root: Path, type_into, contest: tuple
):
    """Whatever kind of contest the previous version took it for: a Div. 3
    round was "Unrated" to it."""
    type_into(f"Contests/{contest[0]}.md", "- _None recorded yet._", "- start with D")

    report = old_vault()

    assert report.warnings == []
    assert _notes(vault_root) == [
        "april-fools-day-contest-2021.md",
        "codeforces-round-578-div-2.md",
        "codeforces-round-719-div-3.md",
    ]
    (written_in,) = (
        text
        for path in (vault_root / "Contests").iterdir()
        if "- start with D" in (text := path.read_text("utf-8"))
    )
    assert f"# 🏆 {contest[1]}\n" in written_in
    assert written_in.count("Quick Facts") == written_in.count("**Type:**") == 1
    assert "## From " not in written_in


def test_text_from_a_second_note_keeps_its_shape(
    old_vault, vault_root: Path, type_into
):
    typed = """\
- start with D
  - unless it is geometry
    - then E

1. or so

```python
def solve(a):
    for x in a:

        if x < 0:
            return -x
```"""
    quoted = "\n".join(f"> {line}".rstrip() for line in typed.split("\n"))
    type_into(NOTE, "> - _None recorded yet._", quoted)
    type_into(NOTE, "rank: null", "rank: 512  # my best")
    type_into(NOTE, "\n## Later\n\n> [!tip] Mine\n> in a callout  \n> of my own\n")
    type_into(OLD, REFLECTION, "Three solved.\n> Auto")

    old_vault()

    text = (vault_root / NOTE).read_text("utf-8")
    joined = text[text.index("## From ") :]
    assert joined == (
        f"## From {NOTE}\n\n"
        "```yaml\nrank: 512  # my best\n```\n\n"
        f"{typed}\n\n"
        "## Later\n\n> [!tip] Mine\n> in a callout  \n> of my own\n"
    )


def test_the_note_that_was_taken_out_is_not_deleted(old_vault, vault_root: Path):
    old_vault()

    removed = vault_root / ".handbook" / "removed" / "Contests"
    assert len(list(removed.iterdir())) == 3


def test_an_offline_rebuild_leaves_two_notes_with_text_in_them_alone(
    old_vault, vault_root: Path, type_into
):
    """Without the names there's no telling whose words are whose. The next
    sync sorts it out."""
    type_into(OLD, REFLECTION, "Three solved.\n> Auto")
    type_into(NOTE, IN_NAMED, "Tired.")

    run_rebuild("anurag", vault_root=vault_root)

    assert "Three solved." in (vault_root / OLD).read_text("utf-8")
    assert "Tired." in (vault_root / NOTE).read_text("utf-8")

    old_vault()
    text = (vault_root / NOTE).read_text("utf-8")
    assert "Three solved." in text and "Tired." in text


@pytest.mark.parametrize("typed", [[], ["Tired."]], ids=["untouched", "written in"])
def test_an_offline_rebuild_can_go_by_the_named_note(
    old_vault, vault_root: Path, type_into, typed: list[str]
):
    for text in typed:
        type_into(NOTE, IN_NAMED, text)

    run_rebuild("anurag", vault_root=vault_root)

    assert _notes(vault_root)[-1] == "codeforces-round-719-div-3.md"
    assert len(_notes(vault_root)) == 3
    offline = (vault_root / NOTE).read_text("utf-8")
    old_vault()
    for text in (offline, (vault_root / NOTE).read_text("utf-8")):
        section = text[text.index("📋 Problems") : text.index("🔎 Live")]
        assert section.count("[[Problems/") == 5
        assert "> ```mermaid\n> graph LR\n>   center[" in section
        assert "None recorded yet" not in section
        assert all(line in text for line in typed)


# -- contest notes somebody wrote themselves ---------------------------------------


@pytest.mark.parametrize(
    "name, text",
    [
        ("Round 719.md", "---\nurl: https://codeforces.com/contest/1520\n---\nmine\n"),
        ("1520.md", "mine\n"),
        ("codeforces-round-719-div-3.md", "mine\n"),
        ("My round.md", "# Codeforces Round 719 (Div. 3)\n\nmine\n"),
    ],
)
@pytest.mark.parametrize("when", ["before", "after"])
def test_a_note_written_by_hand_is_the_contests_note(
    sync, problem, vault_root: Path, name: str, text: str, when: str
):
    if when == "after":
        sync([problem("A", "Distracted")])
        (vault_root / NOTE).unlink()
    path = vault_root / "Contests" / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text)

    report = sync([problem("A", "Distracted")])

    assert report.warnings == []
    (note,) = (vault_root / "Contests").iterdir()
    assert note.read_text("utf-8") == text
    contest = _contest(vault_root)
    assert contest.extra_notes == "mine"
    assert [relation.target for relation in contest.problems] == [
        load_vault(vault_root).problems[0].id
    ]


def test_a_contest_on_another_judge_works_the_same(sync, problem, vault_root: Path):
    sync([problem("A", "Distracted")])
    for index, name in (("B", "Second"), ("A", "First")):
        (vault_root / "Problems" / f"{name}.md").write_text(
            f"---\nplatform: AtCoder\ncontest: ABC 300\nindex: {index}\n---\nx\n"
        )

    sync([problem("A", "Distracted")])

    assert _linked(vault_root, "Contests/abc-300.md") == [
        "Problems/First|A. First",
        "Problems/Second|B. Second",
    ]
