"""Tests for handbook.sync.pipeline.run_sync: the full end-to-end pipeline."""

from __future__ import annotations

import json
import re
from pathlib import Path

from conftest import LEGACY_CONTESTS

from handbook.materialize.state import MaterializeState
from handbook.sync.codeforces import CodeforcesClient
from handbook.sync.pipeline import load_current_graph, run_sync
from handbook.sync.state import SyncState


def _client(payloads: list[dict]) -> CodeforcesClient:
    response = {"status": "OK", "result": payloads}

    def _transport(url: str) -> bytes:
        return json.dumps(response).encode()

    return CodeforcesClient(transport=_transport)


def test_sync_imports_a_single_accepted_submission(
    vault_root: Path, cf_submission_payload
):
    client = _client([cf_submission_payload(id=1)])

    report = run_sync("someone", vault_root=vault_root, client=client)

    assert report.fetched_submissions == 1
    assert report.newly_accepted == 1
    assert len(report.imported) == 1
    assert report.imported[0].item.title == "Sample Problem"
    assert report.imported[0].vault_path.exists()
    assert report.imported[0].note_paths.markdown_path.exists()
    assert report.imported[0].note_paths.json_path.exists()


def test_sync_stores_non_accepted_submissions_in_state(
    vault_root: Path, cf_submission_payload
):
    """Non-accepted submissions are stored as historical records even though
    they don't trigger Problem note creation."""
    client = _client([cf_submission_payload(id=1, verdict="WRONG_ANSWER")])

    report = run_sync("someone", vault_root=vault_root, client=client)

    assert report.newly_accepted == 0
    assert report.imported == []
    # But the submission IS stored in state
    state = SyncState(vault_root)
    assert state.has_imported(1)
    assert state.get_submission(1) is not None
    assert state.get_submission(1).verdict == "WRONG_ANSWER"


def test_sync_is_idempotent_across_repeated_runs(
    vault_root: Path, cf_submission_payload
):
    client = _client([cf_submission_payload(id=1)])

    first = run_sync("someone", vault_root=vault_root, client=client)
    second = run_sync("someone", vault_root=vault_root, client=client)

    assert len(first.imported) == 1
    assert len(second.imported) == 0
    assert second.newly_accepted == 0
    assert second.total_known_problems == 1


def test_never_creates_a_second_note_for_a_re_solved_problem(
    vault_root: Path, cf_submission_payload
):
    """Same Codeforces problem, solved (accepted) twice -- e.g. resubmitted
    in a different language. Both submission ids get marked imported, but
    only one Problem note/revision note should ever exist."""
    first_ac = cf_submission_payload(id=1, creation_time=1_700_000_000)
    second_ac = cf_submission_payload(id=2, creation_time=1_700_001_000)
    client = _client([first_ac, second_ac])

    report = run_sync("someone", vault_root=vault_root, client=client)

    assert report.newly_accepted == 2
    assert len(report.imported) == 1
    assert report.already_known == 1

    state = SyncState(vault_root)
    assert state.has_imported(1)
    assert state.has_imported(2)
    assert state.problem_count() == 1


def test_prior_wrong_attempts_are_counted_before_the_accepted_submission(
    vault_root: Path, cf_submission_payload
):
    wa = cf_submission_payload(
        id=1, verdict="WRONG_ANSWER", creation_time=1_700_000_000
    )
    tle = cf_submission_payload(
        id=2, verdict="TIME_LIMIT_EXCEEDED", creation_time=1_700_000_100
    )
    ac = cf_submission_payload(id=3, verdict="OK", creation_time=1_700_000_200)
    client = _client([wa, tle, ac])

    report = run_sync("someone", vault_root=vault_root, client=client)

    imported_item = report.imported[0].item
    assert imported_item.attempt_count == 3  # 2 wrong + the accepted one
    assert imported_item.verdict_sequence == [
        "WRONG_ANSWER",
        "TIME_LIMIT_EXCEEDED",
        "OK",
    ]
    assert "2 failed attempts before AC" in report.imported[0].note.mistake


def test_submissions_after_the_accepted_one_are_still_tracked(
    vault_root: Path, cf_submission_payload
):
    """Submissions after the AC are still part of the history."""
    ac = cf_submission_payload(id=1, verdict="OK", creation_time=1_700_000_000)
    later_wa = cf_submission_payload(
        id=2, verdict="WRONG_ANSWER", creation_time=1_700_000_500
    )
    client = _client([ac, later_wa])

    report = run_sync("someone", vault_root=vault_root, client=client)

    # Both submissions are in the history; the problem remains solved
    # because the AC came first
    assert report.imported[0].item.attempt_count == 2  # AC + later WA
    assert report.imported[0].item.is_solved is True


def test_graph_connects_problems_sharing_a_tag(vault_root: Path, cf_submission_payload):
    p1 = cf_submission_payload(
        id=1, contest_id=1, index="A", name="Problem One", tags=("dp",)
    )
    p2 = cf_submission_payload(
        id=2, contest_id=1, index="B", name="Problem Two", tags=("dp", "graphs")
    )
    client = _client([p1, p2])

    report = run_sync("someone", vault_root=vault_root, client=client)

    # 2 Problem nodes + 2 shadow topic nodes (Dynamic Programming, Graph Theory)
    assert report.graph_node_count == 4
    assert report.graph_edge_count == 3


def test_graph_json_is_exported_to_vault(vault_root: Path, cf_submission_payload):
    client = _client([cf_submission_payload(id=1)])

    run_sync("someone", vault_root=vault_root, client=client)

    graph_path = vault_root / ".handbook" / "graph.json"
    assert graph_path.exists()
    data = json.loads(graph_path.read_text())
    assert "nodes" in data and "edges" in data


def test_load_current_graph_reflects_fully_materialized_state(
    vault_root: Path, cf_submission_payload
):
    """``report.graph_node_count`` is computed *before* materialization
    runs (see ``run_sync``), so it still counts a shadow Algorithm node
    for the CF tag. ``load_current_graph`` is called after the fact --
    it should see the Problem, the *materialized* Algorithm, and the
    materialized Contest (every default submission belongs to one), all
    real nodes, none left as shadows."""
    client = _client([cf_submission_payload(id=1)])
    run_sync("someone", vault_root=vault_root, client=client)

    graph = load_current_graph(vault_root)

    assert len(graph) == 3  # Problem + materialized Algorithm + materialized Contest
    assert all(not node.is_shadow for node in graph.nodes())


def test_load_current_graph_includes_materialized_items(
    vault_root: Path, cf_submission_payload
):
    """Unlike ``GraphBuilder(SyncState(...).known_items())`` on its own,
    ``load_current_graph`` also pulls in previously materialized
    Algorithm/Pattern/Mistake/Contest items -- so a tag that was still
    a shadow node right after sync resolves to a real node once
    materialization has run."""
    client = _client([cf_submission_payload(id=1, tags=("dp",))])
    run_sync("someone", vault_root=vault_root, client=client)

    graph = load_current_graph(vault_root)

    node = graph.get("Dynamic Programming")
    assert node is not None
    assert node.is_shadow is False
    assert node.kind == "algorithm"


def test_load_current_graph_is_read_only(vault_root: Path, cf_submission_payload):
    """Calling load_current_graph() must never itself materialize new
    items -- it's meant for read-only callers (the canvas CLI command;
    a future dev server) that should never mutate the vault just by
    looking at it."""
    client = _client([cf_submission_payload(id=1, tags=("dp",))])
    run_sync("someone", vault_root=vault_root, client=client)
    before = len(MaterializeState(vault_root).known_slugs())

    load_current_graph(vault_root)
    load_current_graph(vault_root)

    after = len(MaterializeState(vault_root).known_slugs())
    assert after == before


def test_load_current_graph_on_a_fresh_vault_is_empty(vault_root: Path):
    graph = load_current_graph(vault_root)

    assert len(graph) == 0
    assert len(graph.edges()) == 0


def test_duplicate_report_flags_genuine_near_duplicate_titles(
    vault_root: Path, cf_submission_payload
):
    p1 = cf_submission_payload(
        id=1, contest_id=1, index="A", name="Binary Exponentiation"
    )
    p2 = cf_submission_payload(
        id=2, contest_id=2, index="A", name="Binary Exponentation"
    )
    client = _client([p1, p2])

    report = run_sync("someone", vault_root=vault_root, client=client)

    assert report.duplicate_report is not None
    assert len(report.duplicate_report.near_duplicate_names) >= 1


def test_gym_problem_without_contest_id_is_handled(
    vault_root: Path, cf_submission_payload
):
    payload = cf_submission_payload(
        id=1, contest_id=None, problemset_name="acmsguru", index="101"
    )
    client = _client([payload])

    report = run_sync("someone", vault_root=vault_root, client=client)

    assert len(report.imported) == 1
    item = report.imported[0].item
    assert item.contest == "acmsguru"
    assert item.contest_id is None


def test_second_sync_rebuilds_graph_over_cumulative_items(
    vault_root: Path, cf_submission_payload
):
    """A second sync run, with one more new problem, should build the
    graph over BOTH the old and new problems -- not just this run's."""
    first_client = _client(
        [cf_submission_payload(id=1, contest_id=1, index="A", name="P1")]
    )
    run_sync("someone", vault_root=vault_root, client=first_client)

    second_client = _client(
        [
            cf_submission_payload(id=1, contest_id=1, index="A", name="P1"),
            cf_submission_payload(id=2, contest_id=1, index="B", name="P2"),
        ]
    )
    report = run_sync("someone", vault_root=vault_root, client=second_client)

    assert report.total_known_problems == 2
    assert report.graph_node_count >= 2  # 2 problems + possibly materialized items


def test_all_submissions_stored_in_state_including_non_ac(
    vault_root: Path, cf_submission_payload
):
    """Every submission -- WA, TLE, AC -- must be stored as a historical record."""
    submissions = [
        cf_submission_payload(
            id=1, verdict="WRONG_ANSWER", creation_time=1_700_000_000
        ),
        cf_submission_payload(
            id=2, verdict="TIME_LIMIT_EXCEEDED", creation_time=1_700_000_100
        ),
        cf_submission_payload(
            id=3, verdict="MEMORY_LIMIT_EXCEEDED", creation_time=1_700_000_200
        ),
        cf_submission_payload(
            id=4, verdict="RUNTIME_ERROR", creation_time=1_700_000_300
        ),
        cf_submission_payload(
            id=5, verdict="COMPILATION_ERROR", creation_time=1_700_000_400
        ),
        cf_submission_payload(
            id=6, verdict="PRESENTATION_ERROR", creation_time=1_700_000_500
        ),
        cf_submission_payload(id=7, verdict="SKIPPED", creation_time=1_700_000_600),
        cf_submission_payload(id=8, verdict="OK", creation_time=1_700_000_700),
    ]
    client = _client(submissions)

    run_sync("someone", vault_root=vault_root, client=client)

    state = SyncState(vault_root)
    assert state.imported_count() == 8
    all_subs = state.all_submissions()
    verdicts = {s.verdict for s in all_subs}
    assert verdicts == {
        "WRONG_ANSWER", "TIME_LIMIT_EXCEEDED", "MEMORY_LIMIT_EXCEEDED",
        "RUNTIME_ERROR", "COMPILATION_ERROR", "PRESENTATION_ERROR",
        "SKIPPED", "OK",
    }


def test_submission_history_reconstructs_on_reload(
    vault_root: Path, cf_submission_payload
):
    """After save + reload, the submission history for a problem must be intact."""
    wa = cf_submission_payload(
        id=1, verdict="WRONG_ANSWER", creation_time=1_700_000_000
    )
    ac = cf_submission_payload(id=2, verdict="OK", creation_time=1_700_000_200)
    client = _client([wa, ac])

    run_sync("someone", vault_root=vault_root, client=client)

    # Simulate reload by creating a fresh SyncState
    state = SyncState(vault_root)
    items = state.known_items()
    assert len(items) == 1
    problem = items[0]
    assert problem.attempt_count == 2
    assert problem.is_solved is True
    assert problem.verdict_sequence == ["WRONG_ANSWER", "OK"]


def test_the_same_account_gives_the_same_vault_every_time(
    tmp_path: Path, codeforces, legacy_submissions
):
    """Ids included, and in every file -- only the time of day differs."""

    def _synced_into(vault_root: Path) -> dict[str, str]:
        client = codeforces(legacy_submissions, LEGACY_CONTESTS)
        run_sync("someone", vault_root=vault_root, client=client)
        return {
            path.relative_to(vault_root).as_posix(): re.sub(
                r"\d{4}-\d\d-\d\dT[\d:.]+Z?", "<time>", path.read_text("utf-8")
            )
            for path in vault_root.rglob("*")
            if path.is_file()
        }

    first, second = _synced_into(tmp_path / "one"), _synced_into(tmp_path / "two")

    assert first.keys() == second.keys()
    assert [name for name in first if first[name] != second[name]] == []
