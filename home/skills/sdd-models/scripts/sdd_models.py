# /// script
# requires-python = ">=3.11"
# dependencies = []
# ///
"""Test the models of other tools and keep the list that sdd-drive may use on this machine.

Usage:
    uv run sdd_models.py check                                the settings, this project, the tools and their models
    uv run sdd_models.py apply --model <tool>/<model> ...     test the models in order and save those that pass
    uv run sdd_models.py exclude [--project <path>]           mark a project as Claude only
    uv run sdd_models.py include [--project <path>]           remove that mark
    uv run sdd_models.py reset                                back up and rebuild invalid settings

Run it from the project. Output is one JSON object on stdout. Nothing runs when this file is imported.
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

EXIT_OK = 0
EXIT_FAILED = 1
EXIT_STATE = 3

TEST_SECONDS = 300
LIST_SECONDS = 60


class Usage(Exception):
    pass


class Parser(argparse.ArgumentParser):
    """argparse, but a mistake raises Usage instead of printing and exiting."""

    def error(self, message):
        raise Usage(message)


def build_parser() -> Parser:
    parser = Parser(prog="sdd_models.py", add_help=False, allow_abbrev=False)
    commands = parser.add_subparsers(dest="command", required=True, parser_class=Parser)
    commands.add_parser("check", add_help=False, allow_abbrev=False)
    apply = commands.add_parser("apply", add_help=False, allow_abbrev=False)
    apply.add_argument("--model", action="append", required=True)
    for name in ("exclude", "include"):
        commands.add_parser(name, add_help=False, allow_abbrev=False).add_argument("--project")
    commands.add_parser("reset", add_help=False, allow_abbrev=False)
    return parser


def main(argv: list[str] | None = None, home: Path | None = None, cwd: Path | None = None,
         tools: dict[str, list[str] | None] | None = None, test_seconds: float = TEST_SECONDS,
         list_seconds: float = LIST_SECONDS, stdout=None, stderr=None) -> int:
    """The keyword arguments replace the real home, folder, tools and time limits in tests."""
    build_parser().parse_args(sys.argv[1:] if argv is None else list(argv))
    return EXIT_OK


if __name__ == "__main__":
    sys.exit(main())
