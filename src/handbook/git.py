"""Commits the vault after a sync -- if the vault is a repository of its own.

This is what ``[git] auto_commit = true`` in the settings turns on, and
it's deliberately timid. A vault often lies *inside* some other
repository, the checkout of this very package for one, and nothing in
there is any of its business. So:

* It acts only if the vault folder itself is the root of a repository.
  Git is told not to look any further up, and asked which one it found.
* It never pushes, and it creates a repository only for
  ``cp-handbook init --git``.
* It stays out of the way while a merge or rebase is under way, or when
  no branch is checked out.

It runs ``git`` itself rather than going through GitPython, because which
folder and which environment git gets is the whole point here.
"""

from __future__ import annotations

import os
import subprocess
from pathlib import Path

from handbook.exceptions import GitError

_COMMIT_TIMEOUT_SECONDS = 60
"""Long enough for a commit hook, short enough for a signing key that is
waiting for a passphrase nobody is there to type."""

_UNDER_WAY = {
    "MERGE_HEAD": "a merge",
    "CHERRY_PICK_HEAD": "a cherry-pick",
    "REVERT_HEAD": "a revert",
    "rebase-merge": "a rebase",
    "rebase-apply": "a rebase",
}
"""What git leaves in its folder while something isn't finished yet."""

_OF_ONE_REPOSITORY = (
    "GIT_ALTERNATE_OBJECT_DIRECTORIES",
    "GIT_COMMON_DIR",
    "GIT_CONFIG",
    "GIT_CONFIG_COUNT",
    "GIT_CONFIG_PARAMETERS",
    "GIT_DIR",
    "GIT_GRAFT_FILE",
    "GIT_IMPLICIT_WORK_TREE",
    "GIT_INDEX_FILE",
    "GIT_NO_REPLACE_OBJECTS",
    "GIT_OBJECT_DIRECTORY",
    "GIT_PREFIX",
    "GIT_REPLACE_REF_BASE",
    "GIT_SHALLOW_FILE",
    "GIT_WORK_TREE",
)
"""The variables that tie git to one particular repository, as listed by
``git rev-parse --local-env-vars``. They're set when a sync is run by git
itself, from a hook or an alias, and then they're about the wrong one."""

_TIME_OF_LAST_SYNC = ".handbook/sync/state.json"
"""Changes on every sync, if only by the time of day."""

_GITIGNORE = """\
# Written again by every sync, from the notes
/Notebook/
/.handbook/graph.json
/.handbook/canvas/canvas.html

# Obsidian's window layout, and its bin
/.obsidian/workspace*.json
/.trash/
"""


def is_repository(vault_root: Path) -> bool:
    """Is the vault folder itself the root of a git repository? Being
    somewhere inside of one doesn't count."""
    return (vault_root / ".git").exists()


def create_repository(vault_root: Path) -> None:
    """Make the vault a repository, with a ``.gitignore`` for what a sync
    regenerates unless it has one already.

    Raises:
        GitError: if git isn't there or won't.
    """
    _git(vault_root, "init", "--quiet")
    gitignore = vault_root / ".gitignore"
    if not gitignore.exists():
        gitignore.write_text(_GITIGNORE, encoding="utf-8")


def commit_vault(vault_root: Path, message: str) -> str | None:
    """Commit everything that changed in the vault, including what was typed
    into the notes since the last time. Returns the new commit's short id,
    or ``None`` if there was nothing to commit.

    Raises:
        GitError: if it couldn't be committed. The files are as they were.
    """
    _refuse_unless_ready(vault_root)
    # A repository inside the vault commits its own unfinished work, or doesn't.
    options = ["-z", "--no-renames", "-uall", "--ignore-submodules=dirty"]
    listing = _git(vault_root, "status", "--porcelain", *options)
    changes = [(line[:2], line[3:]) for line in listing.split("\0") if line]
    if any("U" in state or state in ("AA", "DD") for state, _ in changes):
        raise GitError("there are conflicts to resolve first")
    if all(path == _TIME_OF_LAST_SYNC for _, path in changes):
        return None
    _git(vault_root, "add", "--all", "--", ".")
    commit = ["commit", "--quiet", "--message", message]
    _git(vault_root, *commit, timeout=_COMMIT_TIMEOUT_SECONDS)
    return _git(vault_root, "rev-parse", "--short", "HEAD").strip()


def _refuse_unless_ready(vault_root: Path) -> None:
    if _git(vault_root, "rev-parse", "--show-cdup").strip():
        raise GitError("the repository git finds for it isn't its own")

    git_folder = Path(_git(vault_root, "rev-parse", "--absolute-git-dir").rstrip("\n"))
    for name, what in _UNDER_WAY.items():
        if (git_folder / name).exists():
            raise GitError(f"{what} is under way")
    if not _works(vault_root, "symbolic-ref", "--quiet", "HEAD"):
        raise GitError("no branch is checked out")
    if not _works(vault_root, "var", "GIT_COMMITTER_IDENT"):
        raise GitError(
            "git doesn't know who you are yet. Set your name and address with "
            "`git config --global user.name` and `git config --global user.email`"
        )


def _works(vault_root: Path, *arguments: str) -> bool:
    try:
        _git(vault_root, *arguments)
    except GitError:
        return False
    return True


def _git(vault_root: Path, *arguments: str, timeout: float | None = None) -> str:
    """Run git in the vault, and see to it that it stays there."""
    root = vault_root.resolve()
    environment = {n: v for n, v in os.environ.items() if n not in _OF_ONE_REPOSITORY}
    environment["GIT_CEILING_DIRECTORIES"] = str(root.parent)
    command = f"git {arguments[0]}"
    try:
        done = subprocess.run(
            ["git", *arguments],
            cwd=root,
            env=environment,
            stdin=subprocess.DEVNULL,
            capture_output=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout,
        )
    except FileNotFoundError as error:
        raise GitError("git isn't installed") from error
    except subprocess.TimeoutExpired as error:
        raise GitError(f"{command} took more than {timeout} seconds") from error
    except OSError as error:
        raise GitError(f"{command} couldn't be run: {error}") from error
    if done.returncode != 0:
        complaint = (done.stderr or done.stdout).strip().split("\n")[0]
        raise GitError(complaint.removeprefix("fatal: ") or f"{command} failed")
    return done.stdout
