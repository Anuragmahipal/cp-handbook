"""``cp-handbook`` command-line interface: init / sync / search / status / canvas.

Kept deliberately thin: every subcommand handler resolves a
:class:`~handbook.sync.config.SyncConfig`, then delegates to
:mod:`handbook.sync.pipeline` or :mod:`handbook.sync.state` for
anything that isn't purely about argument parsing or console output.
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

from rich.console import Console
from rich.markup import escape
from rich.table import Table

from handbook import git
from handbook.canvas import run_server
from handbook.core.folders import knowledge_folders
from handbook.exceptions import GitError, HandbookError
from handbook.models import Problem
from handbook.renderers.canvas_renderer import CanvasRenderer
from handbook.search import search
from handbook.sync.codeforces import (
    CodeforcesAPIError,
    CodeforcesClient,
    CodeforcesTransportError,
)
from handbook.sync.config import SyncConfig
from handbook.sync.pipeline import (
    RebuildReport,
    SyncReport,
    load_current_graph,
    run_rebuild,
    run_sync,
)
from handbook.sync.state import SyncState
from handbook.sync.vault import load_vault
from handbook.utils.filesystem import ensure_directory

console = Console(emoji=False)
"""Rich reads ``[bold]`` as an instruction, so everything that isn't written
in this module -- names, paths, messages -- is escaped before it's printed."""

_LISTED_IN_COMMIT = 20
"""How many problems a commit message lists by name."""


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="cp-handbook",
        description="Sync solved Codeforces problems into the CP Handbook vault.",
    )
    subparsers = parser.add_subparsers(dest="command", required=True)

    init_parser = subparsers.add_parser(
        "init", help="Configure a Codeforces handle and vault location."
    )
    init_parser.add_argument("--handle", help="Codeforces handle.")
    init_parser.add_argument("--vault", help="Vault directory.")
    init_parser.add_argument(
        "--git",
        action="store_true",
        help=(
            "Make the vault a git repository of its own, so that every sync can "
            "be committed to it. Nothing is ever pushed."
        ),
    )

    sync_parser = subparsers.add_parser(
        "sync", help="Fetch new accepted submissions and update the vault."
    )
    sync_parser.add_argument(
        "--handle", help="Override the configured Codeforces handle for this run."
    )
    sync_parser.add_argument(
        "--count",
        type=_one_or_more,
        default=10_000,
        help="Max submissions to fetch from Codeforces (default: 10000).",
    )
    sync_parser.add_argument(
        "--rebuild-history",
        action="store_true",
        help=(
            "Rebuild everything derived from the saved submission history: the "
            "graph, the notebook and the learning history, which starts over "
            "without the milestones in between. Works offline, keeps every note, "
            "and checks that a second run gives the same result."
        ),
    )

    search_parser = subparsers.add_parser(
        "search",
        help="Search titles, aliases, tags and everything written in the notes.",
    )
    search_parser.add_argument("query", nargs="+", help="Words to look for.")
    search_parser.add_argument(
        "--kind",
        choices=sorted(klass.KIND for klass in knowledge_folders().values()),
        help="Only show this kind of note.",
    )
    search_parser.add_argument(
        "--limit",
        type=_one_or_more,
        default=10,
        help="Show at most this many results (default: 10).",
    )

    subparsers.add_parser("status", help="Show configuration and sync state.")

    canvas_parser = subparsers.add_parser(
        "canvas",
        help="Render the current vault as an interactive HTML canvas.",
    )
    canvas_parser.add_argument(
        "--output",
        help=(
            "Directory to write canvas.html into "
            "(default: <vault>/.handbook/canvas)."
        ),
    )
    canvas_parser.add_argument(
        "--serve",
        action="store_true",
        help=(
            "Serve the canvas over HTTP instead of writing a static file, "
            "so dragging a node persists its position (Ctrl+C to stop)."
        ),
    )
    canvas_parser.add_argument(
        "--port",
        type=int,
        default=8765,
        help="Port to serve on with --serve (default: 8765).",
    )

    return parser


def _one_or_more(text: str) -> int:
    """The value of an option that says how many."""
    if not text.isdecimal() or int(text) < 1:
        raise argparse.ArgumentTypeError(f"{text!r} isn't a number from 1 up")
    return int(text)


def main(
    argv: list[str] | None = None,
    *,
    config_path: Path | None = None,
    client: CodeforcesClient | None = None,
) -> int:
    """Entry point. Returns a process exit code.

    ``config_path`` and ``client`` are test seams -- production callers
    (the installed ``cp-handbook`` console script) never pass them, so
    they default to the real settings file (see :mod:`handbook.config`)
    and a real :class:`CodeforcesClient` respectively.
    """
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        return _run_command(args, config_path=config_path, client=client)
    except HandbookError as error:
        console.print(f"[red]{escape(str(error))}[/red]")
        return 1


def _run_command(
    args: argparse.Namespace,
    *,
    config_path: Path | None,
    client: CodeforcesClient | None,
) -> int:
    if args.command == "init":
        return cmd_init(args, config_path=config_path)
    if args.command == "sync":
        return cmd_sync(args, config_path=config_path, client=client)
    if args.command == "search":
        return cmd_search(args, config_path=config_path)
    if args.command == "status":
        return cmd_status(args, config_path=config_path)
    if args.command == "canvas":
        return cmd_canvas(args, config_path=config_path)
    raise AssertionError(args.command)  # pragma: no cover - argparse knows them all


def cmd_init(args: argparse.Namespace, *, config_path: Path | None = None) -> int:
    config = SyncConfig.load(config_path)

    handle = args.handle or _prompt("Codeforces handle", default=config.handle)
    if not handle:
        console.print("[red]A Codeforces handle is required.[/red]")
        return 1

    default_vault = (
        str(config.vault_path) if config.vault_path else str(Path.cwd() / "vault")
    )
    vault_raw = args.vault or _prompt("Vault directory", default=default_vault)
    if not vault_raw:
        console.print("[red]A vault directory is required.[/red]")
        return 1
    vault_path = Path(vault_raw).expanduser().resolve()
    ensure_directory(vault_path)

    config.handle = handle
    config.vault_path = vault_path
    config.save()

    console.print(
        f"[green]\u2713[/green] Configured handle [bold]{escape(handle)}[/bold] "
        f"and vault at [bold]{escape(str(vault_path))}[/bold]."
    )
    console.print(f"  Config written to {escape(str(config.config_path))}")
    failed = _start_repository(SyncConfig.load(config_path)) if args.git else 0
    console.print(
        "\nRun [bold]cp-handbook sync[/bold] to fetch your accepted submissions."
    )
    return failed


def _start_repository(config: SyncConfig) -> int:
    """Make the vault a repository, and commit what's in it already, so that
    the next sync's changes can be told from what was there before."""
    vault = config.vault_path
    assert vault is not None
    try:
        if git.is_repository(vault):
            console.print("  The vault is a git repository already.")
        else:
            git.create_repository(vault)
            console.print("  The vault is a git repository now.")
            git.commit_vault(vault, "Start keeping the vault's history")
    except GitError as error:
        console.print(f"[yellow]\u26a0 Git: {escape(str(error))}.[/yellow]")
        return 1
    console.print(f"  Git: {_git_status(config)}")
    return 0


def _commit_vault(config: SyncConfig, message: str) -> None:
    """Commit what changed, if the settings ask for it and the vault is a
    repository. Whatever goes wrong here, the sync itself is done."""
    vault = config.vault_path
    if not config.auto_commit or vault is None or not git.is_repository(vault):
        return
    try:
        commit = git.commit_vault(vault, message)
    except GitError as error:
        console.print(
            f"[yellow]\u26a0 Vault not committed: {escape(str(error))}.[/yellow]"
        )
        return
    if commit is not None:
        subject = message.partition("\n")[0]
        console.print(f"Committed to the vault: {commit} {escape(subject)}")


def _commit_message(report: SyncReport) -> str:
    """What was synced: the counts in the subject, the problems below it."""
    changes = {
        "solved": [synced.item for synced in report.imported],
        "attempted": report.attempted,
        "updated": report.updated,
        "repaired": report.repaired,
    }
    counts = [f"{len(found)} {what}" for what, found in changes.items() if found]
    lines = [f"Sync {report.handle}" + (f": {', '.join(counts)}" if counts else "")]
    for what, found in changes.items():
        if not found:
            continue
        lines += ["", f"{what.capitalize()}:"]
        lines += [
            f"- {problem.contest_id or ''}{problem.index} {problem.title}"
            for problem in found[:_LISTED_IN_COMMIT]
        ]
        if len(found) > _LISTED_IN_COMMIT:
            lines.append(f"- and {len(found) - _LISTED_IN_COMMIT} more")
    return "\n".join(lines)


def _prompt(label: str, *, default: str | None) -> str:
    """Prompt interactively, or fall back to ``default`` when there's no TTY
    (a non-interactive test/CI invocation) rather than blocking forever."""
    if not sys.stdin.isatty():
        return default or ""
    suffix = f" [{default}]" if default else ""
    value = input(f"{label}{suffix}: ").strip()
    return value or (default or "")


def cmd_sync(
    args: argparse.Namespace,
    *,
    config_path: Path | None = None,
    client: CodeforcesClient | None = None,
) -> int:
    config = SyncConfig.load(config_path)
    if not config.is_initialized:
        console.print(
            "[red]Not configured yet.[/red] Run [bold]cp-handbook init[/bold] first."
        )
        return 1

    handle = args.handle or config.handle
    cf_client = client if client is not None else CodeforcesClient()
    assert config.vault_path is not None  # guaranteed by is_initialized above

    if args.rebuild_history:
        console.print(
            f"[yellow]Rebuilding history for [bold]{escape(handle)}[/bold]...[/yellow]"
        )
        try:
            report = run_rebuild(handle, vault_root=config.vault_path, client=cf_client)
        except Exception as exc:
            console.print(f"[red]Rebuild failed:[/red] {escape(str(exc))}")
            return 1
        _print_rebuild_report(report)
        _commit_vault(config, f"Rebuild the history of {handle}")
        return 0

    vault = escape(str(config.vault_path))
    console.print(f"Syncing [bold]{escape(handle)}[/bold] -> {vault} ...")
    try:
        report = run_sync(
            handle, vault_root=config.vault_path, client=cf_client, count=args.count
        )
    except CodeforcesAPIError as exc:
        console.print(f"[red]Codeforces API error:[/red] {escape(str(exc))}")
        return 1
    except CodeforcesTransportError as exc:
        console.print(f"[red]Network error:[/red] {escape(str(exc))}")
        return 1

    _print_report(report)
    _commit_vault(config, _commit_message(report))
    return 0


def _print_report(report: SyncReport) -> None:
    console.print(
        f"Fetched {report.fetched_submissions} submissions "
        f"({report.newly_accepted} new accepted)."
    )

    if report.imported:
        table = Table(title="New problems imported")
        table.add_column("Problem")
        table.add_column("Rating")
        table.add_column("Revision note")
        for synced in report.imported:
            table.add_row(
                escape(synced.item.title),
                str(synced.item.rating) if synced.item.rating is not None else "\u2014",
                escape(str(synced.note_paths.markdown_path)),
            )
        console.print(table)
    else:
        console.print("No new problems to import.")

    if report.attempted:
        console.print(f"Attempted, not solved yet: {_titles(report.attempted)}")
    if report.updated:
        console.print(f"Updated: {_titles(report.updated)}")
    _print_repairs(report.repaired)
    _print_warnings(report.warnings)

    _print_look_alikes(report)

    if report.notebook_pages:
        folder = report.notebook_pages[0].html_path.parent.parent
        console.print(
            f"Compiled [bold]{len(report.notebook_pages)}[/bold] notebook "
            f"page(s) into {escape(str(folder))}/"
        )

    if report.materialization is not None and report.materialization.created:
        created = [
            f"{m.item.title} ({m.item.KIND})" for m in report.materialization.created
        ]
        console.print(
            f"Materialized [bold]{len(created)}[/bold] new knowledge item(s): "
            f"{_listed(created)}"
        )
    if report.materialization is not None and report.materialization.warnings:
        _print_warnings(report.materialization.warnings)

    if report.notebook_site is not None and report.notebook_site.pages:
        console.print(
            f"Notebook site: [bold]{len(report.notebook_site.pages)}[/bold] page(s), "
            f"dashboard at {escape(str(report.notebook_site.dashboard_path))}"
        )

    if report.evolution is not None and not report.evolution.is_empty:
        parts = []
        if report.evolution.learning_events:
            parts.append(
                f"{len(report.evolution.learning_events)} new learning event(s)"
            )
        if report.evolution.knowledge_growth:
            parts.append(
                f"{len(report.evolution.knowledge_growth)} knowledge growth update(s)"
            )
        if report.evolution.mastery_changes:
            parts.append(f"{len(report.evolution.mastery_changes)} mastery change(s)")
        console.print("Evolution: " + ", ".join(parts))

    console.print(
        f"\n[bold]{report.total_known_problems}[/bold] known problems  \u00b7  "
        f"graph: {report.graph_node_count} nodes / {report.graph_edge_count} edges"
    )


def _print_rebuild_report(report: RebuildReport) -> None:
    console.print(
        f"Rebuilt [bold]{report.problems_rebuilt}[/bold] problems "
        f"({report.solved_problems} solved, {report.unsolved_problems} unsolved) "
        f"from {report.total_submissions} submissions."
    )
    if report.restored:
        console.print(f"Written again, having no note: {_titles(report.restored)}")
    _print_repairs(report.repaired)
    _print_warnings(report.warnings)
    if report.deterministic:
        console.print("Checked: rebuilding a second time gives the same result.")
    else:
        console.print(
            "[yellow]\u26a0 Rebuilding a second time gave a different result. "
            "That's a bug in cp-handbook; your notes are fine.[/yellow]"
        )
    console.print(
        f"\ngraph: {report.graph_node_count} nodes / {report.graph_edge_count} edges"
    )


def _print_repairs(repaired: list[Problem]) -> None:
    if repaired:
        console.print(
            "[green]\u2713[/green] Got back the names, ratings and tags an earlier "
            f"rebuild had removed: {_titles(repaired)}"
        )


def _print_warnings(warnings: list[str]) -> None:
    for warning in warnings:
        console.print(f"[yellow]\u26a0 {escape(warning)}[/yellow]")


def _print_look_alikes(report: SyncReport) -> None:
    """Name the problems that might be the same one twice."""
    if report.duplicate_report is None or report.notebook_site is None:
        return
    titles = {page.item_id: page.title for page in report.notebook_site.pages}
    groups = [
        *report.duplicate_report.duplicate_titles,
        *report.duplicate_report.near_duplicate_names,
    ]
    for group in groups:
        names = " / ".join(titles.get(i, i) for i in group.node_ids)
        console.print(
            f"[yellow]\u26a0 Possibly the same problem twice: {escape(names)}[/yellow]"
        )


def _titles(problems: list[Problem]) -> str:
    return _listed([problem.title for problem in problems])


def _listed(names: list[str], *, limit: int = 5) -> str:
    shown = ", ".join(escape(name) for name in names[:limit])
    rest = len(names) - limit
    return f"{shown} and {rest} more" if rest > 0 else shown


def cmd_search(args: argparse.Namespace, *, config_path: Path | None = None) -> int:
    """Look something up in the vault as it is right now, without syncing."""
    config = SyncConfig.load(config_path)
    if not config.is_initialized:
        console.print(
            "[red]Not configured yet.[/red] Run [bold]cp-handbook init[/bold] first."
        )
        return 1

    assert config.vault_path is not None
    query = " ".join(args.query)
    # One more than is shown, to be able to say that there are more.
    hits = search(
        load_vault(config.vault_path), query, kind=args.kind, limit=args.limit + 1
    )
    for hit in hits[: args.limit]:
        console.print(
            f"[bold]{escape(hit.item.title)}[/bold]  "
            f"[dim]{hit.item.kind} \u00b7 {escape(hit.note or 'note deleted')}[/dim]",
            soft_wrap=True,
        )
        if hit.snippet:
            by_title = hit.where in ("title", "similar title")
            label = "" if by_title else f"[dim]{escape(hit.where)}:[/dim] "
            console.print(
                f"  {label}{escape(hit.snippet)}", highlight=False, soft_wrap=True
            )
    if not hits:
        console.print(f"Nothing found for {escape(repr(query))}.")
    elif len(hits) > args.limit:
        console.print("\nThere are more. Use --limit or --kind, or add a word.")
    return 0


def cmd_status(args: argparse.Namespace, *, config_path: Path | None = None) -> int:
    config = SyncConfig.load(config_path)

    table = Table(title="cp-handbook status", show_header=False)
    not_set = "[red]not set[/red]"
    vault = escape(str(config.vault_path)) if config.vault_path else not_set
    table.add_row("Settings", escape(str(config.config_path)))
    table.add_row("Handle", escape(config.handle) if config.handle else not_set)
    table.add_row("Vault", vault)

    if not config.is_initialized:
        console.print(table)
        console.print("\nRun [bold]cp-handbook init[/bold] to get started.")
        return 0

    assert config.vault_path is not None
    table.add_row("Git", _git_status(config))
    state = SyncState(config.vault_path)
    table.add_row("Known problems", str(state.problem_count()))
    table.add_row("Imported submissions", str(state.imported_count()))
    table.add_row(
        "Last synced",
        state.last_synced_at.strftime("%Y-%m-%d %H:%M:%S")
        if state.last_synced_at
        else "never",
    )
    console.print(table)

    if state.last_synced_at is None:
        console.print(
            "\nRun [bold]cp-handbook sync[/bold] to fetch your accepted submissions."
        )
    return 0


def _git_status(config: SyncConfig) -> str:
    """Are syncs committed, and if not, what's in the way?"""
    assert config.vault_path is not None
    if not config.auto_commit:
        return "syncs aren't committed (auto_commit is off in the settings)"
    if not git.is_repository(config.vault_path):
        return "the vault isn't a repository (cp-handbook init --git makes it one)"
    return "every sync is committed to the vault"


def cmd_canvas(args: argparse.Namespace, *, config_path: Path | None = None) -> int:
    """Render the vault's current knowledge graph as an HTML canvas.

    Read-only: builds the graph from what's already known (see
    ``handbook.sync.pipeline.load_current_graph``) and either writes it
    out as a static file (default), or serves it over HTTP with
    ``--serve`` so a dragged node's position actually persists via
    ``handbook.canvas.CanvasLayoutStore``. No Codeforces call either
    way -- see ``docs/ARCHITECTURE_NOTES_CANVAS.md``.
    """
    config = SyncConfig.load(config_path)
    if not config.is_initialized:
        console.print(
            "[red]Not configured yet.[/red] Run [bold]cp-handbook init[/bold] first."
        )
        return 1

    assert config.vault_path is not None

    if args.serve:
        return _serve_canvas(config.vault_path, port=args.port)

    graph = load_current_graph(config.vault_path)

    output_dir = (
        Path(args.output).expanduser().resolve()
        if args.output
        else config.vault_path / ".handbook" / "canvas"
    )
    title = f"CP Handbook \u2014 Canvas ({config.handle})" if config.handle else None
    result = (
        CanvasRenderer().render(graph, title=title)
        if title
        else CanvasRenderer().render(graph)
    )
    path = result.write(output_dir, filename="canvas.html")

    console.print(
        f"Canvas rendered: [bold]{len(graph)}[/bold] node(s), "
        f"[bold]{len(graph.edges())}[/bold] edge(s) -> {escape(str(path))}"
    )
    console.print(f"Open it in a browser: [bold]{path.resolve().as_uri()}[/bold]")
    return 0


def _serve_canvas(vault_path: Path, *, port: int) -> int:
    """Run the embedded canvas server in the foreground until Ctrl+C.

    Just delegates to ``handbook.canvas.run_server`` and translates the
    ways it can end (interrupted, or the port's already taken) into CLI
    output -- the CLI layer knows nothing about HTTP itself.
    """
    console.print(
        f"Serving canvas at [bold]http://127.0.0.1:{port}[/bold] -- Ctrl+C to stop."
    )
    try:
        run_server(vault_path, port=port)
    except KeyboardInterrupt:
        console.print("\nStopped.")
    except OSError as error:
        console.print(f"[red]Couldn't start the server:[/red] {escape(str(error))}")
        return 1
    return 0


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
