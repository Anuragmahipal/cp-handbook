"""One Codeforces problem and its note: import it, keep it current, repair it.

::

    changes = ProblemNotes(handbook, state).sync(submissions)

For every problem in the fetched submissions, one of these happens:

* **imported** -- there was no note yet, so one is written, along with a
  revision note once the problem is solved.
* **updated** -- Codeforces knows something the note doesn't say: a
  rating assigned after the round, a problem solved at last. Only the
  generated parts of the note change (:meth:`Handbook.refresh`).
* **repaired** -- earlier versions of ``--rebuild-history`` replaced a
  problem's title and metadata with ``Problem 1520A`` and wrote a second
  note under that name. The metadata comes back from Codeforces, and the
  item goes back to its original note.
* nothing, which is the usual case. The file isn't touched.

Throughout, the saved copy in :class:`~handbook.sync.state.SyncState`
means "what the note was last written from". It only moves forward when
the note does, because it is what tells generated text from typed text.
"""

from __future__ import annotations

import re
from collections.abc import Iterable, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from pydantic import ValidationError

from handbook.exceptions import NoteError, StorageError
from handbook.handbook import Handbook
from handbook.models import Platform, Problem, ProblemSource, Submission
from handbook.notes import Note, read_notes
from handbook.sync.codeforces import CFSubmission
from handbook.sync.mapping import build_problem_item, problem_id, topic_name_for_tag
from handbook.sync.note_writer import (
    WrittenNote,
    has_revision_note,
    refresh_revision_note,
    write_revision_note,
)
from handbook.sync.revision_note import RevisionNote, generate_revision_note
from handbook.sync.state import SyncState

_PLACEHOLDER_TITLE = re.compile(r"^Problem (?P<key>\S+)$")
"""The title earlier rebuilds gave every problem, whatever it was called."""

_PROBLEM_URL = re.compile(
    r"codeforces\.com/(?:"
    r"(?:contest|gym)/(?P<contest>\d+)/problem/(?P<index>\w+)"
    r"|problemset/problem/(?P<set_contest>\d+)/(?P<set_index>\w+))"
)
_RESULT_LINE = re.compile(
    r"^> \*\*Result:\*\* (?P<result>✅|❌) \w+  ·  \*\*Attempts:\*\* (?P<attempts>\d+)"
    r"  ·  \*\*Time spent:\*\* (?:(?P<hours>\d+)h ?)?(?:(?P<minutes>\d+)m)?",
    re.MULTILINE,
)

_NOT_SHOWN = {
    "created_at",
    "updated_at",
    "submissions",
    "first_attempted_at",
    "solved_at",
    "verdict_sequence",
}
"""Fields a problem's note doesn't show, or only shows as a date."""


@dataclass(frozen=True, slots=True)
class SyncedProblem:
    """One newly-imported problem: everything the CLI needs to report on it."""

    item: Problem
    vault_path: Path
    note: RevisionNote
    note_paths: WrittenNote


@dataclass(slots=True)
class ProblemChanges:
    """What one run did to the vault's problems."""

    imported: list[SyncedProblem] = field(default_factory=list)
    """Newly solved problems: first seen solved, or solved at last."""
    attempted: list[Problem] = field(default_factory=list)
    """Problems tried for the first time, and not solved yet."""
    updated: list[Problem] = field(default_factory=list)
    repaired: list[Problem] = field(default_factory=list)
    restored: list[Problem] = field(default_factory=list)
    """Problems whose note was missing, and is there again."""
    warnings: list[str] = field(default_factory=list)


class ProblemNotes:
    """Keeps the vault's problem notes in step with the submission history."""

    def __init__(self, handbook: Handbook, state: SyncState) -> None:
        self._handbook = handbook
        self._state = state
        notes, warnings = read_notes(handbook.root, ["Problems"])
        self._notes: dict[str, Note] = {}
        self._leftovers: dict[str, list[Note]] = {}
        self._keyless: dict[str, Note] = {}
        by_id: dict[str, Note] = {}
        for note in notes:
            key, item_id = problem_key_of(note), _note_id(note)
            if item_id:
                by_id.setdefault(item_id, note)
            if key is None:
                self._keyless.setdefault(item_id, note)
            elif placeholder_key(_title(note)) == key:
                self._leftovers.setdefault(key, []).append(note)
            else:
                self._notes.setdefault(key, note)
        self._owner_of_id: dict[str, str] = {}
        for key in state.problem_keys():
            saved = self._intact(key)
            if saved is None:
                continue
            self._owner_of_id[saved.id] = key
            if key in self._notes:  # whether or not it still carries the id
                by_id.setdefault(saved.id, self._notes[key])
        handbook.follow(by_id)
        self._changes = ProblemChanges(warnings=warnings)

    def sync(self, submissions: Sequence[CFSubmission]) -> ProblemChanges:
        """Bring every problem in ``submissions`` up to date.

        The submissions must already be stored in the state: a note always
        shows the full history, not just what this call fetched.
        """
        history = self._state.submissions_by_problem()
        by_problem: dict[str, list[CFSubmission]] = {}
        for submission in submissions:
            by_problem.setdefault(submission.problem.problem_key, []).append(submission)

        fetched = [(key, _spokesman(batch)) for key, batch in by_problem.items()]
        # Solved problems first, each in the order it happened -- so of two
        # problems with the same title, the earlier solve keeps the short one.
        fetched.sort(key=lambda entry: (not entry[1].accepted, entry[1].creation_time))
        for key, submission in fetched:
            item = build_problem_item(submission, submission_history=history[key])
            self._sync_one(key, submission, item)
        self._clear_leftovers(history)
        return self._changes

    def rebuild(self) -> ProblemChanges:
        """Work every problem out again from the saved copies and the
        stored submissions, without asking Codeforces, and bring its note
        in line. A note that has gone missing is written again."""
        history = self._state.submissions_by_problem()
        for key in dict.fromkeys([*self._state.problem_keys(), *history]):
            submissions = history.get(key, [])
            saved = self._intact(key)
            if saved is None:
                self._settle(key, self._offline(key, submissions), submissions)
                continue
            item = _updated(saved, submissions=submissions) if submissions else saved
            if self._handbook.note_path(saved.id) is None:
                written = self._write(key, item)
                if self._handbook.note_path(written.id) is not None:
                    self._changes.restored.append(written)
            elif _shown(item) != _shown(saved):
                if self._refresh(key, item, previous=saved) is not None:
                    self._changes.updated.append(item)
        self._clear_leftovers(history)
        return self._changes

    # -- one problem ---------------------------------------------------------

    def _intact(self, key: str) -> Problem | None:
        """The saved copy, unless an earlier rebuild emptied it."""
        saved = self._state.saved_problem(key)
        if saved is None or placeholder_key(saved.title) == key:
            return None
        return saved

    def _sync_one(self, key: str, submission: CFSubmission, fetched: Problem) -> None:
        saved = self._intact(key)
        is_new = not self._state.has_problem(key)
        changed = False
        if saved is None:
            item = self._settle(key, fetched, fetched.submissions)
        else:
            item = _brought_up_to_date(saved, fetched, submission)
            changed = _shown(item) != _shown(saved)
            if changed and self._refresh(key, item, previous=saved) is None:
                return

        if submission.accepted:
            root = self._handbook.root
            note = generate_revision_note(item, submission, item.submissions)
            # The JSON record outlives a revision note its owner deleted, so a
            # solved problem without one has never had a revision note at all.
            if not has_revision_note(root, item.id):
                self._changes.imported.append(
                    SyncedProblem(
                        item=item,
                        vault_path=self._handbook.note_path(item.id) or root,
                        note=note,
                        note_paths=write_revision_note(root, note),
                    )
                )
                return
            # The solve that was fetched may be a later one than the first.
            first_solved = {"solved_at": item.solved_at}
            refresh_revision_note(root, note.model_copy(update=first_solved))
        elif is_new:
            self._changes.attempted.append(item)
            return
        if changed:
            self._changes.updated.append(item)

    def _settle(
        self, key: str, item: Problem, submissions: list[Submission]
    ) -> Problem:
        """Find a problem's note, or give it one.

        For a problem without a usable saved copy: a new one, one that lost
        its title to an earlier rebuild, or one of a whole vault whose
        ``.handbook`` folder went missing.
        """
        if self._state.has_problem(key):
            self._changes.repaired.append(item)
        note = self._notes.get(key) or self._keyless.get(item.id)
        if note is not None:
            return self._adopt(key, note, item)
        for leftover in self._leftovers.get(key, []):
            # The original note is gone, so the leftover becomes the real one.
            item = item.model_copy(update={"id": self._own_id(key, leftover, item)})
            previous = _left_behind(key, submissions, leftover)
            return self._refresh(key, item, previous=previous, note=leftover) or item
        return self._write(key, item)

    def _adopt(self, key: str, note: Note, item: Problem) -> Problem:
        """Make an existing note the home of ``item``. Whatever the note
        says stays; only what it leaves blank is filled in."""
        with_key = _with_key(item.title, key)
        title = with_key if _title(note) == with_key else item.title
        item = item.model_copy(
            update={"id": self._own_id(key, note, item), "title": title}
        )
        previous = _as_written(note, item)
        refreshed = self._refresh(key, item, previous=previous, note=note)
        if refreshed is None:
            # Half-edited, say. Remembering what it was written from, rather
            # than what it should say, is what lets a later run catch up.
            self._remember(key, previous)
            return previous
        return refreshed

    def _own_id(self, key: str, note: Note, item: Problem) -> str:
        """The id a problem goes by: the one its note carries, so everything
        that refers to it still does -- unless that id is another problem's,
        because the note started out as a copy of that one's."""
        note_id = _note_id(note)
        if not note_id or self._owner_of_id.get(note_id, key) != key:
            return item.id
        return note_id

    def _remember(self, key: str, item: Problem) -> None:
        self._state.remember_problem(key, item)
        self._owner_of_id[item.id] = key

    def _write(self, key: str, item: Problem) -> Problem:
        """Write a new note.

        Codeforces problem titles are not globally unique -- two different
        contests can each have a problem called "Sum" or "Array". The
        common case (a genuinely new title) stores exactly as-is; only a
        real collision pays the cost of a rename, using ``key`` (globally
        unique by construction) to guarantee the retry succeeds. The same
        goes for a title that is nothing but symbols, which gives no usable
        file name.
        """
        for candidate in (item, _titled_with_key(item, key)):
            try:
                self._handbook.create(candidate)
            except StorageError as error:
                problem = error
                continue
            self._remember(key, candidate)
            return candidate
        self._changes.warnings.append(f"No note for {item.title}: {problem}")
        self._remember(key, item)
        return item

    def _refresh(
        self, key: str, item: Problem, *, previous: Problem, note: Note | None = None
    ) -> Problem | None:
        """Update the note, and the saved copy along with it. ``None`` if
        the note had to be left as it is."""
        path = note.path if note else self._handbook.note_path(previous.id)
        for candidate in (item, _titled_with_key(item, key)):
            try:
                self._handbook.refresh(candidate, previous=previous, path=path)
            except StorageError as error:
                problem: Exception = error  # the name is taken, so try the longer one
                continue
            except NoteError as error:
                problem = error
                break
            self._remember(key, candidate)
            return candidate
        self._changes.warnings.append(f"{self._relative(path)} {problem}")
        return None

    def _offline(self, key: str, submissions: list[Submission]) -> Problem:
        """Everything known about a problem without its metadata: what its
        original note says, if there is one, or just its key."""
        item = _from_key(key, submissions)
        note = self._notes.get(key)
        return _filled_from(note, item) if note is not None else item

    def _clear_leftovers(self, history: dict[str, list[Submission]]) -> None:
        """Take away the ``Problem 1520A`` notes an earlier rebuild left
        behind -- but only those nobody has written in."""
        for key, leftovers in self._leftovers.items():
            saved = self._intact(key)
            home = self._handbook.note_path(saved.id) if saved is not None else None
            if home is None:
                continue
            for note in leftovers:
                if not note.path.exists() or note.path == home:
                    continue
                written = _left_behind(key, history.get(key, []), note)
                if self._handbook.typed_into(note, written):
                    self._changes.warnings.append(
                        f"{note.relative_path} is a leftover copy of "
                        f"{self._relative(home)}, but you've written in it, so it was "
                        "left alone. Move over what you need, then delete it."
                    )
                else:
                    self._handbook.set_aside(note)

    def _relative(self, path: Path | None) -> str:
        if path is None:
            return "A problem note"
        return path.relative_to(self._handbook.root).as_posix()


def placeholder_key(title: str) -> str | None:
    """The problem key in a title like ``Problem 1520A``, or ``None``."""
    match = _PLACEHOLDER_TITLE.match(title)
    return match["key"] if match else None


def problem_key_of(note: Note) -> str | None:
    """Which Codeforces problem a note is about, e.g. ``"1520F1"``, going by
    its properties. ``None`` if it doesn't say, or isn't about one.

    A placeholder's title is trusted over its link and index: the version
    that wrote it got those two wrong for problems like ``1520F1``.
    """
    properties = note.properties
    platform = str(properties.get("platform") or "Codeforces").strip().lower()
    if platform not in ("codeforces", "cf"):
        return None
    contest_id = _text(properties.get("contest_id"))
    named = placeholder_key(_title(note))
    if named and (named.startswith(contest_id) if contest_id else "-" in named):
        return named
    link = _PROBLEM_URL.search(_text(properties.get("url")))
    if link is not None:
        return (link["contest"] or link["set_contest"]) + (
            link["index"] or link["set_index"]
        )
    index, contest = _text(properties.get("index")), _text(properties.get("contest"))
    if contest_id and index:
        return f"{contest_id}{index}"
    return f"{contest}-{index}" if contest and index else None


# -- building one problem from what is known -------------------------------------


def _spokesman(batch: Iterable[CFSubmission]) -> CFSubmission:
    """The submission a problem's note speaks from: the first accepted one,
    or the latest attempt if none was."""
    ordered = sorted(batch, key=lambda s: s.creation_time_seconds)
    return next((s for s in ordered if s.accepted), ordered[-1])


def _brought_up_to_date(
    saved: Problem, fetched: Problem, submission: CFSubmission
) -> Problem:
    """``saved`` with whatever Codeforces has newer.

    Its id and title stay, since those are what the note is filed under.
    A field Codeforces sends back empty isn't news either: a rating that
    was known once is still the rating.
    """
    update: dict[str, Any] = {"submissions": fetched.submissions}
    for name in ("rating", "difficulty", "url"):
        if getattr(fetched, name):
            update[name] = getattr(fetched, name)
    if fetched.tags and set(fetched.tags) != set(saved.tags):
        update["tags"] = fetched.tags
        update["algorithms"] = fetched.algorithms
    # How it was solved, and how long it took, is a fact about one specific
    # submission. If that one wasn't fetched this time, this isn't about it.
    solving = next((s for s in fetched.submissions if s.accepted), None)
    if solving is None or solving.id == submission.id:
        update["source"] = fetched.source
        update["time_spent_minutes"] = fetched.time_spent_minutes
    return _updated(saved, **update)


def _updated(problem: Problem, **update: Any) -> Problem:
    """A validated copy, so everything that follows from the submissions is
    worked out again."""
    values = {name: getattr(problem, name) for name in type(problem).model_fields}
    return Problem.model_validate(values | update)


def _shown(problem: Problem) -> dict[str, Any]:
    return problem.model_dump(exclude=_NOT_SHOWN)


def _as_written(note: Note, item: Problem) -> Problem:
    """The item ``note`` was generated from, as far as the note itself can
    tell: ``item``, except for what the note leaves blank and for the
    result it prints."""
    update: dict[str, Any] = {}
    for name, value in note.properties.items():
        known = Problem.model_fields.get(name)
        if known is not None and not known.is_required() and value in (None, "", []):
            update[name] = known.get_default(call_default_factory=True)
    if "tags" in update:
        update["algorithms"] = []
    return item.model_copy(update=update | _printed_result(note))


def _printed_result(note: Note) -> dict[str, Any]:
    """The outcome in a note's Quick Facts, as problem fields."""
    printed = _RESULT_LINE.search(note.body)
    if printed is None:
        return {}
    timed = printed["hours"] is not None or printed["minutes"] is not None
    minutes = int(printed["hours"] or 0) * 60 + int(printed["minutes"] or 0)
    return {
        "solved": printed["result"] == "✅",
        "attempts": int(printed["attempts"]),
        "time_spent_minutes": minutes if timed else None,
    }


def _filled_from(note: Note, item: Problem) -> Problem:
    """``item`` with the metadata its own note still has."""
    found = {
        name: note.properties.get(name)
        for name in ("url", "rating", "difficulty", "source", "tags")
    }
    found["title"] = _title(note) or _heading(note)
    found["time_spent_minutes"] = _printed_result(note).get("time_spent_minutes")
    if isinstance(found["tags"], list):
        found["algorithms"] = [topic_name_for_tag(str(tag)) for tag in found["tags"]]
    for name, value in found.items():
        if value in (None, "", []):
            continue
        try:
            item = _updated(item, **{name: value})
        except ValidationError:
            continue  # not something the note could have been generated with
    return item


def _from_key(key: str, submissions: list[Submission]) -> Problem:
    """A problem of which only the key and the submissions are left."""
    contest_id = str(submissions[0].contest_id) if submissions else ""
    if contest_id and key.startswith(contest_id):
        contest, index = contest_id, key.removeprefix(contest_id)
        url = f"https://codeforces.com/contest/{contest}/problem/{index}"
    else:
        contest_id, url = "", ""
        contest, _, index = key.rpartition("-")
    return Problem(
        id=problem_id(key),
        title=f"Problem {key}",
        platform=Platform.CODEFORCES,
        contest=contest or "gym",
        index=index or key,
        contest_id=contest_id or None,
        url=url,
        submissions=submissions,
    )


def _left_behind(key: str, submissions: list[Submission], note: Note) -> Problem:
    """What an earlier rebuild generated the leftover ``note`` from, wrong
    index and link included. (For ``1520F1`` it wrote index ``A`` and a
    link ending in ``/1``.) It never knew how long a problem took."""
    contest_id = submissions[0].contest_id if submissions else None
    last = key[-1]
    url = f"https://codeforces.com/contest/{contest_id}/problem/{last}"
    return Problem(
        id=_note_id(note) or problem_id(key),
        title=f"Problem {key}",
        platform=Platform.CODEFORCES,
        contest=str(contest_id) if contest_id is not None else "gym",
        index=last if last.isalpha() else "A",
        contest_id=str(contest_id) if contest_id is not None else None,
        url=url if contest_id else "",
        source=ProblemSource.PRACTICE,
    ).model_copy(update=_printed_result(note) | {"time_spent_minutes": None})


def _with_key(title: str, key: str) -> str:
    return f"{title} (CF {key})"


def _titled_with_key(item: Problem, key: str) -> Problem:
    return item.model_copy(update={"title": _with_key(item.title, key)})


def _title(note: Note) -> str:
    return _text(note.properties.get("title"))


def _heading(note: Note) -> str:
    """The note's own ``# 🧩 Title`` line, without the emoji."""
    match = re.search(r"^# (?:🧩 )?(?P<title>.+)$", note.body, re.MULTILINE)
    return match["title"].strip() if match else ""


def _note_id(note: Note) -> str:
    return _text(note.properties.get("id"))


def _text(value: Any) -> str:
    return "" if value is None else str(value).strip()
