"""Tests for handbook.git, and for what `cp-handbook` does with it.

They run the real git, in repositories of their own and with settings of
their own (see ``_own_git_settings``).
"""

from __future__ import annotations

import os
import shutil
import subprocess
from pathlib import Path

import pytest

from handbook import git
from handbook.exceptions import GitError
from handbook.sync.cli import main
from handbook.sync.codeforces import CodeforcesClient
from handbook.sync.config import SyncConfig

pytestmark = pytest.mark.skipif(shutil.which("git") is None, reason="needs git")

IDENTITY = "[user]\nname = Anurag\nemail = anurag@example.com\n"


@pytest.fixture(autouse=True)
def _own_git_settings(tmp_path: Path, monkeypatch) -> None:
    for name in list(os.environ):
        if name.startswith("GIT_"):
            monkeypatch.delenv(name)
    (tmp_path / "gitconfig").write_text(IDENTITY + "[init]\ndefaultBranch = main\n")
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", str(tmp_path / "gitconfig"))
    monkeypatch.setenv("GIT_CONFIG_NOSYSTEM", "1")
    monkeypatch.setattr("handbook.sync.cli.console.width", 300, raising=False)


def _run(folder: Path, *arguments: str) -> str:
    done = subprocess.run(
        ["git", *arguments], cwd=folder, check=True, capture_output=True, text=True
    )
    return done.stdout


def _subjects(folder: Path) -> list[str]:
    """What was committed, newest first."""
    return _run(folder, "log", "--format=%s").splitlines()


def _snapshot(folder: Path) -> tuple[str, str, bytes]:
    """Everything a commit, or staging something, would change."""
    return (
        _run(folder, "log", "--all", "--format=%H"),
        _run(folder, "status", "--porcelain", "--ignored"),
        (folder / ".git/index").read_bytes(),
    )


@pytest.fixture
def submissions(cf_submission_payload) -> list[dict]:
    return [
        cf_submission_payload(id=1, contest_id=1520, index="A", name="Sum"),
        cf_submission_payload(
            id=2, contest_id=1520, index="B", name="Numbers", verdict="WRONG_ANSWER"
        ),
    ]


@pytest.fixture
def cli(tmp_path: Path, vault_root: Path, codeforces, submissions):
    """Run a command against ``vault_root`` and a Codeforces that knows
    ``submissions``, whatever is in there by then."""

    def _cli(*arguments: str) -> int:
        return main(
            list(arguments),
            config_path=tmp_path / "settings.toml",
            client=codeforces(submissions, [(1520, "Codeforces Round 719 (Div. 3)")]),
        )

    return _cli


@pytest.fixture
def init(cli, vault_root: Path):
    def _init(*options: str) -> int:
        return cli("init", "--handle", "tourist", "--vault", str(vault_root), *options)

    return _init


# -- what is committed --------------------------------------------------------


def test_a_sync_is_committed_with_what_it_did(init, cli, vault_root: Path, capsys):
    assert init("--git") == 0
    assert cli("sync") == 0

    message = _run(vault_root, "log", "-1", "--format=%B").strip()
    assert message == (
        "Sync tourist: 1 solved, 1 attempted\n\n"
        "Solved:\n- 1520A Sum\n\n"
        "Attempted:\n- 1520B Numbers"
    )
    committed = _run(vault_root, "ls-files").splitlines()
    assert "Problems/sum.md" in committed
    assert ".handbook/sync/state.json" in committed
    assert not any(path.startswith("Notebook/") for path in committed)
    assert _run(vault_root, "status", "--porcelain") == ""
    assert "Sync tourist: 1 solved" in capsys.readouterr().out


def test_solving_it_at_last_is_news(
    init, cli, vault_root: Path, submissions, cf_submission_payload
):
    init("--git")
    cli("sync")

    submissions.append(
        cf_submission_payload(
            id=3,
            contest_id=1520,
            index="B",
            name="Numbers",
            creation_time=1_800_000_000,
        )
    )
    submissions[0]["problem"]["rating"] = 1300
    cli("sync")

    assert _subjects(vault_root)[0] == "Sync tourist: 1 solved, 1 updated"


def test_what_was_typed_since_is_committed_too(init, cli, vault_root: Path, type_into):
    init("--git")
    cli("sync")

    type_into("Problems/sum.md", "\nAdd them up.\n")
    cli("sync")

    assert _subjects(vault_root)[0] == "Sync tourist"
    assert "+Add them up." in _run(vault_root, "show")


def test_a_sync_without_news_is_no_commit(init, cli, vault_root: Path, capsys):
    """In a repository that tracks everything, generated pages included."""
    init()
    _run(vault_root, "init")
    cli("sync")
    cli("sync")  # the first one can't know yet which pages the second adds
    before = _subjects(vault_root)
    capsys.readouterr()

    assert cli("sync") == 0

    assert _subjects(vault_root) == before
    assert "ommitted" not in capsys.readouterr().out


def test_a_rebuild_is_committed_as_one(init, cli, vault_root: Path, type_into):
    init("--git")
    cli("sync")
    type_into("Problems/sum.md", "\nAdd them up.\n")

    assert cli("sync", "--rebuild-history") == 0

    assert _subjects(vault_root)[0] == "Rebuild the history of tourist"


def test_a_long_list_is_cut_short(
    init, cli, vault_root: Path, submissions, cf_submission_payload
):
    submissions[:] = [
        cf_submission_payload(id=n, contest_id=n, name=f"Problem number {n}")
        for n in range(1, 26)
    ]
    init("--git")
    cli("sync")

    lines = _run(vault_root, "log", "-1", "--format=%B").strip().splitlines()
    assert lines[0] == "Sync tourist: 25 solved"
    assert len(lines) == 3 + 20 + 1
    assert lines[-1] == "- and 5 more"


def test_a_sync_that_failed_is_not_committed(
    init, cli, tmp_path: Path, vault_root: Path, type_into
):
    init("--git")
    cli("sync")
    type_into("Problems/sum.md", "\nAdd them up.\n")
    before = _subjects(vault_root)

    def _busy(url: str) -> bytes:
        return b'{"status": "FAILED", "comment": "Call limit exceeded"}'

    client = CodeforcesClient(transport=_busy)
    assert main(["sync"], config_path=tmp_path / "settings.toml", client=client) == 1

    assert _subjects(vault_root) == before


# -- only ever this repository ------------------------------------------------


@pytest.mark.parametrize("ignored", [True, False])
def test_a_repository_around_the_vault_is_left_alone(
    init, cli, tmp_path: Path, vault_root: Path, ignored: bool, capsys
):
    """Anurag's own setup: the vault is a folder of the code checkout."""
    (tmp_path / ".gitignore").write_text("vault/\n" if ignored else "")
    (tmp_path / "code.py").write_text("print()\n")
    _run(tmp_path, "init")
    _run(tmp_path, "add", ".gitignore", "code.py")
    _run(tmp_path, "commit", "-m", "Code")
    (tmp_path / "code.py").write_text("print('unfinished')\n")
    init()
    index = (tmp_path / ".git/index").read_bytes()

    assert cli("sync") == 0

    assert _subjects(tmp_path) == ["Code"]
    assert (tmp_path / ".git/index").read_bytes() == index
    assert not (vault_root / ".git").exists()
    assert "ommitted" not in capsys.readouterr().out


@pytest.mark.parametrize("folder", ["around", "aro:und"])
def test_a_damaged_repository_is_not_an_invitation_to_look_further_up(
    tmp_path: Path, folder: str
):
    """A colon in the path makes git ignore what it was told about not
    looking any further, so its answer has to be checked as well."""
    around = tmp_path / folder
    vault = around / "vault"
    (vault / ".git").mkdir(parents=True)
    (vault / "note.md").write_text("typed\n")
    _run(around, "init")
    _run(around, "commit", "--allow-empty", "-m", "Code")
    before = _run(around, "log", "--format=%H"), _run(around, "status", "--porcelain")

    with pytest.raises(GitError):
        git.commit_vault(vault, "Sync")

    after = _run(around, "log", "--format=%H"), _run(around, "status", "--porcelain")
    assert after == before


def test_run_from_a_hook_of_another_repository(
    init, cli, tmp_path: Path, vault_root: Path, monkeypatch
):
    """Git tells its hooks which repository they're about, and every git
    they start in turn."""
    other = tmp_path / "other"
    other.mkdir()
    _run(other, "init")
    (other / "code.py").write_text("print()\n")
    _run(other, "add", ".")
    _run(other, "commit", "-m", "Code")
    before = _snapshot(other)
    init("--git")

    with monkeypatch.context() as hook:
        hook.setenv("GIT_DIR", str(other / ".git"))
        hook.setenv("GIT_WORK_TREE", str(other))
        hook.setenv("GIT_INDEX_FILE", str(other / ".git/index"))
        assert cli("sync") == 0

    assert _snapshot(other) == before
    assert _subjects(vault_root)[0] == "Sync tourist: 1 solved, 1 attempted"


def test_a_vault_that_is_a_link_to_a_repository(tmp_path: Path):
    real = tmp_path / "somewhere" / "else"
    real.mkdir(parents=True)
    _run(real, "init")
    (real / "note.md").write_text("typed\n")
    (tmp_path / "link").symlink_to(real)

    assert git.is_repository(tmp_path / "link")
    assert git.commit_vault(tmp_path / "link", "Sync") is not None
    assert _subjects(real) == ["Sync"]


def test_nothing_is_ever_pushed(init, cli, tmp_path: Path, vault_root: Path):
    remote = tmp_path / "remote.git"
    _run(tmp_path, "init", "--bare", str(remote))
    init("--git")
    _run(vault_root, "remote", "add", "origin", str(remote))
    _run(vault_root, "push", "--set-upstream", "origin", "main")
    pushed = _run(remote, "rev-parse", "main")

    cli("sync")

    assert len(_subjects(vault_root)) == 2
    assert _run(remote, "rev-parse", "main") == pushed


def test_a_repository_inside_the_vault_is_not_its_business(
    init, cli, vault_root: Path, capsys
):
    """Obsidian plugins under development, for one."""
    init("--git")
    plugin = vault_root / ".obsidian/plugins/mine"
    plugin.mkdir(parents=True)
    _run(plugin, "init")
    (plugin / "main.js").write_text("1\n")
    _run(plugin, "add", ".")
    _run(plugin, "commit", "-m", "Plugin")
    cli("sync")
    before = _subjects(vault_root)
    (plugin / "main.js").write_text("2\n")
    capsys.readouterr()

    assert cli("sync") == 0

    assert _subjects(vault_root) == before
    assert _subjects(plugin) == ["Plugin"]
    assert (plugin / "main.js").read_text() == "2\n"
    assert "not committed" not in capsys.readouterr().out


# -- only when asked ----------------------------------------------------------


def test_only_init_git_creates_a_repository(init, cli, vault_root: Path, tmp_path):
    init()
    cli("sync")

    assert SyncConfig.load(tmp_path / "settings.toml").auto_commit is True
    assert not (vault_root / ".git").exists()


def test_init_git_starts_from_what_is_there(init, cli, vault_root: Path, type_into):
    init()
    cli("sync")
    type_into("Problems/sum.md", "\nAdd them up.\n")

    assert init("--git") == 0

    assert _subjects(vault_root) == ["Start keeping the vault's history"]
    assert "Add them up." in _run(vault_root, "show", "HEAD:Problems/sum.md")


def test_init_git_a_second_time_changes_nothing(init, vault_root: Path, capsys):
    init("--git")
    (vault_root / "note.md").write_text("typed\n")
    before = _snapshot(vault_root)

    assert init("--git") == 0

    assert _snapshot(vault_root) == before
    assert "already" in capsys.readouterr().out


def test_init_git_keeps_a_gitignore_that_is_there(init, vault_root: Path):
    vault_root.mkdir()
    (vault_root / ".gitignore").write_text("Private/\n")

    init("--git")

    assert (vault_root / ".gitignore").read_text() == "Private/\n"


def test_auto_commit_off_means_off(init, cli, tmp_path: Path, vault_root: Path, capsys):
    settings = tmp_path / "settings.toml"
    settings.write_text("[git]\nauto_commit = false\n")

    assert init("--git") == 0
    assert "auto_commit is off" in capsys.readouterr().out
    cli("sync")

    assert _subjects(vault_root) == ["Start keeping the vault's history"]


def test_status_says_whether_syncs_are_committed(
    init, cli, tmp_path: Path, vault_root: Path, capsys
):
    def _status() -> str:
        capsys.readouterr()
        cli("status")
        return next(
            line for line in capsys.readouterr().out.splitlines() if " Git " in line
        )

    init()
    assert "init --git" in _status()
    init("--git")
    assert "every sync is committed" in _status()
    settings = tmp_path / "settings.toml"
    settings.write_text(settings.read_text().replace("= true", "= false"))
    assert "auto_commit is off" in _status()


# -- when git can't, the sync still can ------------------------------------------


@pytest.fixture
def synced(init, cli, vault_root: Path, type_into) -> Path:
    """A vault with a commit, and something to commit."""
    init("--git")
    cli("sync")
    type_into("Problems/sum.md", "\nAdd them up.\n")
    return vault_root


def _assert_not_committed(cli, vault_root: Path, capsys, why: str) -> None:
    before = _subjects(vault_root)
    note = (vault_root / "Problems/sum.md").read_bytes()
    capsys.readouterr()

    assert cli("sync") == 0

    printed = capsys.readouterr().out
    assert "Vault not committed: " in printed
    assert why in printed
    assert _subjects(vault_root) == before
    assert (vault_root / "Problems/sum.md").read_bytes() == note


def test_while_a_merge_is_under_way(synced: Path, cli, capsys):
    _run(synced, "stash")
    _run(synced, "checkout", "-b", "phone")
    (synced / "phone.md").write_text("typed\n")
    _run(synced, "add", "phone.md")
    _run(synced, "commit", "-m", "Phone")
    _run(synced, "checkout", "main")
    _run(synced, "merge", "--no-ff", "--no-commit", "phone")

    _assert_not_committed(cli, synced, capsys, "a merge is under way")


def test_with_conflicts(synced: Path, cli, capsys):
    """What a ``git stash pop`` leaves behind, which isn't a merge."""
    _run(synced, "stash")
    note = synced / "Problems/sum.md"
    note.write_text(note.read_text() + "\nSubtract them.\n")
    _run(synced, "commit", "-a", "-m", "Laptop")
    with pytest.raises(subprocess.CalledProcessError):
        _run(synced, "stash", "pop")

    _assert_not_committed(cli, synced, capsys, "conflicts")


def test_without_a_branch(synced: Path, cli, capsys):
    _run(synced, "checkout", "--detach")

    _assert_not_committed(cli, synced, capsys, "no branch is checked out")


@pytest.mark.parametrize(
    "name", ["CHERRY_PICK_HEAD", "REVERT_HEAD", "rebase-merge", "rebase-apply"]
)
def test_while_something_else_is_under_way(synced: Path, cli, capsys, name: str):
    (synced / ".git" / name).write_text(_run(synced, "rev-parse", "HEAD"))

    _assert_not_committed(cli, synced, capsys, "is under way")


def test_without_a_name(synced: Path, cli, capsys, tmp_path: Path, monkeypatch):
    (tmp_path / "gitconfig").write_text("[user]\nuseConfigOnly = true\n")
    index = (synced / ".git/index").read_bytes()

    _assert_not_committed(cli, synced, capsys, "git config --global user.name")
    assert (synced / ".git/index").read_bytes() == index


def test_a_hook_that_objects(synced: Path, cli, capsys):
    _hook(synced, "echo 'Not on a Friday.' >&2; exit 1")

    _assert_not_committed(cli, synced, capsys, "Not on a Friday.")


def test_a_hook_that_takes_forever(synced: Path, cli, capsys, monkeypatch):
    monkeypatch.setattr(git, "_COMMIT_TIMEOUT_SECONDS", 0.5)
    _hook(synced, "sleep 5")
    _assert_not_committed(cli, synced, capsys, "took more than 0.5 seconds")

    (synced / ".git/hooks/pre-commit").unlink()
    cli("sync")

    assert _subjects(synced)[0] == "Sync tourist"  # nothing was left locked


def _hook(vault_root: Path, script: str) -> None:
    hook = vault_root / ".git/hooks/pre-commit"
    hook.parent.mkdir(exist_ok=True)
    hook.write_text(f"#!/bin/sh\n{script}\n")
    hook.chmod(0o755)


def test_without_git(init, synced: Path, cli, capsys, monkeypatch, tmp_path: Path):
    before = _subjects(synced)

    with monkeypatch.context() as elsewhere:
        elsewhere.setenv("PATH", str(tmp_path))
        assert cli("sync") == 0
        assert "Vault not committed: git isn't installed." in capsys.readouterr().out

        shutil.rmtree(synced / ".git" / "hooks")
        (synced / ".git").rename(tmp_path / "moved")
        assert init("--git") == 1
        assert "git isn't installed" in capsys.readouterr().out

    (tmp_path / "moved").rename(synced / ".git")
    assert _subjects(synced) == before
