import argparse
import hashlib
import json
from datetime import UTC, datetime, timedelta
from pathlib import Path

from sqlalchemy import select

from tracepilot_api.db import make_session_factory
from tracepilot_api.models import ApiKey, Organization, Project, Trace
from tracepilot_api.schemas import SpanIn, TraceIn
from tracepilot_api.security import issue_key
from tracepilot_api.services.ingest import ingest


def _seed_demo_experiment(project_id, factory):
    """Run a real offline experiment: good prompt v1 against the deliberately weaker v3."""
    from tracepilot_api import jobs
    from tracepilot_api.models import Experiment
    from tracepilot_api.routes.prompts_experiments import ExperimentCreate, persist_experiment
    from tracepilot_api.security import Principal

    name = "Synthetic prompt comparison"
    with factory() as db:
        if db.scalar(
            select(Experiment.id).where(
                Experiment.project_id == project_id, Experiment.name == name
            )
        ):
            return
        body = ExperimentCreate(
            name=name,
            dataset="support-smoke-v1",
            models=["mock-support-v2"],
            prompts=["support-v1", "support-v3"],
            baseline={"prompt": "support-v1", "model": "mock-support-v2"},
        )
        principal = Principal(kind="seed", project_id=project_id)
        _, item_ids = persist_experiment(body, principal, db)
    # Execute inline instead of through Celery, so the demo is complete when the seed exits.
    # Reversed: the overview reports the latest finished run, which should be the good prompt.
    previous, jobs._factory = jobs._factory, factory
    try:
        for item_id in reversed(item_ids):
            jobs.execute_item(str(item_id))
    finally:
        jobs._factory = previous


def main(argv=None):
    parser = argparse.ArgumentParser()
    parser.add_argument("--dev-keys-file")
    parser.add_argument("--demo", action="store_true")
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
        projects: dict[str, Project] = {}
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
        if args.demo:
            from argon2 import PasswordHasher

            from tracepilot_api.models import Membership, User

            user = db.scalar(select(User).where(User.email == "demo-viewer@example.invalid"))
            if user is None:
                user = User(
                    email="demo-viewer@example.invalid",
                    display_name="Demo viewer",
                    password_hash=PasswordHasher().hash(__import__("secrets").token_urlsafe(48)),
                )
                db.add(user)
                db.flush()
            else:
                user.disabled_at = None
            membership = db.get(Membership, (org.id, user.id))
            if membership is None:
                db.add(Membership(organization_id=org.id, user_id=user.id, role="viewer"))
            else:
                membership.role = "viewer"
    demo_id = project_ids["Synthetic demo"]
    anchor = datetime.now(UTC).replace(microsecond=0)
    with factory() as db:
        for n in range(150):
            trace_id = hashlib.sha256(f"tracepilot-seed:{n}".encode()).hexdigest()[:32]
            if db.get(Trace, (demo_id, trace_id)):
                continue
            failed = n % 11 == 0
            # The first 30 share one timestamp (pagination ties); the rest cover about two weeks.
            start = anchor if n < 30 else anchor - timedelta(minutes=n * 135)
            reply_end = 300 + n * 53 % 320
            root_end = 420 if failed else reply_end + 10
            session = f"synthetic-session-{n // 5:02d}" if n % 7 else None
            spans: list[SpanIn] = [
                SpanIn(
                    span_id=hashlib.sha256(f"span:root:{n}".encode()).hexdigest()[:16],
                    parent_span_id=None,
                    name="support.request",
                    kind="internal",
                    started_at=start,
                    ended_at=start + timedelta(milliseconds=root_end),
                    status="error" if failed else "ok",
                )
            ]
            root_id = spans[0].span_id
            lookup_id = hashlib.sha256(f"span:lookup:{n}".encode()).hexdigest()[:16]
            spans.append(
                SpanIn(
                    span_id=lookup_id,
                    parent_span_id=root_id,
                    name="orders.lookup",
                    kind="tool",
                    started_at=start + timedelta(milliseconds=10),
                    ended_at=start + timedelta(milliseconds=410 if failed else 60),
                    status="error" if failed else "ok",
                    error_type="TimeoutError" if failed else None,
                )
            )
            if not failed:
                kb_id = hashlib.sha256(f"span:kb:{n}".encode()).hexdigest()[:16]
                if n % 5 == 0:
                    # Third level of nesting, and a zero-duration span.
                    spans.append(
                        SpanIn(
                            span_id=hashlib.sha256(f"span:cache:{n}".encode()).hexdigest()[:16],
                            parent_span_id=kb_id,
                            name="kb.cache_check",
                            kind="internal",
                            started_at=start + timedelta(milliseconds=30),
                            ended_at=start + timedelta(milliseconds=30),
                            status="ok",
                        )
                    )
                spans.extend(
                    [
                        SpanIn(
                            span_id=kb_id,
                            parent_span_id=root_id,
                            name="kb.search",
                            kind="retrieval",
                            started_at=start + timedelta(milliseconds=30),
                            ended_at=start + timedelta(milliseconds=180),
                            status="ok",
                        ),
                        SpanIn(
                            span_id=hashlib.sha256(f"span:reply:{n}".encode()).hexdigest()[:16],
                            parent_span_id=root_id,
                            name="reply.generate",
                            kind="llm",
                            started_at=start + timedelta(milliseconds=80),
                            ended_at=start + timedelta(milliseconds=reply_end),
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
    if args.demo:
        from decimal import Decimal

        from tracepilot_api.models import AlertRule, Incident

        _seed_demo_experiment(demo_id, factory)

        now = datetime.now(UTC)
        with factory.begin() as db:
            rule = db.scalar(
                select(AlertRule).where(
                    AlertRule.project_id == demo_id,
                    AlertRule.name == "Synthetic resolved latency alert",
                )
            )
            if rule is None:
                rule = AlertRule(
                    project_id=demo_id,
                    name="Synthetic resolved latency alert",
                    metric="latency_p95",
                    comparator="gt",
                    threshold=Decimal("750"),
                    min_samples=1,
                    created_at=now - timedelta(days=1),
                )
                db.add(rule)
                db.flush()
            if not db.scalar(
                select(Incident.id).where(
                    Incident.project_id == demo_id,
                    Incident.rule_id == rule.id,
                    Incident.status == "resolved",
                )
            ):
                db.add(
                    Incident(
                        project_id=demo_id,
                        rule_id=rule.id,
                        status="resolved",
                        opened_at=now - timedelta(hours=3),
                        resolved_at=now - timedelta(hours=2, minutes=30),
                        resolved_reason="recovered",
                        last_value=Decimal("810"),
                        peak_value=Decimal("920"),
                        breach_count=2,
                    )
                )
    output: list[dict[str, str]] = []
    with factory.begin() as db:
        output = []
        if args.dev_keys_file:
            for name, project in projects.items():
                project = db.get(Project, project_ids[name])
                if project is None:
                    raise RuntimeError(f"Synthetic project not found: {name}")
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
