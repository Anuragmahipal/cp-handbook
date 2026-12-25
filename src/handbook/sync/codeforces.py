"""Codeforces API client: fetches submissions via the public API.

Talks to ``https://codeforces.com/api/{method}`` over a plain HTTP GET --
no API key is needed for the read-only, per-user endpoint this package
uses (``user.status``). The actual HTTP call is a single injectable
:data:`Transport` function, so tests exercise the full parsing logic
against a canned response with zero real network access -- see
``tests/test_sync_codeforces.py``.
"""

from __future__ import annotations

import json
import time
import urllib.request
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime, timezone
from urllib.parse import urlencode

_BASE_URL = "https://codeforces.com/api"
_USER_AGENT = "cp-handbook-sync/0.1"


class CodeforcesError(Exception):
    """Base class for every error this client raises."""


class CodeforcesAPIError(CodeforcesError):
    """The API responded, but with ``{"status": "FAILED", ...}``.

    Covers things like an unknown handle -- the request reached
    Codeforces fine, Codeforces just said no.
    """


class CodeforcesTransportError(CodeforcesError):
    """The HTTP request itself failed: network, timeout, DNS, etc."""


Transport = Callable[[str], bytes]
"""A function from a fully-built request URL to the raw response body.

The seam this client is built around: production code never sees
anything but :class:`_WebTransport`, while tests supply a fake that
returns canned JSON bytes for a given URL -- no real network access,
and no need to monkeypatch ``urllib`` globally.
"""

_SECONDS_BETWEEN_REQUESTS = 2.0
"""What https://codeforces.com/apiHelp asks for. Anything faster is
answered with "Call limit exceeded"."""


class _WebTransport:
    """A plain HTTP GET, no sooner than Codeforces allows the next one."""

    def __init__(self) -> None:
        self._next_at = 0.0

    def __call__(self, url: str) -> bytes:
        time.sleep(max(0.0, self._next_at - time.monotonic()))
        request = urllib.request.Request(url, headers={"User-Agent": _USER_AGENT})
        try:
            with urllib.request.urlopen(request, timeout=15) as response:  # noqa: S310
                return response.read()
        except OSError as exc:
            raise CodeforcesTransportError(f"Request to {url} failed: {exc}") from exc
        finally:
            self._next_at = time.monotonic() + _SECONDS_BETWEEN_REQUESTS


@dataclass(frozen=True, slots=True)
class CFProblem:
    """A Codeforces ``Problem`` object, as embedded in a submission.

    See https://codeforces.com/apiHelp/objects#Problem.
    """

    contest_id: int | None
    problemset_name: str | None
    index: str
    name: str
    type: str
    rating: int | None
    tags: tuple[str, ...]

    @property
    def problem_key(self) -> str:
        """A stable identity for this problem, e.g. ``"1868A"``.

        Falls back to the problemset name for gym/problemset-only
        problems that have no ``contest_id``, so every problem still
        gets a usable dedup key.
        """
        if self.contest_id is not None:
            return f"{self.contest_id}{self.index}"
        return f"{self.problemset_name or 'gym'}-{self.index}"

    @property
    def url(self) -> str:
        """The problem's page on codeforces.com, or ``""`` if it has no contest."""
        if self.contest_id is None:
            return ""
        return f"https://codeforces.com/contest/{self.contest_id}/problem/{self.index}"


@dataclass(frozen=True, slots=True)
class CFContest:
    """A Codeforces ``Contest`` object from the ``contest.list`` API.

    See https://codeforces.com/apiHelp/objects#Contest.
    """

    id: int
    name: str
    type: str
    phase: str
    frozen: bool
    duration_seconds: int
    start_time_seconds: int | None
    relative_time_seconds: int | None
    prepared_by: str | None
    website_url: str | None
    description: str | None
    difficulty: int | None
    kind: str | None
    icpc_region: str | None
    country: str | None
    city: str | None
    season: str | None

    @property
    def url(self) -> str:
        return f"https://codeforces.com/contest/{self.id}"

    @property
    def start_time(self) -> datetime | None:
        if self.start_time_seconds is None:
            return None
        return datetime.fromtimestamp(self.start_time_seconds, tz=timezone.utc)

    @property
    def duration_minutes(self) -> int:
        return self.duration_seconds // 60


@dataclass(frozen=True, slots=True)
class CFSubmission:
    """A Codeforces ``Submission`` object: one judged attempt at a problem.

    See https://codeforces.com/apiHelp/objects#Submission. Only the
    fields this package actually uses are kept -- ``author`` is
    flattened down to just ``participant_type``.
    """

    id: int
    contest_id: int | None
    creation_time: datetime
    creation_time_seconds: int
    """Unix timestamp (seconds since epoch) when the submission was created.
    Stored alongside ``creation_time`` so the domain layer can use
    the raw integer for deterministic sorting and id generation."""
    relative_time_seconds: int | None
    problem: CFProblem
    verdict: str | None
    participant_type: str | None
    programming_language: str
    time_consumed_ms: int
    """Time consumed by the solution in milliseconds."""
    memory_consumed_bytes: int
    """Memory consumed by the solution in bytes."""
    passed_test_count: int
    """Number of tests passed before the verdict was reached."""

    @property
    def accepted(self) -> bool:
        return self.verdict == "OK"


class CodeforcesClient:
    """Minimal read-only client for the public Codeforces API."""

    def __init__(
        self, *, transport: Transport | None = None, base_url: str = _BASE_URL
    ) -> None:
        self._transport = transport or _WebTransport()
        self._base_url = base_url

    def fetch_submissions(
        self, handle: str, *, count: int = 10_000, from_index: int = 1
    ) -> list[CFSubmission]:
        """Every submission by ``handle`` (any verdict), newest first.

        This is the one call the whole sync pipeline is built on:
        fetching everything (not just accepted submissions) lets the
        pipeline also count failed attempts before an eventual AC,
        without a second round-trip.

        Raises:
            CodeforcesAPIError: if the API reports failure (e.g. an
                unknown handle).
            CodeforcesTransportError: if the HTTP request fails outright.
        """
        query = urlencode({"handle": handle, "from": from_index, "count": count})
        url = f"{self._base_url}/user.status?{query}"
        raw = self._transport(url)
        payload = json.loads(raw)
        if payload.get("status") != "OK":
            raise CodeforcesAPIError(
                payload.get("comment") or "Codeforces API request failed."
            )
        return [self._parse_submission(item) for item in payload["result"]]

    def fetch_contests(self, *, gym: bool = False) -> list[CFContest]:
        """All contests from Codeforces ``contest.list`` API.

        Returns contests in reverse chronological order (newest first).
        With ``gym=True`` those are the gym contests, and *only* those --
        see https://codeforces.com/apiHelp/methods#contest.list.

        Raises:
            CodeforcesAPIError: if the API reports failure.
            CodeforcesTransportError: if the HTTP request fails outright.
        """
        query = urlencode({"gym": "true" if gym else "false"})
        url = f"{self._base_url}/contest.list?{query}"
        raw = self._transport(url)
        payload = json.loads(raw)
        if payload.get("status") != "OK":
            raise CodeforcesAPIError(
                payload.get("comment") or "Codeforces API request failed."
            )
        return [self._parse_contest(item) for item in payload["result"]]

    @staticmethod
    def _parse_problem(data: dict) -> CFProblem:
        return CFProblem(
            contest_id=data.get("contestId"),
            problemset_name=data.get("problemsetName"),
            index=data["index"],
            name=data["name"],
            type=data.get("type", "PROGRAMMING"),
            rating=data.get("rating"),
            tags=tuple(data.get("tags", ())),
        )

    @classmethod
    def _parse_submission(cls, data: dict) -> CFSubmission:
        author = data.get("author") or {}
        return CFSubmission(
            id=data["id"],
            contest_id=data.get("contestId"),
            creation_time=datetime.fromtimestamp(data["creationTimeSeconds"], tz=timezone.utc),
            creation_time_seconds=data["creationTimeSeconds"],
            relative_time_seconds=data.get("relativeTimeSeconds"),
            problem=cls._parse_problem(data["problem"]),
            verdict=data.get("verdict"),
            participant_type=author.get("participantType"),
            programming_language=data.get("programmingLanguage", ""),
            time_consumed_ms=data.get("timeConsumedMillis", 0),
            memory_consumed_bytes=data.get("memoryConsumedBytes", 0),
            passed_test_count=data.get("passedTestCount", 0),
        )

    @staticmethod
    def _parse_contest(data: dict) -> CFContest:
        return CFContest(
            id=data["id"],
            name=data["name"],
            type=data.get("type", ""),
            phase=data.get("phase", ""),
            frozen=data.get("frozen", False),
            duration_seconds=data.get("durationSeconds", 0),
            start_time_seconds=data.get("startTimeSeconds"),
            relative_time_seconds=data.get("relativeTimeSeconds"),
            prepared_by=data.get("preparedBy"),
            website_url=data.get("websiteUrl"),
            description=data.get("description"),
            difficulty=data.get("difficulty"),
            kind=data.get("kind"),
            icpc_region=data.get("icpcRegion"),
            country=data.get("country"),
            city=data.get("city"),
            season=data.get("season"),
        )
