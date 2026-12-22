"""Remove only one explicitly named synthetic bench session."""

import argparse

import psycopg

from benchmarks.common import database_url


def safe_cleanup_filter(environment: str, session_id: str) -> bool:
    return environment == "bench" and session_id.startswith("bench-") and len(session_id) > 6


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--run-id", required=True)
    parser.add_argument("--environment", default="bench")
    a = parser.parse_args()
    session_id = f"bench-{a.run_id}"
    if not safe_cleanup_filter(a.environment, session_id):
        raise SystemExit(
            "Refusing cleanup: only environment=bench and a bench-<run-id> session are allowed."
        )
    with psycopg.connect(database_url().replace("postgresql+psycopg://", "postgresql://", 1)) as db:
        with db.cursor() as cur:
            cur.execute(
                "delete from traces where environment=%s and session_id=%s",
                (a.environment, session_id),
            )
            removed = cur.rowcount
    print(f"Removed {removed} synthetic benchmark traces.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
