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
            start = anchor if n < 30 else anchor - timedelta(minutes=n * 3)
            session = f"synthetic-session-{n // 5:02d}" if n % 7 else None
            spans: list[SpanIn] = [
                SpanIn(
                    span_id=hashlib.sha256(f"span:root:{n}".encode()).hexdigest()[:16],
                    parent_span_id=None,
                    name="support.request",
                    kind="internal",
                    started_at=start,
                    ended_at=start + timedelta(milliseconds=450),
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
                    ended_at=start + timedelta(milliseconds=60),
                    status="error" if failed else "ok",
                    error_type="TimeoutError" if failed else None,
                )
            )
            if not failed:
                spans.extend(
                    [
                        SpanIn(
                            span_id=hashlib.sha256(f"span:kb:{n}".encode()).hexdigest()[:16],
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
    if args.demo:
        from decimal import Decimal

        from tracepilot_api.models import (
            AlertRule,
            Dataset,
            DatasetSnapshot,
            EvaluationRun,
            Experiment,
            Incident,
            RunItem,
            RunResult,
        )

        now = datetime.now(UTC)
        with factory.begin() as db:
            dataset = db.scalar(
                select(Dataset).where(
                    Dataset.project_id == demo_id, Dataset.name == "support-smoke-v1"
                )
            )
            if dataset is None:
                raise RuntimeError("Synthetic support smoke dataset was not created.")
            snapshot = db.scalar(
                select(DatasetSnapshot)
                .where(DatasetSnapshot.dataset_id == dataset.id)
                .order_by(DatasetSnapshot.version.desc())
            )
            if snapshot is None:
                raise RuntimeError("Synthetic support smoke snapshot was not created.")
            config_digest = hashlib.sha256(b"tracepilot-demo-evaluation-v1").hexdigest()
            run = db.scalar(
                select(EvaluationRun).where(
                    EvaluationRun.project_id == demo_id,
                    EvaluationRun.config_digest == config_digest,
                )
            )
            if run is None:
                run = EvaluationRun(
                    project_id=demo_id,
                    snapshot_id=snapshot.id,
                    name="Synthetic support smoke evaluation",
                    config={"evaluators": ["task_completion"], "synthetic": True},
                    config_digest=config_digest,
                    status="succeeded",
                    total_cases=1,
                    succeeded=1,
                    created_at=now - timedelta(hours=1),
                    started_at=now - timedelta(hours=1),
                    finished_at=now - timedelta(minutes=59),
                )
                db.add(run)
                db.flush()
                item = RunItem(
                    project_id=demo_id,
                    run_id=run.id,
                    position=0,
                    external_id="synthetic-support-001",
                    content={"task": "support", "input": "Synthetic order status request"},
                    status="succeeded",
                    attempts=1,
                    output={"answer": "Synthetic order status confirmed"},
                    latency_ms=451,
                    input_tokens=120,
                    output_tokens=28,
                    started_at=run.started_at,
                    finished_at=run.finished_at,
                )
                db.add(item)
                db.flush()
                db.add(
                    RunResult(
                        project_id=demo_id,
                        run_item_id=item.id,
                        kind="evaluator",
                        name="task_completion",
                        version="1",
                        result_key=hashlib.sha256(b"tracepilot-demo-result-v1").hexdigest(),
                        score=Decimal("1.000000"),
                        passed=True,
                        explanation="Synthetic fixture completed the expected task.",
                    )
                )
            if not db.scalar(
                select(Experiment.id).where(
                    Experiment.project_id == demo_id,
                    Experiment.name == "Synthetic prompt comparison",
                )
            ):
                db.add(
                    Experiment(
                        project_id=demo_id,
                        name="Synthetic prompt comparison",
                        status="succeeded",
                        manifest={
                            "synthetic": True,
                            "baseline": "support@1",
                            "candidate": "support@2",
                        },
                        request={"dataset": "support-smoke-v1", "models": ["mock-support-v1"]},
                        created_at=now - timedelta(hours=2),
                        finished_at=now - timedelta(hours=1, minutes=45),
                    )
                )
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
