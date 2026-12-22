"""Exit 0 when a Celery worker answers a broker ping."""

import sys

from tracepilot_api.worker import celery_app


def main():
    try:
        replies = celery_app.control.inspect(timeout=2).ping() or {}
    except Exception:
        replies = {}
    if any(value.get("ok") == "pong" for value in replies.values()):
        print("Celery worker ready.")
        return 0
    print("No Celery worker answered.", file=sys.stderr)
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
