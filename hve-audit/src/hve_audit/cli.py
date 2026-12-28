"""Command-line entry point for HVE Audit IQ."""

from __future__ import annotations

import argparse
from collections.abc import Sequence

from hve_audit import __version__


def build_parser() -> argparse.ArgumentParser:
    """Create the scaffold CLI parser."""
    parser = argparse.ArgumentParser(
        prog="hve-audit",
        description="GitHub-native evidence-driven SDLC governance.",
    )
    parser.add_argument(
        "--version",
        action="version",
        version=f"%(prog)s {__version__}",
    )
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    """Run the CLI scaffold."""
    parser = build_parser()
    parser.parse_args(argv)
    parser.print_help()
    return 0
