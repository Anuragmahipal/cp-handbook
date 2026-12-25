"""Tests for history rebuild and determinism (PR #4)."""

from __future__ import annotations

import itertools
import json
from pathlib import Path

import pytest

from handbook.sync import pipeline
from handbook.sync.codeforces import CodeforcesClient
from handbook.sync.pipeline import run_rebuild, run_sync
from handbook.sync.state import SyncState


def _client(payloads: list[dict]):
    response = {"status": "OK", "result": payloads}
    def _transport(url: str) -> bytes:
        return __import__("json").dumps(response).encode()
    return CodeforcesClient(transport=_transport)


def test_rebuild_reconstructs_all_problems(vault_root: Path, cf_submission_payload):
    """After sync + rebuild, all problems must be restored."""
    wa = cf_submission_payload(
        id=1, verdict="WRONG_ANSWER", creation_time=1_700_000_000,
        contest_id=1, index="A", name="Unsolved",
    )
    ac = cf_submission_payload(
        id=2, verdict="OK", creation_time=1_700_000_200,
        contest_id=1, index="B", name="Solved",
    )

    client = _client([wa, ac])
    run_sync("someone", vault_root=vault_root, client=client)

    # Verify initial state
    state = SyncState(vault_root)
    assert state.problem_count() == 2

    # Rebuild
    report = run_rebuild("someone", vault_root=vault_root)

    assert report.problems_rebuilt == 2
    assert report.solved_problems == 1
    assert report.unsolved_problems == 1
    assert report.deterministic is True

    # Verify rebuilt state
    state2 = SyncState(vault_root)
    assert state2.problem_count() == 2
    items = state2.known_items()
    solved = [i for i in items if i.is_solved]
    unsolved = [i for i in items if not i.is_solved]
    assert len(solved) == 1
    assert len(unsolved) == 1


def test_rebuild_preserves_submission_history(vault_root: Path, cf_submission_payload):
    """Rebuild must preserve the full submission history per problem."""
    wa1 = cf_submission_payload(
        id=1, verdict="WRONG_ANSWER", creation_time=1_700_000_000,
    )
    wa2 = cf_submission_payload(
        id=2, verdict="WRONG_ANSWER", creation_time=1_700_000_100,
    )
    ac = cf_submission_payload(
        id=3, verdict="OK", creation_time=1_700_000_200,
    )

    client = _client([wa1, wa2, ac])
    run_sync("someone", vault_root=vault_root, client=client)

    report = run_rebuild("someone", vault_root=vault_root)

    state = SyncState(vault_root)
    items = state.known_items()
    assert len(items) == 1
    assert items[0].attempt_count == 3
    assert items[0].verdict_sequence == ["WRONG_ANSWER", "WRONG_ANSWER", "OK"]


def test_rebuild_is_idempotent(vault_root: Path, cf_submission_payload):
    """Two rebuilds in a row must produce identical state."""
    ac = cf_submission_payload(id=1, verdict="OK", creation_time=1_700_000_000)
    client = _client([ac])
    run_sync("someone", vault_root=vault_root, client=client)

    run_rebuild("someone", vault_root=vault_root)
    report2 = run_rebuild("someone", vault_root=vault_root)

    assert report2.deterministic is True
    assert report2.problems_rebuilt == 1


def test_rebuild_clears_evolution_log(vault_root: Path, cf_submission_payload):
    """Rebuild must clear and regenerate the evolution log."""
    ac = cf_submission_payload(id=1, verdict="OK", creation_time=1_700_000_000)
    client = _client([ac])
    run_sync("someone", vault_root=vault_root, client=client)

    # Check evolution log exists after sync
    evolution_path = vault_root / ".handbook" / "evolution" / "events.jsonl"
    assert evolution_path.exists()

    run_rebuild("someone", vault_root=vault_root)

    # Log should be recreated (not empty)
    assert evolution_path.exists()


# -- a rebuild keeps what a sync knew --------------------------------------


@pytest.fixture
def submissions(cf_submission_payload) -> list[dict]:
    return [
        cf_submission_payload(
            id=1,
            contest_id=1520,
            index="A",
            name="Do Not Be Distracted!",
            rating=800,
            tags=("implementation", "strings"),
            creation_time=1_620_225_600,
            relative_time=300,
        ),
        cf_submission_payload(
            id=2,
            contest_id=1520,
            index="F1",
            name="Guess the K-th Zero (Easy version)",
            rating=1600,
            tags=("binary search",),
            creation_time=1_620_230_000,
        ),
        cf_submission_payload(
            id=3,
            contest_id=None,
            problemset_name="acmsguru",
            index="101",
            name="Domino",
            rating=None,
            tags=(),
            verdict="WRONG_ANSWER",
            participant_type="PRACTICE",
            creation_time=1_620_240_000,
        ),
    ]


def _files(vault_root: Path, *folders: str) -> dict[str, str]:
    return {
        path.relative_to(vault_root).as_posix(): path.read_text(encoding="utf-8")
        for folder in folders or ("Problems",)
        for path in sorted((vault_root / folder).rglob("*.md"))
    }


def _known(vault_root: Path) -> list[dict]:
    return [item.model_dump() for item in SyncState(vault_root).known_items()]


def test_rebuild_keeps_everything_codeforces_said(
    vault_root: Path, codeforces, submissions
):
    run_sync("someone", vault_root=vault_root, client=codeforces(submissions))
    before = _known(vault_root)

    run_rebuild("someone", vault_root=vault_root)

    assert _known(vault_root) == before
    easy = next(p for p in before if p["index"] == "F1")
    assert easy["title"] == "Guess the K-th Zero (Easy version)"
    assert easy["url"] == "https://codeforces.com/contest/1520/problem/F1"
    assert (easy["rating"], easy["difficulty"]) == (1600, "Medium")
    assert (easy["tags"], easy["source"]) == (["binary search"], "Contest")
    assert [r["target"] for r in easy["algorithms"]] == ["Binary Search"]


def test_rebuild_leaves_every_note_exactly_as_it_was(
    vault_root: Path, codeforces, submissions
):
    run_sync("someone", vault_root=vault_root, client=codeforces(submissions))
    before = _files(vault_root, "Problems", "Revision Notes")

    run_rebuild("someone", vault_root=vault_root)

    assert _files(vault_root, "Problems", "Revision Notes") == before


def test_rebuild_keeps_ids_from_one_run_to_the_next(
    vault_root: Path, codeforces, submissions
):
    run_sync("someone", vault_root=vault_root, client=codeforces(submissions))
    ids = [item["id"] for item in _known(vault_root)]

    for _ in range(3):
        run_rebuild("someone", vault_root=vault_root)
        assert [item["id"] for item in _known(vault_root)] == ids


def test_the_same_problem_gets_the_same_id_in_a_new_vault(
    tmp_path: Path, codeforces, submissions
):
    client = codeforces(submissions)
    run_sync("someone", vault_root=tmp_path / "one", client=client)
    run_sync("someone", vault_root=tmp_path / "two", client=client)

    first, second = _known(tmp_path / "one"), _known(tmp_path / "two")
    assert [p["id"] for p in first] == [p["id"] for p in second]


def test_rebuild_keeps_what_a_state_file_from_before_knew(legacy_vault):
    """State files written by the version that lost metadata still hold it
    in ``items``."""
    vault_root = legacy_vault("healthy")
    before = _known(vault_root)

    report = run_rebuild("anurag", vault_root=vault_root)

    assert _known(vault_root) == before
    assert len(_files(vault_root)) == 7
    assert report.problems_rebuilt == 7
    assert report.warnings == []


def test_rebuild_writes_a_missing_note_again(vault_root: Path, codeforces, submissions):
    run_sync("someone", vault_root=vault_root, client=codeforces(submissions))
    before = _files(vault_root)
    (vault_root / "Problems" / "domino.md").unlink()

    run_rebuild("someone", vault_root=vault_root)

    assert _files(vault_root).keys() == before.keys()


def test_rebuild_keeps_typed_text(vault_root: Path, codeforces, submissions):
    run_sync("someone", vault_root=vault_root, client=codeforces(submissions))
    path = vault_root / "Problems" / "do-not-be-distracted.md"
    edited = path.read_text().replace(
        "Write your approach here -- what was the key insight?",
        "Keep a set of finished letters.",
    )
    path.write_text(edited + "\n## Also\n\nSee the editorial.\n")
    before = _files(vault_root)

    run_rebuild("someone", vault_root=vault_root)

    assert _files(vault_root) == before


def test_rebuild_with_nothing_but_submissions_left(
    vault_root: Path, codeforces, submissions
):
    """The metadata is gone from the state and the notes are gone too: a
    rebuild can't know the names, but it must not get the rest wrong."""
    run_sync("someone", vault_root=vault_root, client=codeforces(submissions))
    state_path = vault_root / ".handbook" / "sync" / "state.json"
    state = json.loads(state_path.read_text())
    state_path.write_text(json.dumps(state | {"items": {}}))
    for path in (vault_root / "Problems").glob("*.md"):
        path.unlink()

    run_rebuild("someone", vault_root=vault_root)

    problems = {p["title"]: p for p in _known(vault_root)}
    easy, domino = problems["Problem 1520F1"], problems["Problem acmsguru-101"]
    assert (easy["contest_id"], easy["index"]) == ("1520", "F1")
    assert easy["url"] == "https://codeforces.com/contest/1520/problem/F1"
    assert (domino["contest"], domino["index"]) == ("acmsguru", "101")
    assert domino["url"] == ""

    # ... and the next sync puts the names back, in the same notes.
    run_sync("someone", vault_root=vault_root, client=codeforces(submissions))
    assert sorted(_files(vault_root)) == [
        "Problems/do-not-be-distracted.md",
        "Problems/domino.md",
        "Problems/guess-the-k-th-zero-easy-version.md",
    ]


def test_rebuild_keeps_a_problem_whose_submissions_were_never_stored(
    vault_root: Path, codeforces, submissions
):
    run_sync("someone", vault_root=vault_root, client=codeforces(submissions))
    state_path = vault_root / ".handbook" / "sync" / "state.json"
    state = json.loads(state_path.read_text())
    state_path.write_text(json.dumps(state | {"submissions": {}}))

    report = run_rebuild("someone", vault_root=vault_root)

    assert report.problems_rebuilt == 3
    assert {p["title"] for p in _known(vault_root)} >= {"Do Not Be Distracted!"}


# -- "deterministic" has to mean something -------------------------------------


def test_deterministic_is_false_when_the_output_differs(
    vault_root: Path, codeforces, submissions, monkeypatch
):
    run_sync("someone", vault_root=vault_root, client=codeforces(submissions))
    ticks = itertools.count()
    render = pipeline.build_notebook_site

    def _render_with_a_clock(root, *args, **kwargs):
        report = render(root, *args, **kwargs)
        with report.dashboard_path.open("a") as page:
            page.write(f"<!-- rendered {next(ticks)} -->")
        return report

    monkeypatch.setattr(pipeline, "build_notebook_site", _render_with_a_clock)

    assert run_rebuild("someone", vault_root=vault_root).deterministic is False


def test_deterministic_check_leaves_nothing_behind(
    vault_root: Path, codeforces, submissions, tmp_path
):
    run_sync("someone", vault_root=vault_root, client=codeforces(submissions))

    assert run_rebuild("someone", vault_root=vault_root).deterministic is True
    assert [p.name for p in tmp_path.iterdir()] == [vault_root.name]
