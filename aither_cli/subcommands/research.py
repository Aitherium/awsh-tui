"""``awsh research`` subcommand parser."""

from __future__ import annotations


def build_research_parser(subparsers) -> None:
    """Attach ``research`` (and ``research law``) to ``subparsers``."""
    from aither_cli.research_cmd import cmd_research

    p = subparsers.add_parser(
        "research",
        help="Multi-peer Aither Fusion Deep Research & Lexifina Global Law (no custom RL model needed)",
        description=(
            "Run Hydra-class multi-peer Deep Research & Writing backed by Aither Fusion tiers, "
            "PeerBoard coordination, Lexifina Global Law (CC0, 213 countries, 972 corpora, keyless MCP), "
            "and Ignis adversarial verification."
        ),
    )
    p.add_argument("question", nargs="*", help="Research, legal, or writing prompt (or `law <action> ...`)")
    p.add_argument("--peers", "-k", type=int, default=4, help="Parallel peer count (1-8, default: 4)")
    p.add_argument("--legal", action="store_true", help="Force Lexifina Global Law primary source lane + citation gate")
    p.add_argument("--no-legal", action="store_true", help="Disable auto-detected Global Law lane")
    p.add_argument("--jurisdiction", "-j", default="", help="Global Law jurisdiction focus (e.g. united-states, germany, uk)")
    p.add_argument("--date", default="", help="Point-in-force date YYYY-MM-DD (or start date for diff)")
    p.add_argument("--date-b", dest="date_b", default="", help="Second date YYYY-MM-DD for `law diff`")
    p.add_argument("--commenced", default="", help="Case start date YYYY-MM-DD for `law check`")
    p.add_argument("--preset", choices=["sovereign", "balanced", "max"], default="sovereign",
                   help="Aither Fusion preset (default: sovereign, $0 local)")
    p.add_argument("--style", choices=["report", "legal_memo", "brief", "essay"], default="",
                   help="Writing output format (auto: legal_memo in legal mode, else report)")
    p.add_argument("--no-web", action="store_true", help="Primary law / offline retrieval only (skip DuckDuckGo web lane)")
    p.add_argument("--base-url", default="", help="Optional OpenAI-compatible base URL override")
    p.add_argument("--model", "-m", default="", help="Optional model override")
    p.add_argument("--max-results", type=int, default=10, help="Max results for `law find`/`law search`")
    p.add_argument("--json", dest="json_out", action="store_true", help="Output structured JSON")
    p.add_argument("--plain", action="store_true", help="Compact stderr progress")
    p.add_argument("--out-file", "-o", default="", help="Write output to a file")

    def _dispatch(args) -> int:
        q = list(getattr(args, "question", None) or [])
        if q and q[0] == "law":
            args.research_sub = "law"
            args.law_action = q[1] if len(q) > 1 else "list_jurisdictions"
            args.target = q[2:]
        elif q and q[0] == "bench":
            args.research_sub = "bench"
            args.target = q[1:]
        else:
            args.research_sub = None
        return cmd_research(args)

    p.set_defaults(func=_dispatch)
