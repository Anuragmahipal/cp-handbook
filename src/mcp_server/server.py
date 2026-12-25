"""``cp-handbook-mcp``: the MCP server, for an assistant to start and talk to.

It speaks MCP over stdin and stdout, which is how Claude Code, Claude
Desktop and most other clients run a server on the same computer. See
"Use it from an AI assistant" in ``README.md`` for how to set one up.
"""

from __future__ import annotations

import argparse
import inspect
import sys
from pathlib import Path

from mcp.server.fastmcp import FastMCP
from mcp.types import ToolAnnotations

from mcp_server.tools import HandbookTools

INSTRUCTIONS = """\
These are the user's own revision notes on competitive programming: the
problems they solved, and the algorithms, patterns, mistakes and contests
around them. They learn by writing them.

So help them think instead of thinking for them. Ask what the key insight
was before offering one. Quote their own notes back to them. Point out
connections they haven't made and mistakes that keep coming back. Quiz
them on what's due.

fill_section is for taking down what they said, when they ask you to.
Everything else they write themselves, in Obsidian."""

_READS = ToolAnnotations(readOnlyHint=True, openWorldHint=False)
_FILLS_IN = ToolAnnotations(
    readOnlyHint=False,
    destructiveHint=False,
    idempotentHint=False,
    openWorldHint=False,
)


def build_server(vault_root: Path | None = None) -> FastMCP:
    """A server for the vault at ``vault_root``, or by default for the one
    in the settings."""
    tools = HandbookTools(vault_root)
    server = FastMCP("cp-handbook", instructions=INSTRUCTIONS, log_level="WARNING")
    for tool, hints in (
        (tools.search_notes, _READS),
        (tools.read_note, _READS),
        (tools.related_notes, _READS),
        (tools.review_queue, _READS),
        (tools.recurring_mistakes, _READS),
        (tools.fill_section, _FILLS_IN),
    ):
        server.add_tool(tool, description=inspect.getdoc(tool), annotations=hints)
    return server


def main(argv: list[str] | None = None) -> int:
    """Entry point. Serves until the client hangs up."""
    parser = argparse.ArgumentParser(
        prog="cp-handbook-mcp",
        description="Lets an AI assistant look things up in your vault, over MCP.",
    )
    parser.add_argument(
        "--vault",
        type=Path,
        help="Vault directory (default: the one in cp-handbook's settings).",
    )
    args = parser.parse_args(argv)
    if sys.stdin.isatty():
        print(
            "This is meant to be started by an MCP client, such as Claude Code. "
            "Ctrl+C to stop.",
            file=sys.stderr,
        )
    # A client's settings aren't a shell, so nobody has expanded a "~" yet.
    build_server(args.vault.expanduser() if args.vault else None).run()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
