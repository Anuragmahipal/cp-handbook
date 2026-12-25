"""Sync state: what's already been imported into a specific vault.

Tracks four things, all scoped to one vault:

1. Which Codeforces submission ids have already been imported, so
   ``cp-handbook sync`` is safe to run repeatedly without ever creating
   a duplicate note for the same submission.
2. Every previously-synced ``Problem``, serialized in full -- so the
   knowledge graph can be rebuilt over *everything* known so far on
   each run, not just this run's new items. Each one is kept exactly as
   its Markdown note was last written from it, which is what lets a later
   run tell generated text from typed text (see
   :mod:`handbook.notes.refresh`).
3. Every ``Submission`` record (accepted or not) -- the raw historical
   data from which all derived facts (attempt counts, solve times,
   streaks) are computed.
4. What Codeforces said about each contest, so it's asked only once.

Persisted as plain JSON at ``<vault_root>/.handbook/sync/state.json``,
the same "small JSON file, atomic write" convention
:class:`~handbook.core.index.StorageIndex` already established for
storage's own bookkeeping.
"""

from __future__ import annotations

import json
from collections import defaultdict
from datetime import datetime
from pathlib import Path

from handbook.models import Contest, KnowledgeItem, Problem, Submission
from handbook.utils.filesystem import atomic_write

_STATE_RELATIVE_PATH = Path(".handbook") / "sync" / "state.json"


class SyncState:
    """One vault's Codeforces sync bookkeeping."""

    def __init__(self, vault_root: Path) -> None:
        self._path = vault_root / _STATE_RELATIVE_PATH
        self.handle: str | None = None
        self.last_synced_at: datetime | None = None
        self._imported_submission_ids: set[int] = set()
        self._items_by_problem_key: dict[str, dict] = {}
        self._submissions_by_id: dict[int, dict] = {}
        self._contests: dict[str, dict | None] = {}
        self._load()

    def _load(self) -> None:
        if not self._path.exists():
            return
        raw = json.loads(self._path.read_text(encoding="utf-8"))
        self.handle = raw.get("handle")
        last_synced = raw.get("last_synced_at")
        self.last_synced_at = (
            datetime.fromisoformat(last_synced) if last_synced else None
        )
        self._imported_submission_ids = set(raw.get("imported_submission_ids", []))
        self._items_by_problem_key = raw.get("items", {})
        # v2: full submission records
        self._submissions_by_id = {
            int(k): v for k, v in raw.get("submissions", {}).items()
        }
        self._contests = raw.get("contests", {})

    def save(self) -> None:
        payload = {
            "version": 2,
            "handle": self.handle,
            "last_synced_at": (
                self.last_synced_at.isoformat() if self.last_synced_at else None
            ),
            "imported_submission_ids": sorted(self._imported_submission_ids),
            "items": self._items_by_problem_key,
            "submissions": self._submissions_by_id,
            "contests": self._contests,
        }
        atomic_write(self._path, json.dumps(payload, indent=2, ensure_ascii=False))

    # -- submission dedup -------------------------------------------------
    def has_imported(self, submission_id: int) -> bool:
        """Has this exact Codeforces submission id already been processed?"""
        return submission_id in self._imported_submission_ids

    def mark_imported(self, submission_id: int) -> None:
        """Record that this submission id has been processed."""
        self._imported_submission_ids.add(submission_id)

    def imported_count(self) -> int:
        return len(self._imported_submission_ids)

    # -- full submission storage ------------------------------------------
    def store_submission(self, submission: Submission) -> None:
        """Persist a full submission record."""
        self._submissions_by_id[submission.id] = submission.to_dict()
        self.mark_imported(submission.id)

    def get_submission(self, submission_id: int) -> Submission | None:
        """Retrieve a previously stored submission by id."""
        data = self._submissions_by_id.get(submission_id)
        if data is None:
            return None
        return Submission.from_dict(data)

    def all_submissions(self) -> list[Submission]:
        """Every stored submission, in chronological order."""
        subs = [Submission.from_dict(d) for d in self._submissions_by_id.values()]
        return sorted(subs, key=lambda s: s.creation_time_seconds)

    def submissions_by_problem(self) -> dict[str, list[Submission]]:
        """Every stored submission, grouped by problem key, each group in
        chronological order."""
        grouped: dict[str, list[Submission]] = defaultdict(list)
        for submission in self.all_submissions():
            grouped[submission.problem_key].append(submission)
        return dict(grouped)

    def submissions_for_problem(self, problem_key: str) -> list[Submission]:
        """All submissions for a specific problem, in chronological order."""
        return [
            s for s in self.all_submissions() if s.problem_key == problem_key
        ]

    # -- problem tracking -------------------------------------------------
    def has_problem(self, problem_key: str) -> bool:
        return problem_key in self._items_by_problem_key

    def remember_problem(self, problem_key: str, item: Problem) -> None:
        """Serialize ``item`` so the graph can be rebuilt later. ``item``
        must be what the problem's note was just written from."""
        self._items_by_problem_key[problem_key] = item.model_dump(mode="json")

    def saved_problem(self, problem_key: str) -> Problem | None:
        """The problem as its note was last written -- unlike
        :meth:`known_items`, without the submissions that came in since."""
        raw = self._items_by_problem_key.get(problem_key)
        return Problem.model_validate(raw) if raw is not None else None

    def problem_keys(self) -> list[str]:
        return list(self._items_by_problem_key)

    def problem_ids(self) -> dict[str, str]:
        """The id of every remembered problem, by problem key."""
        return {key: raw["id"] for key, raw in self._items_by_problem_key.items()}

    def known_items(self) -> list[KnowledgeItem]:
        """Rehydrate every remembered problem into a :class:`Problem`."""
        submissions = self.submissions_by_problem()
        result: list[KnowledgeItem] = []
        for key, raw in self._items_by_problem_key.items():
            try:
                # Rehydrate submissions from the separate submission store
                subs = submissions.get(key)
                raw_with_subs = dict(raw)
                if subs:
                    raw_with_subs["submissions"] = [s.to_dict() for s in subs]
                result.append(Problem.model_validate(raw_with_subs))
            except Exception:
                # Best-effort: skip corrupted entries rather than crash
                continue
        return result

    # -- contests ---------------------------------------------------------
    def remember_contest(self, contest_id: str, contest: Contest | None) -> None:
        """Keep what Codeforces said about a contest -- ``None`` if it
        doesn't list it, which is worth knowing too."""
        self._contests[contest_id] = contest and contest.model_dump(mode="json")

    def knows_contest(self, contest_id: str) -> bool:
        """Has Codeforces been asked about this contest?"""
        return contest_id in self._contests

    def contest(self, contest_id: str) -> Contest | None:
        """What Codeforces said about a contest, if it said anything."""
        raw = self._contests.get(contest_id)
        return Contest.model_validate(raw) if raw is not None else None

    def recount_imported(self) -> None:
        """Make the set of imported submission ids match the submissions
        that are actually stored.

        Used by ``--rebuild-history``. An id without a stored record (from
        a version that only kept ids, or a damaged file) is forgotten, so
        the next sync fetches that submission again.
        """
        self._imported_submission_ids = set(self._submissions_by_id)

    def problem_count(self) -> int:
        return len(self._items_by_problem_key)
