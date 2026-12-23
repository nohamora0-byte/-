"""Command line entry point: whatsapp-report <export file>."""

from __future__ import annotations

import argparse
import os
import sys
from pathlib import Path
from typing import Any

import anthropic

from reporter.report import ReportRequest, run_report


def approve_in_terminal(call: Any) -> bool:
    """Ask the person at the terminal about a paused tool call, and deny when nobody can answer."""
    if not sys.stdin.isatty():
        print(f"Denied paused tool call {call.name}: no terminal to ask")
        return False
    answer = input(f"Allow the agent to run {call.name} with {call.input}? [y/N] ")
    return answer.strip().lower() == "y"


def main(argv: list[str] | None = None) -> int:
    """Run one report and print where it was saved."""
    parser = argparse.ArgumentParser(description="Report on all WhatsApp conversations in an exported file.")
    parser.add_argument("export", type=Path, help="the conversations file exported from the WhatsApp platform")
    parser.add_argument("--period", default="كل الفترة الموجودة في الملف", help="the period the report covers")
    parser.add_argument("--budget-usd", type=int, default=10, help="spend cap for the session, in whole dollars")
    parser.add_argument("--out", type=Path, default=Path("reports"), help="folder the report is saved under")
    args = parser.parse_args(argv)

    missing = [name for name in ("AGENT_ID", "ENVIRONMENT_ID") if not os.environ.get(name)]
    if missing:
        parser.error(f"set {' and '.join(missing)} from claude-lock.json first (see README.md)")
    if not args.export.is_file():
        parser.error(f"no such file: {args.export}")

    request = ReportRequest(
        agent_id=os.environ["AGENT_ID"],
        environment_id=os.environ["ENVIRONMENT_ID"],
        export_path=args.export,
        out_dir=args.out,
        period=args.period,
        budget_cents=args.budget_usd * 100,
    )
    saved = run_report(anthropic.Anthropic(), request, approve=approve_in_terminal)
    print("\n".join(str(path) for path in saved))
    return 0


if __name__ == "__main__":
    sys.exit(main())
