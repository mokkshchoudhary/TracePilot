"""Issue a narrowly scoped, ephemeral key for the seeded synthetic project."""

from __future__ import annotations

import os
import sys

from sqlalchemy import select

from tracepilot_api.db import make_session_factory
from tracepilot_api.models import ApiKey, Project
from tracepilot_api.security import issue_key


def main() -> int:
    github_env = os.environ.get("GITHUB_ENV")
    if not github_env:
        raise RuntimeError("GITHUB_ENV must be set by the GitHub Actions runner")
    scopes = ["evaluations:run", "prompts:read", "traces:read"]
    factory = make_session_factory()
    with factory.begin() as db:
        project = db.scalar(
            select(Project).where(Project.name == "Synthetic demo", Project.is_demo.is_(True))
        )
        if project is None:
            raise RuntimeError("Synthetic demo project is missing; run the seed command first")
        raw, digest = issue_key()
        db.add(ApiKey(project_id=project.id, key_digest=digest, scopes=scopes, name="ci-gate"))

    # Mask first; only the runner's environment file receives the plaintext afterwards.
    print(f"::add-mask::{raw}", flush=True)
    with open(github_env, "a", encoding="utf-8") as output:
        output.write(f"TRACEPILOT_API_KEY={raw}\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
