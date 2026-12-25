"""The sync pipeline: Codeforces submission -> vault -> graph -> revision note.

Every stage below calls straight into the *existing* engine
(:meth:`~handbook.handbook.Handbook.store`,
:class:`~handbook.graph.GraphBuilder`,
:func:`handbook.template_engine.render` via
:mod:`handbook.sync.note_writer`) rather than reimplementing any of it.
This module's only job is orchestration and deduplication:

.. code-block:: text

    Submission (Codeforces)
        -> Problem object          (handbook.sync.mapping)
        -> Knowledge object        (models.Problem, a KnowledgeItem)
        -> Store or refresh        (handbook.sync.problems)
        -> Graph update            (GraphBuilder, over every known Problem)
        -> Revision note           (handbook.sync.revision_note / note_writer)

A sync and a ``--rebuild-history`` differ only in where the problems come
from: Codeforces, or what the vault has already saved. Everything derived
from them -- graph, materialized notes, learning history, notebook -- is
the same code either way (:func:`_derive`).
"""

from __future__ import annotations

from dataclasses import dataclass, field, replace
from datetime import datetime
from itertools import chain
from pathlib import Path
from tempfile import TemporaryDirectory

from handbook.core.folders import knowledge_folders
from handbook.evolution import EvolutionLog, EvolutionReport, LearningEvolutionEngine
from handbook.exceptions import HandbookError
from handbook.graph import DuplicateReport, GraphBuilder, KnowledgeGraph
from handbook.handbook import Handbook
from handbook.materialize import (
    MaterializationEngine,
    MaterializationReport,
    MaterializeState,
)
from handbook.models import Problem
from handbook.models.base import KnowledgeItem
from handbook.notes import read_notes
from handbook.sync.codeforces import CodeforcesClient
from handbook.sync.contests import ContestNotes, learn_contests
from handbook.sync.mapping import build_submission
from handbook.sync.notebook import CompiledNotebookPage, compile_notebook_pages
from handbook.sync.notebook_site import NotebookSiteReport, build_notebook_site
from handbook.sync.problems import ProblemNotes, SyncedProblem
from handbook.sync.state import SyncState
from handbook.sync.vault import load_vault, read_vault
from handbook.utils.filesystem import atomic_write

_GRAPH_EXPORT_RELATIVE_PATH = Path(".handbook") / "graph.json"


@dataclass(frozen=True, slots=True)
class SyncReport:
    """Everything ``cp-handbook sync`` needs to print a summary."""

    handle: str
    fetched_submissions: int
    newly_accepted: int
    imported: list[SyncedProblem] = field(default_factory=list)
    already_known: int = 0
    total_known_problems: int = 0
    graph_node_count: int = 0
    graph_edge_count: int = 0
    duplicate_report: DuplicateReport | None = None
    notebook_pages: list[CompiledNotebookPage] = field(default_factory=list)
    materialization: MaterializationReport | None = None
    notebook_site: NotebookSiteReport | None = None
    evolution: EvolutionReport | None = None
    attempted: list[Problem] = field(default_factory=list)
    """Problems tried for the first time, and not solved yet."""
    updated: list[Problem] = field(default_factory=list)
    """Problems whose note was brought up to date with Codeforces."""
    repaired: list[Problem] = field(default_factory=list)
    """Problems that got back what an earlier rebuild had removed."""
    warnings: list[str] = field(default_factory=list)
    """What a person should look at, each naming the file it's about."""


def run_sync(
    handle: str,
    *,
    vault_root: Path,
    client: CodeforcesClient,
    count: int = 10_000,
) -> SyncReport:
    """Run one full sync of ``handle``'s submissions into ``vault_root``.

    Safe to call repeatedly: a Codeforces problem that already has a
    Problem note in this vault never gets a second one, even if the
    handle solved it again (e.g. resubmitted in another language), and a
    sync that brings nothing new changes no note.

    All submissions -- accepted or not -- are stored in the sync state
    as historical records. One that's known already is stored again: it
    may have been waiting for its verdict last time, or have lost it since,
    to the system tests or to a hack. Accepted submissions trigger Problem
    note creation. Unsolved problems (submissions but no AC) also become
    Problem items with ``solved=False``. What a contest is called comes
    from ``contest.list``, which is asked once per contest.

    An existing note is only ever refreshed in place, never written over:
    see :mod:`handbook.sync.problems`.
    """
    # All of what was saved is read first: if any of it is damaged, that has
    # to come out before anything is changed.
    state, materialized = SyncState(vault_root), MaterializeState(vault_root)
    handbook = Handbook(root=vault_root)

    submissions = client.fetch_submissions(handle, count=count)
    new_accepted = [
        s for s in submissions if s.accepted and not state.has_accepted(s.id)
    ]
    unnamed = learn_contests(
        state, client, {s.contest_id for s in submissions if s.contest_id is not None}
    )

    for submission in submissions:
        state.store_submission(build_submission(submission))
    state.handle = handle
    try:
        problems = ProblemNotes(handbook, state).sync(submissions)
    finally:
        state.save()  # whatever happens: what the notes were just written from

    derived = _derive(vault_root, handbook, state, materialized)
    state.last_synced_at = datetime.now()
    state.save()

    return SyncReport(
        handle=handle,
        fetched_submissions=len(submissions),
        newly_accepted=len(new_accepted),
        imported=problems.imported,
        already_known=max(len(new_accepted) - len(problems.imported), 0),
        total_known_problems=state.problem_count(),
        graph_node_count=len(derived.graph),
        graph_edge_count=len(derived.graph.edges()),
        duplicate_report=derived.graph.duplicate_detector().find_duplicates(),
        notebook_pages=derived.notebook_pages,
        materialization=derived.materialization,
        notebook_site=derived.notebook_site,
        evolution=derived.evolution,
        attempted=problems.attempted,
        updated=problems.updated,
        repaired=problems.repaired,
        warnings=_each_once(unnamed, problems.warnings, derived.warnings),
    )


@dataclass(frozen=True, slots=True)
class RebuildReport:
    """Result of a history rebuild operation."""

    handle: str
    total_submissions: int
    problems_rebuilt: int
    solved_problems: int
    unsolved_problems: int
    graph_node_count: int
    graph_edge_count: int
    deterministic: bool
    """True if deriving everything a second time, from what the rebuild
    left on disk, produced the same bytes."""
    repaired: list[Problem] = field(default_factory=list)
    restored: list[Problem] = field(default_factory=list)
    """Problems whose note was missing and was written again."""
    warnings: list[str] = field(default_factory=list)


def run_rebuild(
    handle: str,
    *,
    vault_root: Path,
    client: CodeforcesClient | None = None,
) -> RebuildReport:
    """Rebuild everything derived from what the vault has saved.

    This operation:
    1. Works every problem out again from its saved metadata and the
       stored submissions, and brings its note in line -- in place, so
       nothing typed into it is touched, and no second note appears
    2. Starts the learning history over: one entry per problem, and for
       each topic where it stands by now, without the steps in between
    3. Rebuilds the graph, the notebook and the dashboard
    4. Derives all of that a second time and compares the two

    What Codeforces said about a problem (its name, rating, tags) can't be
    derived from submissions, so it's kept, not cleared. The same goes for
    ids. ``client`` is accepted for symmetry with :func:`run_sync`, but a
    rebuild never needs the network.
    """
    state, materialized = SyncState(vault_root), MaterializeState(vault_root)
    handbook = Handbook(root=vault_root)

    state.handle = handle
    try:
        problems = ProblemNotes(handbook, state).rebuild()
    finally:
        state.save()

    EvolutionLog.path_in(vault_root).unlink(missing_ok=True)
    derived = _derive(vault_root, handbook, state, materialized)
    state.last_synced_at = datetime.now()
    state.save()

    known = [item for item in state.known_items() if isinstance(item, Problem)]
    solved = sum(1 for problem in known if problem.is_solved)
    return RebuildReport(
        handle=handle,
        total_submissions=len(state.all_submissions()),
        problems_rebuilt=len(known),
        solved_problems=solved,
        unsolved_problems=len(known) - solved,
        graph_node_count=len(derived.graph),
        graph_edge_count=len(derived.graph.edges()),
        deterministic=_is_deterministic(vault_root),
        repaired=problems.repaired,
        restored=problems.restored,
        warnings=_each_once(problems.warnings, derived.warnings),
    )


@dataclass(frozen=True, slots=True)
class _Derived:
    """Everything worked out from the vault's items in one run."""

    graph: KnowledgeGraph
    notebook_pages: list[CompiledNotebookPage]
    notebook_site: NotebookSiteReport
    evolution: EvolutionReport
    materialization: MaterializationReport | None = None
    warnings: list[str] = field(default_factory=list)


def _derive(
    vault_root: Path,
    handbook: Handbook,
    state: SyncState,
    materialize_state: MaterializeState,
) -> _Derived:
    """Materialize what the problems refer to, then publish all of it."""
    _mend_properties(handbook, state, materialize_state)
    vault = read_vault(vault_root, state, materialize_state)
    handbook.follow(vault.notes)

    engine = MaterializationEngine(handbook, materialize_state)
    materialization = engine.materialize(vault.problems, known=vault.items)
    if materialization.created:
        vault = read_vault(vault_root, state, materialize_state)
    contests = ContestNotes(handbook, state, materialize_state, vault)
    contest_changes = contests.bring_up_to_date()
    materialize_state.save()
    if contest_changes.updated:
        vault = read_vault(vault_root, state, materialize_state)

    published = _publish(vault_root, vault.items)
    return _Derived(
        graph=published.graph,
        notebook_pages=published.notebook_pages,
        notebook_site=published.notebook_site,
        evolution=published.evolution,
        materialization=_under_their_names(materialization, vault.items),
        warnings=_each_once(contest_changes.warnings, vault.warnings),
    )


def _under_their_names(
    report: MaterializationReport, items: list[KnowledgeItem]
) -> MaterializationReport:
    """``report`` with every new item as it is by now: a contest is created
    under its number, and gets its name right after."""
    by_id = {item.id: item for item in items}
    created = [replace(m, item=by_id.get(m.item.id, m.item)) for m in report.created]
    return replace(report, created=created)


def _each_once(*warnings: list[str]) -> list[str]:
    """All of ``warnings``, but the same trouble with the same note only
    once. Several stages read the notes, and each says in its own words
    what it couldn't do about it."""
    first: dict[tuple[str, str], str] = {}
    for warning in chain(*warnings):
        note, trouble = warning.partition(".md")[0], warning.rsplit(": ", 1)[-1]
        first.setdefault((note, trouble), warning)
    return list(first.values())


def _mend_properties(
    handbook: Handbook, state: SyncState, materialize_state: MaterializeState
) -> None:
    """Quote what earlier versions left unquoted: a title with a quote in
    it, a tag like ``*special``. Such a note can't be read back otherwise,
    by this package or by Obsidian."""
    notes, _ = read_notes(handbook.root, knowledge_folders())
    misquoted = [note for note in notes if note.may_be_misquoted]
    if not misquoted:
        return
    problems = [state.saved_problem(key) for key in state.problem_keys()]
    saved = {
        item.id: item
        for item in [*problems, *materialize_state.known_items()]
        if item is not None
    }
    for note in misquoted:
        item = saved.get(str(note.properties.get("id")))
        if item is None:
            continue
        try:
            handbook.refresh(item, previous=item, path=note.path)
        except HandbookError:
            continue  # half-edited; whoever reads it next will say so


def _publish(output_root: Path, items: list[KnowledgeItem]) -> _Derived:
    """Write everything that follows from the items alone -- graph export,
    notebook, learning history -- under ``output_root``. It reads nothing
    but its arguments and the learning history already in ``output_root``,
    which is what makes it possible to check (:func:`_is_deterministic`).
    """
    problems = [item for item in items if isinstance(item, Problem)]
    others = [item for item in items if not isinstance(item, Problem)]
    others.sort(key=lambda item: (item.kind, item.slug, item.id))

    graph = GraphBuilder(problems).build()
    _export_graph(output_root, graph)
    notebook_pages = compile_notebook_pages(output_root, problems, graph)

    site_items = problems + others
    site_graph = GraphBuilder(site_items).build()
    evolution_log = EvolutionLog(output_root)
    evolution = LearningEvolutionEngine(evolution_log).evolve(site_items, site_graph)
    notebook_site = build_notebook_site(
        output_root, site_items, site_graph, evolution=evolution_log
    )
    return _Derived(
        graph=graph,
        notebook_pages=notebook_pages,
        notebook_site=notebook_site,
        evolution=evolution,
    )


def _is_deterministic(vault_root: Path) -> bool:
    """Derive everything again, from what is on disk now, into an empty
    folder -- and compare every file with the vault's own copy.

    Only meaningful right after a rebuild: a vault that has been synced
    many times has a longer learning history than one replayed in one go.
    """
    with TemporaryDirectory() as scratch:
        _publish(Path(scratch), load_vault(vault_root).items)
        return all(
            (vault_root / path.relative_to(scratch)).read_bytes() == path.read_bytes()
            for path in Path(scratch).rglob("*")
            if path.is_file()
        )


def _export_graph(vault_root: Path, graph: KnowledgeGraph) -> None:
    """Persist the rebuilt graph as JSON alongside the vault's other
    ``.handbook`` bookkeeping, so ``cp-handbook status`` (or any future
    tool) can inspect graph structure without rebuilding it itself.
    """
    atomic_write(vault_root / _GRAPH_EXPORT_RELATIVE_PATH, graph.export_json())


def load_current_graph(vault_root: Path) -> KnowledgeGraph:
    """The *current* :class:`KnowledgeGraph` of ``vault_root``, with
    everything its notes say -- read-only: no Codeforces call, no new
    materialization, no write.

    The same items ``run_sync``/``run_rebuild`` publish, just without
    re-running :class:`~handbook.materialize.engine.MaterializationEngine`
    -- a read-only caller (the ``canvas`` CLI command, for one) must never
    have the side effect of materializing new items into the vault just
    from looking at it. Rebuilding this is cheap enough (see
    ``docs/ARCHITECTURE_NOTES_MATERIALIZATION.md``'s performance notes)
    that there's no separate cache to keep in sync here.
    """
    return GraphBuilder(load_vault(vault_root).items).build()
