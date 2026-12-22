"""OTLP staging finaliser entry point: ``python -m tracepilot_api.otlp finalize``."""

import argparse

from tracepilot_api.db import make_session_factory
from tracepilot_api.routes.ingest_extensions import finalize_staged


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("command", choices=["finalize"])
    args = parser.parse_args()
    if args.command == "finalize":
        factory = make_session_factory()
        try:
            with factory() as db:
                print(f"finalized_traces: {finalize_staged(db)}")
        finally:
            factory.kw["bind"].dispose()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
