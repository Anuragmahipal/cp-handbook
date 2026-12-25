"""The handbook's settings: which file they're in, and what they say.

Everything that needs a setting gets it from here, so there is one answer
to the question where the settings are:

* In a checkout of this repository, ``config/settings.toml``.
* For an installed package, a file of the person running it:
  ``~/.config/cp-handbook/settings.toml``, or wherever the system keeps
  such files (``$XDG_CONFIG_HOME``, ``%APPDATA%``).

A file is only ever created by ``cp-handbook init``. Until then every
setting has its default.
"""

from __future__ import annotations

import os
import tomllib
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import tomli_w

from handbook.exceptions import ConfigurationError

_SOURCE_TREE = Path(__file__).resolve().parents[2]
"""The checkout this module is part of -- or, once it's installed, some
folder that has nothing to do with it."""


def default_config_path() -> Path:
    """The settings file that counts here, whether it exists yet or not."""
    if (_SOURCE_TREE / "pyproject.toml").is_file():
        return _SOURCE_TREE / "config" / "settings.toml"
    if os.name == "nt" and os.environ.get("APPDATA"):
        folder = Path(os.environ["APPDATA"])
    else:
        folder = Path(os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config")
    return folder / "cp-handbook" / "settings.toml"


@dataclass(slots=True)
class Config:
    """What the settings file says.

    Read afresh by every :meth:`load`, so it's never older than the file.
    """

    handle: str | None
    """The Codeforces handle to sync."""
    vault_path: Path | None
    config_path: Path
    """The file these settings are from, and go back to."""
    auto_commit: bool = False
    """Commit the vault after a sync? See :mod:`handbook.git`."""

    @property
    def is_initialized(self) -> bool:
        """Has ``cp-handbook init`` been run (successfully) at least once?"""
        return bool(self.handle) and self.vault_path is not None

    @classmethod
    def load(cls, config_path: Path | None = None) -> Config:
        """Read the settings from ``config_path``, or by default from
        :func:`default_config_path`. A missing file is one without any.

        Raises:
            ConfigurationError: if the file isn't valid TOML.
        """
        path = config_path or default_config_path()
        data = _read_toml(path)
        vault = _section(data, "vault").get("path")
        handle = _section(data, "codeforces").get("handle")
        return cls(
            handle=str(handle) if handle else None,
            vault_path=Path(str(vault)).expanduser() if vault else None,
            config_path=path,
            auto_commit=_section(data, "git").get("auto_commit") is True,
        )

    def save(self) -> None:
        """Write the handle and the vault path back to :attr:`config_path`.

        Everything else in the file stays as it is. A file without a
        ``[git]`` section gets one with ``auto_commit = true``, which only
        ever does anything in a vault that is a git repository itself.
        """
        data = _read_toml(self.config_path)
        data.setdefault("vault", {})["path"] = (
            str(self.vault_path) if self.vault_path else ""
        )
        data.setdefault("codeforces", {})["handle"] = self.handle or ""
        data.setdefault("git", {}).setdefault("auto_commit", True)

        self.config_path.parent.mkdir(parents=True, exist_ok=True)
        with open(self.config_path, "wb") as f:
            tomli_w.dump(data, f)


def _section(data: dict[str, Any], name: str) -> dict[str, Any]:
    section = data.get(name)
    return section if isinstance(section, dict) else {}


def _read_toml(path: Path) -> dict[str, Any]:
    if not path.exists():
        return {}
    try:
        with open(path, "rb") as f:
            return tomllib.load(f)
    except tomllib.TOMLDecodeError as error:
        raise ConfigurationError(f"{path} isn't valid TOML: {error}") from error
