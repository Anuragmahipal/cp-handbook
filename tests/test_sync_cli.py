"""Tests for handbook.sync.cli: init / sync / status."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from handbook.sync.cli import main
from handbook.sync.codeforces import CodeforcesClient
from handbook.sync.config import SyncConfig


def _client(payloads: list[dict]) -> CodeforcesClient:
    response = {"status": "OK", "result": payloads}

    def _transport(url: str) -> bytes:
        return json.dumps(response).encode()

    return CodeforcesClient(transport=_transport)


def _failing_client(comment: str = "handle: User not found") -> CodeforcesClient:
    def _transport(url: str) -> bytes:
        return json.dumps({"status": "FAILED", "comment": comment}).encode()

    return CodeforcesClient(transport=_transport)


# -- init -----------------------------------------------------------------


def test_init_with_flags_writes_config(tmp_path: Path):
    config_path = tmp_path / "settings.toml"
    vault_path = tmp_path / "vault"

    exit_code = main(
        ["init", "--handle", "tourist", "--vault", str(vault_path)],
        config_path=config_path,
    )

    assert exit_code == 0
    config = SyncConfig.load(config_path)
    assert config.handle == "tourist"
    assert config.vault_path == vault_path.resolve()


def test_init_creates_the_vault_directory(tmp_path: Path):
    config_path = tmp_path / "settings.toml"
    vault_path = tmp_path / "does" / "not" / "exist" / "yet"

    main(
        ["init", "--handle", "tourist", "--vault", str(vault_path)],
        config_path=config_path,
    )

    assert vault_path.exists()


def test_init_without_handle_and_no_tty_fails_cleanly(tmp_path: Path):
    config_path = tmp_path / "settings.toml"

    exit_code = main(
        ["init", "--vault", str(tmp_path / "vault")], config_path=config_path
    )

    assert exit_code == 1
    config = SyncConfig.load(config_path)
    assert config.handle is None


def test_init_is_idempotent_and_updates_existing_config(tmp_path: Path):
    config_path = tmp_path / "settings.toml"
    vault_path = tmp_path / "vault"
    main(
        ["init", "--handle", "old-handle", "--vault", str(vault_path)],
        config_path=config_path,
    )

    main(
        ["init", "--handle", "new-handle", "--vault", str(vault_path)],
        config_path=config_path,
    )

    config = SyncConfig.load(config_path)
    assert config.handle == "new-handle"


# -- sync -------------------------------------------------------------------


def test_sync_before_init_fails_with_clear_message(tmp_path: Path):
    config_path = tmp_path / "settings.toml"

    exit_code = main(["sync"], config_path=config_path)

    assert exit_code == 1


def test_sync_after_init_imports_and_reports(tmp_path: Path, cf_submission_payload):
    config_path = tmp_path / "settings.toml"
    vault_path = tmp_path / "vault"
    main(
        ["init", "--handle", "tourist", "--vault", str(vault_path)],
        config_path=config_path,
    )

    client = _client([cf_submission_payload(id=1)])
    exit_code = main(["sync"], config_path=config_path, client=client)

    assert exit_code == 0
    assert (vault_path / "Problems").exists()
    assert (vault_path / "Revision Notes").exists()
    assert (vault_path / ".handbook" / "graph.json").exists()


def test_sync_is_idempotent_via_cli(tmp_path: Path, cf_submission_payload):
    config_path = tmp_path / "settings.toml"
    vault_path = tmp_path / "vault"
    main(
        ["init", "--handle", "tourist", "--vault", str(vault_path)],
        config_path=config_path,
    )
    client = _client([cf_submission_payload(id=1)])

    first_exit = main(["sync"], config_path=config_path, client=client)
    second_exit = main(["sync"], config_path=config_path, client=client)

    assert first_exit == 0
    assert second_exit == 0
    problem_files = list((vault_path / "Problems").glob("*.md"))
    assert len(problem_files) == 1


def test_sync_handle_override_does_not_persist(tmp_path: Path, cf_submission_payload):
    config_path = tmp_path / "settings.toml"
    vault_path = tmp_path / "vault"
    main(
        ["init", "--handle", "configured-handle", "--vault", str(vault_path)],
        config_path=config_path,
    )
    client = _client([cf_submission_payload(id=1)])

    main(
        ["sync", "--handle", "override-handle"], config_path=config_path, client=client
    )

    config = SyncConfig.load(config_path)
    assert config.handle == "configured-handle"


def test_sync_reports_api_error(tmp_path: Path):
    config_path = tmp_path / "settings.toml"
    vault_path = tmp_path / "vault"
    main(
        ["init", "--handle", "tourist", "--vault", str(vault_path)],
        config_path=config_path,
    )

    exit_code = main(["sync"], config_path=config_path, client=_failing_client())

    assert exit_code == 1


def test_rebuild_history_runs_from_the_command_line(
    tmp_path: Path, cf_submission_payload, capsys
):
    """It used to do its damage and then crash with a NameError before
    reporting anything, because the function that prints the report
    didn't exist."""
    config_path = tmp_path / "settings.toml"
    vault_path = tmp_path / "vault"
    main(
        ["init", "--handle", "tourist", "--vault", str(vault_path)],
        config_path=config_path,
    )
    client = _client([cf_submission_payload(id=1)])
    main(["sync"], config_path=config_path, client=client)

    exit_code = main(["sync", "--rebuild-history"], config_path=config_path)

    assert exit_code == 0
    output = " ".join(capsys.readouterr().out.split())
    assert "Rebuilt 1 problems (1 solved, 0 unsolved) from 1 submissions" in output
    assert "a second time gives the same result" in output
    assert (vault_path / "Problems" / "sample-problem.md").exists()


def test_sync_reports_what_it_repaired_and_what_needs_attention(
    tmp_path: Path, legacy_vault, codeforces, legacy_submissions, capsys
):
    config_path = tmp_path / "settings.toml"
    vault_path = legacy_vault("damaged")
    leftover = vault_path / "Problems" / "problem-1520a.md"
    leftover.write_text(leftover.read_text() + "\nmy own remark\n")
    main(
        ["init", "--handle", "anurag", "--vault", str(vault_path)],
        config_path=config_path,
    )

    main(["sync"], config_path=config_path, client=codeforces(legacy_submissions))

    output = " ".join(capsys.readouterr().out.split())
    assert "an earlier rebuild had removed: Do Not Be Distracted!," in output
    assert "and 2 more" in output
    assert "Problems/problem-1520a.md is a leftover copy" in output


# -- status -----------------------------------------------------------------


def test_status_before_init(tmp_path: Path):
    config_path = tmp_path / "settings.toml"

    exit_code = main(["status"], config_path=config_path)

    assert exit_code == 0  # status is informational, never an error


def test_status_after_init_before_sync(tmp_path: Path):
    config_path = tmp_path / "settings.toml"
    vault_path = tmp_path / "vault"
    main(
        ["init", "--handle", "tourist", "--vault", str(vault_path)],
        config_path=config_path,
    )

    exit_code = main(["status"], config_path=config_path)

    assert exit_code == 0


def test_status_after_sync_reflects_known_problems(
    tmp_path: Path, cf_submission_payload
):
    config_path = tmp_path / "settings.toml"
    vault_path = tmp_path / "vault"
    main(
        ["init", "--handle", "tourist", "--vault", str(vault_path)],
        config_path=config_path,
    )
    client = _client([cf_submission_payload(id=1)])
    main(["sync"], config_path=config_path, client=client)

    exit_code = main(["status"], config_path=config_path)

    assert exit_code == 0


# -- canvas -------------------------------------------------------------


def test_canvas_before_init_fails_with_clear_message(tmp_path: Path):
    config_path = tmp_path / "settings.toml"

    exit_code = main(["canvas"], config_path=config_path)

    assert exit_code == 1


def test_canvas_writes_html_to_the_vault_by_default(
    tmp_path: Path, cf_submission_payload
):
    config_path = tmp_path / "settings.toml"
    vault_path = tmp_path / "vault"
    main(
        ["init", "--handle", "tourist", "--vault", str(vault_path)],
        config_path=config_path,
    )
    client = _client([cf_submission_payload(id=1)])
    main(["sync"], config_path=config_path, client=client)

    exit_code = main(["canvas"], config_path=config_path)

    assert exit_code == 0
    canvas_path = vault_path / ".handbook" / "canvas" / "canvas.html"
    assert canvas_path.exists()
    html = canvas_path.read_text(encoding="utf-8")
    assert "cytoscape" in html
    assert "Sample Problem" in html


def test_canvas_respects_output_option(tmp_path: Path, cf_submission_payload):
    config_path = tmp_path / "settings.toml"
    vault_path = tmp_path / "vault"
    output_dir = tmp_path / "somewhere-else"
    main(
        ["init", "--handle", "tourist", "--vault", str(vault_path)],
        config_path=config_path,
    )
    client = _client([cf_submission_payload(id=1)])
    main(["sync"], config_path=config_path, client=client)

    exit_code = main(
        ["canvas", "--output", str(output_dir)], config_path=config_path
    )

    assert exit_code == 0
    assert (output_dir / "canvas.html").exists()
    assert not (vault_path / ".handbook" / "canvas").exists()


def test_canvas_works_before_any_sync_has_run(tmp_path: Path):
    """A freshly-initialized (never synced) vault has an empty graph --
    canvas should still render something openable, not crash."""
    config_path = tmp_path / "settings.toml"
    vault_path = tmp_path / "vault"
    main(
        ["init", "--handle", "tourist", "--vault", str(vault_path)],
        config_path=config_path,
    )

    exit_code = main(["canvas"], config_path=config_path)

    assert exit_code == 0
    assert (vault_path / ".handbook" / "canvas" / "canvas.html").exists()


def test_canvas_serve_before_init_fails_without_starting_a_server(
    tmp_path: Path, monkeypatch
):
    calls = []
    monkeypatch.setattr(
        "handbook.sync.cli.run_server", lambda *a, **kw: calls.append((a, kw))
    )
    config_path = tmp_path / "settings.toml"

    exit_code = main(["canvas", "--serve"], config_path=config_path)

    assert exit_code == 1
    assert calls == []


def test_canvas_serve_delegates_to_run_server_with_the_vault_and_port(
    tmp_path: Path, monkeypatch
):
    """Stubs out ``run_server`` itself -- the real server is already
    covered end-to-end in ``test_canvas_server.py``; this test only
    confirms the CLI wires ``--port``/the vault path through correctly,
    without actually blocking on ``serve_forever()``."""
    calls = []
    monkeypatch.setattr(
        "handbook.sync.cli.run_server",
        lambda vault_root, *, port: calls.append((vault_root, port)),
    )
    config_path = tmp_path / "settings.toml"
    vault_path = tmp_path / "vault"
    main(
        ["init", "--handle", "tourist", "--vault", str(vault_path)],
        config_path=config_path,
    )

    exit_code = main(
        ["canvas", "--serve", "--port", "9999"], config_path=config_path
    )

    assert exit_code == 0
    assert calls == [(vault_path, 9999)]


def test_canvas_serve_reports_a_taken_port_without_a_traceback(
    tmp_path: Path, monkeypatch
):
    def _boom(*_args, **_kwargs):
        raise OSError("Address already in use")

    monkeypatch.setattr("handbook.sync.cli.run_server", _boom)
    config_path = tmp_path / "settings.toml"
    vault_path = tmp_path / "vault"
    main(
        ["init", "--handle", "tourist", "--vault", str(vault_path)],
        config_path=config_path,
    )

    exit_code = main(["canvas", "--serve"], config_path=config_path)

    assert exit_code == 1


# -- parser -----------------------------------------------------------------


def test_missing_subcommand_exits_nonzero_via_argparse():
    with pytest.raises(SystemExit) as excinfo:
        main([])

    assert excinfo.value.code != 0


@pytest.mark.parametrize("option", [["search", "x", "--limit"], ["sync", "--count"]])
@pytest.mark.parametrize("number", ["0", "-3", "ten"])
def test_asking_for_none_or_fewer_is_refused(option: list[str], number: str, capsys):
    with pytest.raises(SystemExit) as excinfo:
        main([*option, number])

    assert excinfo.value.code == 2
    assert "isn't a number from 1 up" in capsys.readouterr().err


def test_problems_that_look_alike_are_named(
    tmp_path: Path, cf_submission_payload, capsys
):
    """It used to say "see `cp-handbook status`", which never listed them."""
    config_path = tmp_path / "settings.toml"
    main(
        ["init", "--handle", "tourist", "--vault", str(tmp_path / "vault")],
        config_path=config_path,
    )
    names = ["Binary Exponentiation", "Binary Exponentation", "Sum (Easy)", "Sum (Bad)"]
    client = _client(
        [
            cf_submission_payload(id=n, contest_id=n, name=name)
            for n, name in enumerate(names, start=1)
        ]
    )
    capsys.readouterr()

    main(["sync"], config_path=config_path, client=client)

    printed = capsys.readouterr().out.splitlines()
    assert [line for line in printed if "twice" in line] == [
        "\u26a0 Possibly the same problem twice: "
        "Binary Exponentiation / Binary Exponentation"
    ]


def test_a_first_sync_does_not_list_every_topic_there_is(
    tmp_path: Path, cf_submission_payload, capsys
):
    config_path = tmp_path / "settings.toml"
    vault_path = str(tmp_path / "vault")
    main(
        ["init", "--handle", "tourist", "--vault", vault_path], config_path=config_path
    )
    tags = tuple(f"topic {number}" for number in range(9))
    client = _client([cf_submission_payload(id=1, tags=tags)])

    main(["sync"], config_path=config_path, client=client)

    (line,) = (
        line for line in capsys.readouterr().out.splitlines() if "Materialized" in line
    )
    assert line.endswith("Topic 3 (algorithm), Topic 4 (algorithm) and 5 more")


def test_a_rebuild_says_which_notes_it_wrote_again(
    tmp_path: Path, cf_submission_payload, capsys
):
    config_path, vault_path = tmp_path / "settings.toml", tmp_path / "vault"
    main(
        ["init", "--handle", "tourist", "--vault", str(vault_path)],
        config_path=config_path,
    )
    client = _client([cf_submission_payload(id=1)])
    main(["sync"], config_path=config_path, client=client)
    (vault_path / "Problems" / "sample-problem.md").unlink()

    main(["sync", "--rebuild-history"], config_path=config_path)
    assert "Written again, having no note: Sample Problem" in capsys.readouterr().out

    main(["sync", "--rebuild-history"], config_path=config_path)
    assert "Written again" not in capsys.readouterr().out


def test_the_link_to_the_canvas_works_with_a_space_in_the_path(
    tmp_path: Path, capsys
):
    config_path, vault_path = tmp_path / "settings.toml", tmp_path / "my vault"
    main(
        ["init", "--handle", "tourist", "--vault", str(vault_path)],
        config_path=config_path,
    )

    main(["canvas"], config_path=config_path)

    canvas = vault_path / ".handbook" / "canvas" / "canvas.html"
    assert canvas.exists()
    assert canvas.as_uri() in capsys.readouterr().out
    assert " " not in canvas.as_uri()


def test_nothing_typed_is_taken_for_markup(
    tmp_path: Path, cf_submission_payload, capsys
):
    """Rich reads `[red]` and `:bug:` as instructions, and stops at a `[/b]`
    that closes nothing -- after the sync is done, but with a traceback."""
    config_path, vault = tmp_path / "settings.toml", tmp_path / "[cp] vault"
    init = ["init", "--handle", "tourist", "--vault", str(vault)]
    main(init, config_path=config_path)
    title = "a[/b] and a[i] :notes:"
    client = _client([cf_submission_payload(id=1, name=title)])
    main(["sync"], config_path=config_path, client=client)
    note = vault / "Problems" / "a-b-and-a-i-notes.md"
    text = note.read_text(encoding="utf-8")
    text = text.replace("- None yet -- nice.", "- read x[/y] :bug:")
    note.write_text(text, encoding="utf-8")

    assert main(["sync"], config_path=config_path, client=client) == 0
    assert main(["status"], config_path=config_path) == 0
    assert main(["search", "read"], config_path=config_path) == 0
    assert main(["search", "zz[i]"], config_path=config_path) == 0
    assert main(["canvas"], config_path=config_path) == 0

    shown = " ".join(capsys.readouterr().out.split())
    assert title in shown
    assert "read x[/y] :bug: (mistake)" in shown
    assert "Nothing found for 'zz[i]'." in shown
    assert shown.count(str(vault)) >= 8


def test_a_damaged_file_is_named_instead_of_a_traceback(
    tmp_path: Path, cf_submission_payload, capsys
):
    config_path, vault = tmp_path / "settings.toml", tmp_path / "vault"
    init = ["init", "--handle", "tourist", "--vault", str(vault)]
    main(init, config_path=config_path)
    client = _client([cf_submission_payload(id=1)])
    main(["sync"], config_path=config_path, client=client)
    state = vault / ".handbook" / "sync" / "state.json"
    state.write_text("<<<<<<< HEAD\n", encoding="utf-8")

    for command in (["sync"], ["sync", "--rebuild-history"], ["status"], ["canvas"]):
        assert main(command, config_path=config_path, client=client) == 1
        assert f"{state} is damaged" in capsys.readouterr().out
