"""The package has to work once it's installed, away from its source tree.

It didn't: every command crashed on a ``config/settings.toml`` that only
exists in the checkout, and the templates weren't in the wheel at all.
"""

from __future__ import annotations

import asyncio
import json
import os
import shutil
import subprocess
import sys
import zipfile
from pathlib import Path

import pytest
from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

_CHECKOUT = Path(__file__).resolve().parents[1]

_SCRIPT = """
import json, sys
from handbook.sync.cli import main
from handbook.sync.codeforces import CodeforcesClient

submission = json.loads(sys.stdin.read())
answer = json.dumps({"status": "OK", "result": [submission]}).encode()
client = CodeforcesClient(transport=lambda url: answer)
raise SystemExit(main(sys.argv[1:], client=client))
"""


@pytest.fixture(scope="module")
def installed(tmp_path_factory) -> Path:
    """The wheel, built from this checkout and unpacked somewhere else."""
    folder = tmp_path_factory.mktemp("installed")
    subprocess.run(
        [sys.executable, "-m", "hatchling", "build", "-t", "wheel", "-d", folder],
        cwd=_CHECKOUT,
        check=True,
        capture_output=True,
    )
    (wheel,) = folder.glob("*.whl")
    with zipfile.ZipFile(wheel) as archive:
        archive.extractall(folder / "site-packages")
    return folder / "site-packages"


@pytest.fixture
def run_from(tmp_path: Path, cf_submission_payload):
    """``run_from(sources)`` gives a function that runs a command of the
    package in ``sources``, from an unrelated folder and with a home folder
    of its own."""
    elsewhere = tmp_path / "elsewhere"
    elsewhere.mkdir()

    def _run_from(sources: Path):
        environment = {
            "PATH": os.environ["PATH"],
            "HOME": str(tmp_path / "home"),
            "PYTHONPATH": str(sources),
            "COLUMNS": "200",
        }

        def _run(*argv: str) -> str:
            done = subprocess.run(
                [sys.executable, "-c", _SCRIPT, *argv],
                cwd=elsewhere,
                env=environment,
                input=json.dumps(cf_submission_payload(id=1)),
                capture_output=True,
                text=True,
            )
            assert done.returncode == 0, done.stdout + done.stderr
            return done.stdout

        return _run

    return _run_from


def test_an_installed_package_does_everything_a_checkout_does(
    installed: Path, run_from, tmp_path: Path
):
    run = run_from(installed)
    vault = tmp_path / "vault"

    assert "init" in run("status")
    run("init", "--handle", "tourist", "--vault", str(vault))
    assert (tmp_path / "home/.config/cp-handbook/settings.toml").exists()
    run("sync")
    assert "tourist" in run("status")
    assert "Problems/sample-problem.md" in run("search", "sample")
    run("canvas")
    run("sync", "--rebuild-history")

    assert (vault / "Problems" / "sample-problem.md").exists()
    assert (vault / "Revision Notes" / "sample-problem.md").exists()
    assert (vault / "Notebook" / "index.html").exists()


def test_a_checkout_goes_on_with_the_settings_it_has(run_from, tmp_path: Path):
    """After pulling this change, that is: nobody has to run init again."""
    checkout, vault = tmp_path / "checkout", tmp_path / "vault"
    ignore = shutil.ignore_patterns("__pycache__")
    shutil.copytree(_CHECKOUT / "src", checkout / "src", ignore=ignore)
    shutil.copy(_CHECKOUT / "pyproject.toml", checkout)
    settings = checkout / "config" / "settings.toml"
    settings.parent.mkdir()
    text = (_CHECKOUT / "config" / "settings.toml").read_text("utf-8")
    home = "/home/anurag/Projects/cp-handbook"
    settings.write_text(text.replace(home, str(tmp_path)))
    before = settings.read_bytes()
    run = run_from(checkout / "src")

    assert "Anuragmahipal2006" in run("status")
    run("sync")

    assert (vault / "Problems" / "sample-problem.md").exists()
    assert settings.read_bytes() == before
    assert not (tmp_path / "home" / ".config").exists()


def test_the_installed_mcp_server_finds_the_vault_by_itself(
    installed: Path, run_from, tmp_path: Path
):
    run = run_from(installed)
    run("init", "--handle", "tourist", "--vault", str(tmp_path / "vault"))
    run("sync")

    async def _search() -> list[dict]:
        server = StdioServerParameters(
            command=sys.executable,
            args=["-m", "mcp_server.server"],
            env={"HOME": str(tmp_path / "home"), "PYTHONPATH": str(installed)},
            cwd=tmp_path / "elsewhere",
        )
        async with stdio_client(server) as streams, ClientSession(*streams) as session:
            await session.initialize()
            result = await session.call_tool("search_notes", {"query": "sample"})
            return result.structuredContent["hits"]

    hits = asyncio.run(_search())

    assert hits[0]["note"] == "Problems/sample-problem.md"


def test_both_commands_are_installed(installed: Path):
    (scripts,) = installed.glob("*.dist-info/entry_points.txt")

    commands = {line.split(" = ")[0] for line in scripts.read_text().splitlines()}
    assert {"cp-handbook", "cp-handbook-mcp"} <= commands


def test_nothing_personal_is_in_the_package(installed: Path):
    """The checkout's own settings name a vault and a handle."""
    assert not list(installed.rglob("settings.toml"))
    top_level = {path.name for path in installed.iterdir()}
    assert {"handbook", "mcp_server"} <= top_level
    assert all(n in ("handbook", "mcp_server") or "dist-info" in n for n in top_level)
