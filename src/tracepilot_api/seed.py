import argparse
import hashlib
import json
from datetime import UTC, datetime, timedelta
from pathlib import Path

from sqlalchemy import select

from tracepilot_api.db import make_session_factory
from tracepilot_api.models import ApiKey, Organization, Project, Trace
from tracepilot_api.schemas import TraceIn
from tracepilot_api.security import issue_key
from tracepilot_api.services.ingest import ingest


def main(argv=None):
    parser = argparse.ArgumentParser()
    parser.add_argument("--dev-keys-file")
    args = parser.parse_args(argv)
    factory = make_session_factory()
    with factory.begin() as db:
        org = db.scalar(
            select(Organization)
            .where(Organization.name == "Synthetic demo organization")
            .order_by(Organization.created_at)
        )
        if org is None:
            org = Organization(name="Synthetic demo organization")
            db.add(org)
            db.flush()
        projects = {}
        for name in ("Synthetic demo", "Synthetic empty"):
            project = db.scalar(
                select(Project).where(Project.name == name, Project.is_demo.is_(True))
            )
            if project is None:
                project = Project(name=name, is_demo=True, organization_id=org.id)
                db.add(project)
                db.flush()
            elif project.organization_id != org.id:
                project.organization_id = org.id
            projects[name] = project
        project_ids = {name: project.id for name, project in projects.items()}
    demo_id = project_ids["Synthetic demo"]
    anchor = datetime.now(UTC).replace(microsecond=0)
    with factory() as db:
        for n in range(150):
            trace_id = hashlib.sha256(f"tracepilot-seed:{n}".encode()).hexdigest()[:32]
            if db.get(Trace, (demo_id, trace_id)):
                continue
            failed = n % 11 == 0
            start = anchor if n < 30 else anchor - timedelta(minutes=n * 3)
            session = f"synthetic-session-{n // 5:02d}" if n % 7 else None
            spans = [
                dict(
                    span_id=hashlib.sha256(f"span:root:{n}".encode()).hexdigest()[:16],
                    parent_span_id=None,
                    name="support.request",
                    kind="internal",
                    started_at=start,
                    ended_at=start + timedelta(milliseconds=450),
                    status="error" if failed else "ok",
                )
            ]
            root_id = spans[0]["span_id"]
            lookup_id = hashlib.sha256(f"span:lookup:{n}".encode()).hexdigest()[:16]
            spans.append(
                dict(
                    span_id=lookup_id,
                    parent_span_id=root_id,
                    name="orders.lookup",
                    kind="tool",
                    started_at=start + timedelta(milliseconds=10),
                    ended_at=start + timedelta(milliseconds=60),
                    status="error" if failed else "ok",
                    error_type="TimeoutError" if failed else None,
                )
            )
            if not failed:
                spans.extend(
                    [
                        dict(
                            span_id=hashlib.sha256(f"span:kb:{n}".encode()).hexdigest()[:16],
                            parent_span_id=root_id,
                            name="kb.search",
                            kind="retrieval",
                            started_at=start + timedelta(milliseconds=30),
                            ended_at=start + timedelta(milliseconds=180),
                            status="ok",
                        ),
                        dict(
                            span_id=hashlib.sha256(f"span:reply:{n}".encode()).hexdigest()[:16],
                            parent_span_id=root_id,
                            name="reply.generate",
                            kind="llm",
                            started_at=start + timedelta(milliseconds=80),
                            ended_at=start + timedelta(milliseconds=440),
                            status="error" if n % 13 == 0 else "ok",
                            model="mock-support-v2" if n % 2 else "mock-support-v1",
                            input_tokens=120,
                            output_tokens=28,
                            error_type="RateLimitError" if n % 13 == 0 else None,
                        ),
                    ]
                )
            payload = TraceIn(
                trace_id=trace_id,
                environment=("development", "staging", "production")[n % 3],
                session_id=session,
                service="kb-assistant" if n % 4 == 0 else "support-api",
                spans=spans,
            )
            for span in payload.spans:
                if span.kind == "llm":
                    span.provider = "local" if n % 17 == 0 else "mock"
                    span.prompt_version = (
                        "support-v2" if span.model == "mock-support-v2" else "support-v1"
                    )
                    span.cached_input_tokens = 30 if n % 3 == 0 else None
            ingest(db, demo_id, payload)
    from tracepilot_api.datasets import load_synthetic

    load_synthetic(demo_id, factory=make_session_factory())
    from tracepilot_api.routes.prompts_experiments import seed_demo_prompts

    seed_demo_prompts(demo_id, factory)
    output = []
    with factory.begin() as db:
        output = []
        if args.dev_keys_file:
            for name, project in projects.items():
                project = db.get(Project, project_ids[name])
                db.query(ApiKey).filter(
                    ApiKey.project_id == project.id,
                    ApiKey.name == "dev-proxy",
                    ApiKey.revoked_at.is_(None),
                ).update({ApiKey.revoked_at: datetime.now(UTC)})
                raw, digest = issue_key()
                db.add(ApiKey(project_id=project.id, key_digest=digest, name="dev-proxy"))
                output.append({"id": str(project.id), "name": name, "key": raw})
    if args.dev_keys_file:
        path = Path(args.dev_keys_file)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps({"projects": output}, indent=2) + "\n", encoding="utf-8")
    print("Synthetic demo: 150 deterministic traces")
    print("Synthetic empty: 0 traces")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
