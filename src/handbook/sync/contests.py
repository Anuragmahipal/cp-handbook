"""One contest and its note: what it's called, and which problems were in it.

A submission says no more about a contest than its number, so that's what
its note is materialized under: "1520". Two things are added here, both
kept up with on every sync:

* **What Codeforces knows about it**: its real name, when it was, how long
  it took. That's asked for once per contest (:func:`learn_contests`) and
  then remembered in :class:`~handbook.sync.state.SyncState`.
* **Its problems**, in order, each linked to its note. One that's tried
  later joins the list then.

A contest has one note. Earlier versions wrote two, a numbered one that
everything linked to and one under the real name that nothing did, and
somebody may have written a third themselves. :class:`ContestNotes` keeps
the one with something typed in it. The other goes to
``.handbook/removed/`` -- after its text, if it has any too, was added to
the first.
"""

from __future__ import annotations

import re
from collections.abc import Iterable
from dataclasses import dataclass, field

from handbook.exceptions import NoteError, StorageError
from handbook.handbook import Handbook
from handbook.materialize import MaterializeState
from handbook.models import Contest, Problem, Relation, RelationType
from handbook.models.enums import ContestType
from handbook.notes import Note
from handbook.sync.codeforces import CodeforcesClient, CodeforcesError
from handbook.sync.mapping import build_contest_item
from handbook.sync.state import SyncState
from handbook.sync.vault import Vault
from handbook.utils.slug import note_slug
from handbook.utils.wikilinks import wikilink

_FIRST_GYM_ID = 100_000
"""Contests from this number up are gym contests. Codeforces lists those
separately."""

_CONTEST_URL = re.compile(r"codeforces\.com/(?:contest|gym)/(?P<id>\d+)/?$")


def learn_contests(
    state: SyncState, client: CodeforcesClient, contest_ids: Iterable[int]
) -> list[str]:
    """Look up every contest in ``contest_ids`` that isn't known yet.

    Best effort: the notes can do without. Returns what went wrong, if
    anything did, in words for the person running the sync. Those contests
    are asked for again next time.
    """
    unknown = {n for n in contest_ids if not state.knows_contest(str(n))}
    warnings: list[str] = []
    for gym in (False, True):
        wanted = {n for n in unknown if (n >= _FIRST_GYM_ID) == gym}
        if not wanted:
            continue
        try:
            listed = {c.id: c for c in client.fetch_contests(gym=gym)}
        except (CodeforcesError, ValueError, KeyError, TypeError) as error:
            warnings.append(
                f"Codeforces didn't send the names of its contests ({error}). New "
                "ones go by their number until the next sync."
            )
            continue
        for number in wanted:
            contest = listed.get(number)
            known = build_contest_item(contest) if contest is not None else None
            state.remember_contest(str(number), known)
    return warnings


@dataclass(slots=True)
class ContestChanges:
    """What one run did to the vault's contests."""

    updated: list[Contest] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)


class ContestNotes:
    """Keeps the vault's contest notes in step with what was synced."""

    def __init__(
        self,
        handbook: Handbook,
        state: SyncState,
        materialized: MaterializeState,
        vault: Vault,
    ) -> None:
        self._handbook = handbook
        self._state = state
        self._materialized = materialized
        self._vault = vault
        self._filed = {item.id for item in materialized.known_items()}
        self._changes = ContestChanges()

    def bring_up_to_date(self) -> ContestChanges:
        """Go over every contest there is a problem of."""
        problems: dict[str, list[Problem]] = {}
        for problem in self._vault.problems:
            key = (problem.contest_id or problem.contest).strip()
            problems.setdefault(key, []).append(problem)
        for key, tried in problems.items():
            saved = self._materialized.get(note_slug(key))
            if isinstance(saved, Contest):
                self._bring_up_to_date(key, saved, tried)
        return self._changes

    def _bring_up_to_date(
        self, key: str, saved: Contest, problems: list[Problem]
    ) -> None:
        known = self._state.contest(key)
        home = self._vault.notes.get(saved.id)
        written_from, others = saved, self._other_notes(key, saved, known)
        for contest, note in others:
            generated = self._as_generated(contest, note, known, saved)
            typed = self._handbook.typed_into(note, generated)
            if home is None or not self._handbook.typed_into(home, written_from):
                if home is not None:
                    self._handbook.set_aside(home)
                home, written_from = note, generated
            elif not typed:
                self._handbook.set_aside(note)
            elif known is None:
                return  # two notes with text in them, and no telling them apart
            else:
                home = self._joined(home, note, typed)

        item = self._with_everything_known(key, saved, known, problems)
        if item == saved and not others:
            return
        path = home.path if home is not None else None
        longer = item.model_copy(update={"title": _with_key(item, key)})
        for candidate in (item, longer):
            try:
                self._handbook.refresh(candidate, previous=written_from, path=path)
            except StorageError as error:
                problem: Exception = error  # the name is taken, so try the longer one
                continue
            except NoteError as error:
                problem = error
                break
            self._materialized.remember(note_slug(key), candidate)
            self._changes.updated.append(candidate)
            return
        where = home.relative_path if home is not None else f"Contests/{key}"
        self._changes.warnings.append(f"{where} {problem}")

    def _with_everything_known(
        self, key: str, saved: Contest, known: Contest | None, problems: list[Problem]
    ) -> Contest:
        linked = [
            Relation(
                target=problem.id, type=RelationType.CONTAINS, label=self._link(problem)
            )
            for problem in sorted(problems, key=_in_reading_order)
        ]
        update: dict[str, object] = {"problems": linked}
        if known is not None:
            if saved.title != _with_key(known, key):  # which it has for a reason
                update["title"] = known.title
            update["aliases"] = [key]
            for name in ("contest_type", "start_time", "duration_minutes", "url"):
                update[name] = getattr(known, name)
        return saved.model_copy(update=update)

    def _link(self, problem: Problem) -> str:
        """A link to the problem's note that reads "B. Ordinary Numbers"."""
        index = f"{problem.index}. " if problem.index != "?" else ""
        note = self._vault.notes.get(problem.id)
        if note is None:
            return f"**{index}{problem.title}**"
        path = note.relative_path.removesuffix(".md")
        return wikilink(path, f"{index}{problem.title}")

    # -- more than one note ----------------------------------------------------

    def _other_notes(
        self, key: str, saved: Contest, known: Contest | None
    ) -> list[tuple[Contest, Note]]:
        """The notes about this contest that aren't filed as its note: by
        their link, or by their name."""
        names = {saved.slug, note_slug(key)} | ({known.slug} if known else set())
        found: list[tuple[Contest, Note]] = []
        for item in self._vault.items:
            if not isinstance(item, Contest) or item.id in self._filed:
                continue
            link = _CONTEST_URL.search(item.url)
            if (link["id"] == key) if link else (item.slug in names):
                self._filed.add(item.id)
                found.append((item, self._vault.notes[item.id]))
        return found

    def _as_generated(
        self, contest: Contest, note: Note, known: Contest | None, saved: Contest
    ) -> Contest:
        """What a note under the contest's real name was written from. It
        never listed the problems.

        Earlier versions told rated contests from unrated ones by their
        scoring rules alone, and were often wrong. So of the kinds it could
        have been taken for, it's the one that explains the most of what the
        note says.
        """
        if known is None:
            return saved.model_copy(update={"problems": []})
        candidates = [
            known.model_copy(update={"id": contest.id, "contest_type": kind})
            for kind in (known.contest_type, ContestType.RATED, ContestType.UNRATED)
        ]
        return min(candidates, key=lambda c: len(self._handbook.typed_into(note, c)))

    def _joined(self, home: Note, other: Note, typed: str) -> Note:
        """Add ``typed``, which is all that was typed into ``other``, to
        ``home``, and take ``other`` out of the vault."""
        joined = self._handbook.append(
            home, f"## From {other.relative_path}\n\n{typed}"
        )
        self._handbook.set_aside(other)
        return joined


def _with_key(contest: Contest, key: str) -> str:
    return f"{contest.title} (CF {key})"


def _in_reading_order(problem: Problem) -> tuple[list[tuple[int, str]], str]:
    """A, B, C1, C2, ..., and 2 before 10."""
    parts = re.findall(r"\d+|\D+", problem.index)
    order = [(int(part), "") if part.isdigit() else (-1, part) for part in parts]
    return order, problem.title
