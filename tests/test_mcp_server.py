"""Tests for the MCP server: what its tools say, and that it works as one."""

from __future__ import annotations

import asyncio
import json
import sys
from pathlib import Path
from typing import get_args

import pytest
from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

import handbook.config
from handbook.config import Config
from handbook.core.folders import knowledge_folders
from handbook.exceptions import ConfigurationError, HandbookError
from handbook.sync.pipeline import run_sync
from mcp_server.server import build_server
from mcp_server.tools import HandbookTools, Kind

MISTAKE = """\
---
title: Forgot the empty case
---
## What Happened
Assumed there's at least one.

## Prevention
Try n = 0 by hand.

## Where It Happened
**Problems:**
- [[Problems/hotelier|Hotelier]]
- [[Problems/ordinary-numbers|Ordinary Numbers]]
"""


@pytest.fixture
def vault(vault_root: Path, codeforces, legacy_submissions, type_into) -> Path:
    """A vault that was synced, and then written in."""
    client = codeforces(legacy_submissions, [(1520, "Codeforces Round 719 (Div. 3)")])
    run_sync("anurag", vault_root=vault_root, client=client)
    type_into(
        "Problems/hotelier.md",
        "Write your approach here -- what was the key insight?",
        "Simulate it, see [[Binary Search]] for a faster way.",
    )
    type_into("Algorithms/math.md", 'status: "Active"', "status: Needs Review")
    (vault_root / "Mistakes").mkdir()
    (vault_root / "Mistakes" / "Forgot the empty case.md").write_text(MISTAKE)
    return vault_root


@pytest.fixture
def tools(vault: Path) -> HandbookTools:
    return HandbookTools(vault)


# -- through a real client ------------------------------------------------------


def _talk(vault_root: Path, conversation):
    """Have ``conversation`` with a server in a process of its own, over
    stdio, the way an assistant does."""

    async def _run():
        server = StdioServerParameters(
            command=sys.executable,
            args=["-m", "mcp_server.server", "--vault", str(vault_root)],
        )
        async with stdio_client(server) as streams, ClientSession(*streams) as session:
            greeting = await session.initialize()
            return await conversation(session, greeting)

    return asyncio.run(_run())


def test_an_assistant_can_use_every_tool(vault: Path):
    async def conversation(session: ClientSession, greeting) -> dict:
        assert greeting.serverInfo.name == "cp-handbook"
        assert "help them think" in greeting.instructions
        answers = {}
        for name, arguments in {
            "search_notes": {"query": "simulate"},
            "read_note": {"note": "1200A"},
            "related_notes": {"note": "Hotelier"},
            "review_queue": {},
            "recurring_mistakes": {},
            "fill_section": {
                "note": "1200A",
                "section": "Core Idea",
                "text": "Ten rooms,\nso just walk.",
            },
        }.items():
            result = await session.call_tool(name, arguments)
            assert not result.isError, result.content
            answers[name] = result.structuredContent
            if name != "fill_section":  # clients that only know text get the same
                assert json.loads(result.content[0].text) == result.structuredContent
        listed = await session.list_tools()
        assert {tool.name for tool in listed.tools} == answers.keys()
        return answers

    answers = _talk(vault, conversation)

    (hit,) = answers["search_notes"]["hits"]
    assert hit["title"] == "Hotelier"
    assert hit["where"] == "Approach"
    note = answers["read_note"]
    assert note["text"] == (vault / "Problems/hotelier.md").read_text()
    assert note["revision_note"].startswith("# 📝 Hotelier")
    assert "Approach" not in note["blank_sections"]
    assert "Core Idea" in note["blank_sections"]
    links = {link["title"] for link in answers["related_notes"]["links"]}
    assert links >= {"Brute Force", "Binary Search"}
    assert answers["review_queue"]["due"][0]["title"] == "Math"
    (mistake,) = answers["recurring_mistakes"]["mistakes"]
    assert mistake["times"] == 2
    written = (vault / "Revision Notes/hotelier.md").read_text()
    assert "> Ten rooms,\n> so just walk.\n" in written


def test_an_assistant_is_told_what_went_wrong(vault: Path):
    before = _contents(vault)

    async def conversation(session: ClientSession, greeting) -> list[str]:
        return [
            (await session.call_tool(name, arguments)).model_dump()
            for name, arguments in (
                ("read_note", {"note": "No such thing"}),
                (
                    "fill_section",
                    {"note": "Hotelier", "section": "Approach", "text": "Better"},
                ),
                ("search_notes", {"query": "x", "kind": "recipe"}),
                ("fill_section", {"note": "Hotelier"}),
            )
        ]

    answers = _talk(vault, conversation)

    assert all(answer["isError"] for answer in answers)
    said = [answer["content"][0]["text"] for answer in answers]
    assert "no note called 'No such thing'" in said[0]
    assert "already says something under 'Approach'" in said[1]
    assert "Sections that are still blank: Core Idea" in said[1]
    assert _contents(vault) == before


def test_only_one_tool_writes():
    tools = asyncio.run(build_server().list_tools())

    writing = [tool for tool in tools if not tool.annotations.readOnlyHint]
    assert [tool.name for tool in writing] == ["fill_section"]
    assert writing[0].annotations.destructiveHint is False
    assert "Only when the user asks for it" in writing[0].description
    assert all(tool.outputSchema for tool in tools)


# -- finding a note ---------------------------------------------------------------


@pytest.mark.parametrize(
    "name",
    [
        "Hotelier",
        " hotelier ",
        "1200A",
        "1200a",
        "Problems/hotelier.md",
        "Problems/hotelier",
        "Revision Notes/hotelier.md",
    ],
)
def test_the_ways_to_name_a_note(tools: HandbookTools, name: str):
    assert tools.read_note(name).note == "Problems/hotelier.md"


def test_an_alias_is_a_name_too(tools: HandbookTools):
    assert tools.read_note("1520").title == "Codeforces Round 719 (Div. 3)"


def test_a_name_that_two_notes_share(tools: HandbookTools, vault: Path):
    (vault / "Topics").mkdir()
    (vault / "Topics" / "Math.md").write_text("Numbers, mostly.\n")

    with pytest.raises(HandbookError, match="More than one note") as error:
        tools.read_note("Math")

    paths = ["Algorithms/math.md", "Topics/Math.md"]
    assert all(path in str(error.value) for path in paths)
    assert [tools.read_note(path).note for path in paths] == paths


@pytest.mark.parametrize("name", ["Nothing", "", "../settings.toml", "/etc/passwd"])
def test_a_name_that_no_note_has(tools: HandbookTools, name: str):
    with pytest.raises(HandbookError, match="no note called"):
        tools.read_note(name)


def test_a_note_that_was_deleted(tools: HandbookTools, vault: Path):
    (vault / "Problems/hotelier.md").unlink()

    with pytest.raises(HandbookError, match="has been deleted"):
        tools.read_note("Hotelier")
    assert tools.related_notes("Hotelier").note == ""


# -- what each one says -------------------------------------------------------------


def _contents(vault_root: Path) -> dict[Path, bytes]:
    return {p: p.read_bytes() for p in vault_root.rglob("*") if p.is_file()}


def test_reading_changes_nothing(tools: HandbookTools, vault: Path):
    before = _contents(vault)

    tools.search_notes("hotelier")
    tools.read_note("Hotelier")
    tools.related_notes("Hotelier")
    tools.review_queue()
    tools.recurring_mistakes()

    assert _contents(vault) == before


def test_a_search_says_whether_there_is_more(tools: HandbookTools):
    assert tools.search_notes("e", limit=2).more
    found = tools.search_notes("empty", kind="mistake")
    assert ([hit.title for hit in found.hits], found.more) == (
        ["Forgot the empty case"],
        False,
    )


def test_the_kinds_to_choose_from_are_all_there_are():
    assert set(get_args(Kind)) == {k.KIND for k in knowledge_folders().values()}


def test_a_damaged_note_says_so(tools: HandbookTools, type_into):
    type_into("Algorithms/math.md", "> <!-- ai:intuition:end -->\n", "")

    assert tools.read_note("Math").warnings == [
        "Algorithms/math.md: the line `<!-- ai:intuition:end -->` is missing under "
        "Intuition"
    ]


def test_links_go_both_ways(tools: HandbookTools):
    related = tools.related_notes("Forgot the empty case")

    assert [(link.title, link.relation) for link in related.links] == [
        ("Hotelier", "appears_in"),
        ("Ordinary Numbers", "appears_in"),
    ]
    assert "Forgot the empty case" in {
        link.title for link in tools.related_notes("Hotelier").backlinks
    }


def test_a_link_to_a_note_that_is_not_there_yet(tools: HandbookTools, type_into):
    type_into("Algorithms/math.md", "- None -- this stands on its own.", "- Sets")

    (link,) = tools.related_notes("Math").links

    assert (link.title, link.kind, link.note) == ("Sets", "unknown", "")


def test_the_review_queue_says_why(tools: HandbookTools):
    due = tools.review_queue().due

    assert (due[0].title, due[0].why) == ("Math", 'marked "Needs Review" in the note')
    assert {note.why for note in due[1:]} <= {
        "going by the number of problems solved with it"
    }


def test_mistakes_that_happened_once_only_when_asked(tools: HandbookTools, vault: Path):
    (vault / "Mistakes" / "Overflow.md").write_text("## Prevention\nUse long long.\n")
    (vault / "Mistakes" / "Off by one.md").write_text(
        "---\noccurrences: 5\n---\n**Problems:** none written down\n"
    )

    assert [(m.title, m.times) for m in tools.recurring_mistakes().mistakes] == [
        ("Off by one", 5),
        ("Forgot the empty case", 2),
    ]
    (often, twice, once) = tools.recurring_mistakes(at_least=1).mistakes
    assert (once.title, once.times, once.problems) == ("Overflow", 1, [])
    assert twice.problems == ["Hotelier", "Ordinary Numbers"]
    assert twice.cause == "Assumed there's at least one."
    assert twice.prevention == "Try n = 0 by hand."


# -- which vault ----------------------------------------------------------------------


@pytest.fixture
def settings(tmp_path: Path, monkeypatch) -> Path:
    path = tmp_path / "settings.toml"
    monkeypatch.setattr(handbook.config, "default_config_path", lambda: path)
    return path


def test_without_a_vault_it_says_what_to_do(settings: Path):
    with pytest.raises(ConfigurationError, match="cp-handbook init"):
        HandbookTools().review_queue()


def test_a_vault_that_is_not_there(tmp_path: Path):
    with pytest.raises(ConfigurationError, match="no vault at"):
        HandbookTools(tmp_path / "gone").review_queue()


def test_the_vault_in_the_settings_is_the_default(settings: Path, vault: Path):
    tools = HandbookTools()  # started before there were any settings

    Config(handle="anurag", vault_path=vault, config_path=settings).save()

    assert tools.read_note("Hotelier").title == "Hotelier"
