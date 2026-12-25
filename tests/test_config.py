"""Tests for handbook.config: where the settings are, and what they say."""

from __future__ import annotations

from pathlib import Path

import pytest

import handbook.config
from handbook import Handbook
from handbook.config import Config, default_config_path
from handbook.exceptions import ConfigurationError
from handbook.sync.cli import main
from handbook.sync.config import SyncConfig


@pytest.fixture
def installed(monkeypatch, tmp_path: Path) -> Path:
    """As if the package weren't part of a checkout. Returns the home folder."""
    monkeypatch.setattr(handbook.config, "_SOURCE_TREE", tmp_path / "lib")
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    monkeypatch.delenv("XDG_CONFIG_HOME", raising=False)
    return tmp_path / "home"


def test_a_checkout_uses_its_own_file():
    checkout = Path(__file__).resolve().parents[1]

    assert default_config_path() == checkout / "config" / "settings.toml"


def test_an_installed_package_uses_a_file_of_the_user(installed: Path):
    assert default_config_path() == installed / ".config/cp-handbook/settings.toml"


def test_the_system_may_keep_such_files_elsewhere(installed: Path, monkeypatch):
    monkeypatch.setenv("XDG_CONFIG_HOME", "/somewhere/else")

    assert default_config_path() == Path("/somewhere/else/cp-handbook/settings.toml")


def test_there_is_only_one_configuration():
    assert SyncConfig is Config


def test_a_handbook_without_a_folder_goes_where_the_settings_say(
    installed: Path, tmp_path: Path, monkeypatch
):
    monkeypatch.chdir(tmp_path)
    assert Handbook().root == tmp_path / "vault"

    config = Config.load()
    config.vault_path = tmp_path / "my vault"
    config.save()

    assert Handbook().root == tmp_path / "my vault"


@pytest.mark.parametrize(
    "text, auto_commit",
    [
        ("", False),
        ("[git]\nauto_commit = true\n", True),
        ("[git]\nauto_commit = false\n", False),
        ('[git]\nauto_commit = "yes"\n', False),
        ("git = 3\n", False),
    ],
)
def test_nothing_is_committed_unless_the_file_says_so(
    tmp_path: Path, text: str, auto_commit: bool
):
    path = tmp_path / "settings.toml"
    path.write_text(text)

    assert Config.load(path).auto_commit is auto_commit


def test_a_new_file_holds_only_settings_that_do_something(tmp_path: Path):
    config = Config.load(tmp_path / "settings.toml")
    config.handle, config.vault_path = "tourist", tmp_path / "vault"

    config.save()

    lines = (tmp_path / "settings.toml").read_text().split("\n")
    assert [line for line in lines if line.startswith("[")] == [
        "[vault]",
        "[codeforces]",
        "[git]",
    ]
    assert Config.load(tmp_path / "settings.toml").auto_commit is True


def test_a_damaged_file_is_named_and_not_written_over(tmp_path: Path, capsys):
    path = tmp_path / "settings.toml"
    path.write_text("[vault\npath = 1\n")

    with pytest.raises(ConfigurationError, match="settings.toml"):
        Config.load(path)
    for command in (["status"], ["init", "--handle", "x", "--vault", str(tmp_path)]):
        assert main(command, config_path=path) == 1
        assert "isn't valid TOML" in capsys.readouterr().out
    assert path.read_text() == "[vault\npath = 1\n"


def test_status_says_which_file_it_is(tmp_path: Path, capsys, monkeypatch):
    monkeypatch.setattr("handbook.sync.cli.console.width", 200, raising=False)

    main(["status"], config_path=tmp_path / "settings.toml")

    assert "settings.toml" in capsys.readouterr().out
