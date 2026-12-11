"""``aither setup`` subcommand parser."""

from __future__ import annotations

from typing import Callable


def build_setup_parser(subparsers, *, cmd_setup: Callable) -> None:
    """Attach the ``setup`` subcommand to ``subparsers``."""
    setup_parser = subparsers.add_parser(
        "setup", help="Interactive Aither setup wizard",
        description="Configure Aither TUI with an interactive wizard. "
        "Run a specific section: "
        "aither setup connect|mcp|model|tts|terminal|gateway|tools|agent")
    setup_parser.add_argument(
        "section", nargs="?",
        choices=["connect", "mcp", "model", "tts", "terminal", "gateway", "tools", "agent"],
        default=None, help="Run a specific setup section instead of the full wizard")
    setup_parser.add_argument(
        "--non-interactive", action="store_true",
        help="Non-interactive mode (use defaults/env vars)")
    setup_parser.add_argument(
        "--reset", action="store_true", help="Reset configuration to defaults")
    setup_parser.add_argument(
        "--reconfigure", action="store_true",
        help="(Default on existing installs.) Re-run the full wizard, "
        "showing current values as defaults.")
    setup_parser.add_argument(
        "--quick", action="store_true",
        help="On existing installs: only prompt for items that are missing "
        "or unset, instead of running the full reconfigure wizard.")
    setup_parser.set_defaults(func=cmd_setup)
