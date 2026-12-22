"""TracePilot command line interface."""

import argparse

from tracepilot import __version__
from tracepilot.evaluate import finish, run_evaluation


def main() -> None:
    parser = argparse.ArgumentParser(prog="tracepilot", description="TracePilot developer tools")
    parser.add_argument("--version", action="version", version=__version__)
    commands = parser.add_subparsers(dest="command")
    evaluate = commands.add_parser("evaluate", help="run an evaluation and apply quality gates")
    evaluate.add_argument("--config", required=True, help="YAML evaluation configuration")
    evaluate.add_argument("--baseline", help="override baseline prompt reference")
    evaluate.add_argument("--output", help="directory for report.json and junit.xml")
    evaluate.add_argument("--timeout", type=float, default=600.0, help="overall timeout in seconds")
    evaluate.add_argument("--poll-interval", type=float, default=2.0, help="poll delay in seconds")
    evaluate.add_argument("--api-url", help="API URL (defaults to TRACEPILOT_API_URL)")
    args = parser.parse_args()
    if args.command == "evaluate":
        if args.timeout <= 0 or args.poll_interval < 0:
            parser.error("--timeout must be positive and --poll-interval nonnegative")
        raise SystemExit(
            finish(
                run_evaluation(
                    args.config,
                    baseline_override=args.baseline,
                    api_url=args.api_url,
                    timeout=args.timeout,
                    poll_interval=args.poll_interval,
                ),
                args.output,
            )
        )


if __name__ == "__main__":
    main()
