import json
from pathlib import Path
from urllib.parse import parse_qs, urlparse

import pytest

from handbook import Handbook
from handbook.sync.codeforces import CodeforcesClient


@pytest.fixture
def vault_root(tmp_path: Path) -> Path:
    """A vault root that does not exist yet, to exercise nested creation."""
    return tmp_path / "vault"


@pytest.fixture
def hb(vault_root: Path) -> Handbook:
    return Handbook(root=vault_root)


@pytest.fixture(autouse=True)
def _wide_terminal(monkeypatch):
    """What a command prints is one line per line, however long the path of
    the folder is that the tests run in."""
    monkeypatch.setattr("handbook.sync.cli.console.width", 1000)


@pytest.fixture
def type_into(vault_root: Path):
    """Edit a note the way its owner would: ``type_into("Problems/sum.md",
    old, new)`` replaces ``old``, which has to be there, once. Without
    ``new``, the text is added at the end."""

    def _type_into(note: str, old: str, new: str | None = None) -> None:
        path = vault_root / note
        text = path.read_text(encoding="utf-8")
        if new is None:
            path.write_text(text + old, encoding="utf-8")
            return
        assert old in text, f"{old!r} isn't in {note}"
        path.write_text(text.replace(old, new, 1), encoding="utf-8")

    return _type_into


@pytest.fixture
def cf_submission_payload():
    """Factory for a raw Codeforces ``user.status`` submission dict.

    Matches the shape documented at
    https://codeforces.com/apiHelp/objects#Submission -- used to build
    fake API responses in every ``handbook.sync`` test without a real
    network call.
    """

    def _build(
        *,
        id: int,
        contest_id: int | None = 1000,
        problemset_name: str | None = None,
        index: str = "A",
        name: str = "Sample Problem",
        rating: int | None = 1200,
        tags: tuple[str, ...] = ("implementation",),
        verdict: str | None = "OK",
        creation_time: int = 1_700_000_000,
        relative_time: int | None = 300,
        participant_type: str | None = "CONTESTANT",
        programming_language: str = "GNU C++20",
        time_consumed_ms: int = 30,
        memory_consumed_bytes: int = 1000,
        passed_test_count: int = 10,
    ) -> dict:
        return {
            "id": id,
            "contestId": contest_id,
            "creationTimeSeconds": creation_time,
            "relativeTimeSeconds": relative_time,
            "problem": {
                "contestId": contest_id,
                "problemsetName": problemset_name,
                "index": index,
                "name": name,
                "type": "PROGRAMMING",
                "rating": rating,
                "tags": list(tags),
            },
            "author": {"participantType": participant_type},
            "programmingLanguage": programming_language,
            "verdict": verdict,
            "testset": "TESTS",
            "passedTestCount": passed_test_count,
            "timeConsumedMillis": time_consumed_ms,
            "memoryConsumedBytes": memory_consumed_bytes,
        }

    return _build


@pytest.fixture
def codeforces():
    """Factory for a :class:`CodeforcesClient` that answers like the real one.

    ``codeforces(submissions, contests=[(1520, "Codeforces Round 719")])``
    serves ``user.status`` newest first, and ``contest.list`` the way
    https://codeforces.com/apiHelp/methods#contest.list describes it:
    ``gym=true`` returns gym contests *only*. A contest may say more about
    itself than its number and name (see ``_contest`` below). With
    ``contests=None``, ``contest.list`` is refused. Every requested URL is
    appended to ``client.requests``.
    """

    def _build(
        submissions: list[dict], contests: list[tuple] | None = ()
    ) -> CodeforcesClient:
        requests: list[str] = []

        def _transport(url: str) -> bytes:
            requests.append(url)
            request = urlparse(url)
            if request.path.endswith("/user.status"):
                count = int(parse_qs(request.query)["count"][0])
                newest_first = sorted(
                    submissions, key=lambda s: -s["creationTimeSeconds"]
                )
                return _ok(newest_first[:count])
            if contests is None:
                failed = {"status": "FAILED", "comment": "Call limit exceeded"}
                return json.dumps(failed).encode()
            gym = parse_qs(request.query).get("gym") == ["true"]
            return _ok([_contest(*c) for c in contests if (c[0] >= 100_000) == gym])

        client = CodeforcesClient(transport=_transport)
        client.requests = requests
        return client

    def _contest(
        contest_id: int,
        name: str,
        scoring: str = "CF",
        seconds: int = 7200,
        started: int = 1_620_225_300,
    ) -> dict:
        return {
            "id": contest_id,
            "name": name,
            "type": scoring,
            "phase": "FINISHED",
            "frozen": False,
            "durationSeconds": seconds,
            "startTimeSeconds": started,
        }

    def _ok(result: list[dict]) -> bytes:
        return json.dumps({"status": "OK", "result": result}).encode()

    return _build


_LEGACY_VAULTS = Path(__file__).parent / "legacy_vaults"

LEGACY_CONTESTS = [
    (1520, "Codeforces Round 719 (Div. 3)", "ICPC", 9000, 1_620_225_300),
    (1200, "Codeforces Round 578 (Div. 2)", "CF", 7200, 1_565_526_900),
    (9001, "April Fools Day Contest: 2021", "ICPC", 7200, 1_617_287_700),
]
"""What Codeforces answered when :func:`legacy_vault` was written."""


@pytest.fixture
def legacy_vault(vault_root: Path):
    """Factory: unpack a vault written by commit 83061fd, the last version
    before notes were read back.

    ``healthy`` was synced twice by that version; ``damaged`` went through
    its ``--rebuild-history`` as well, and one more sync after that. Both
    are real output of that code run against a made-up account, except
    that the bookkeeping JSON is minified and most notebook pages are left
    out.
    """

    def _unpack(name: str) -> Path:
        files = json.loads((_LEGACY_VAULTS / f"{name}.json").read_text("utf-8"))
        for relative_path, text in files.items():
            path = vault_root / relative_path
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(text, encoding="utf-8")
        return vault_root

    return _unpack


@pytest.fixture
def legacy_submissions(cf_submission_payload):
    """What Codeforces answers for the account behind :func:`legacy_vault`."""

    def _submission(id, contest_id, index, name, rating, tags, time, **fields):
        return cf_submission_payload(
            id=id,
            contest_id=contest_id,
            index=index,
            name=name,
            rating=rating,
            tags=tags,
            creation_time=time,
            **{"relative_time": 2**31 - 1, "participant_type": "PRACTICE"} | fields,
        )

    live = {"participant_type": "CONTESTANT"}
    matrix = (1520, "C", "Not Adjacent Matrix", 1000, ("constructive algorithms",))
    numbers = (1520, "B", "Ordinary Numbers", 800, ("brute force", "math"))
    return [
        _submission(
            101, 1520, "A", "Do Not Be Distracted!", 800, ("implementation",),
            1620225600, relative_time=300, **live,
        ),
        _submission(
            102, *numbers, 1620226000, relative_time=700,
            verdict="WRONG_ANSWER", **live,
        ),
        _submission(103, *numbers, 1620226300, relative_time=1000, **live),
        _submission(
            104, 1520, "F1", "Guess the K-th Zero (Easy version)", 1600,
            ("binary search", "implementation"),
            1620230000, relative_time=4700, **live,
        ),
        _submission(
            105, *matrix, 1620231000, relative_time=5700,
            verdict="WRONG_ANSWER", **live,
        ),
        _submission(
            106, 9001, "A", 'The "Quoted" \\ Problem', 1500, ("*special", "dp"),
            1620240000,
        ),
        _submission(107, *matrix, 1620400000),
        _submission(
            108, 1520, "D", "Same Differences", 1200, ("math",), 1620400600
        ),
        _submission(109, 1200, "A", "Hotelier", 800, ("brute force",), 1620500000),
    ]
