"""Durable evaluation item execution, recovery, provider limits and operator CLI."""

import argparse
import hashlib
import json
import os
import secrets
import socket
import time
import uuid
from contextlib import contextmanager
from datetime import UTC, datetime, timedelta
from decimal import Decimal

import redis
from sqlalchemy import func, select, text, update

from tracepilot_api.config import get_settings
from tracepilot_api.db import make_session_factory
from tracepilot_api.models import (
    EvaluationRun,
    Experiment,
    ExperimentBudgetReservation,
    RunItem,
    RunResult,
    SnapshotCase,
)
from tracepilot_eval.cases import validate_case
from tracepilot_eval.evaluators import get as get_evaluator
from tracepilot_eval.judge import SimulatedJudge, get_rubric
from tracepilot_eval.providers.errors import ProviderDisabled, ProviderError
from tracepilot_eval.providers.mock import generate
from tracepilot_eval.providers.registry import get_provider

_factory = None
PROVIDER_GENERATOR = generate
_testpaid_attempts: dict[str, int] = {}


def _sessions():
    global _factory
    if _factory is None:
        _factory = make_session_factory()
    return _factory


def dispatch_item(item_id: uuid.UUID | str) -> None:
    from tracepilot_api.worker import execute_item as task

    task.delay(str(item_id))
    with _sessions().begin() as db:
        db.execute(
            update(RunItem)
            .where(RunItem.id == uuid.UUID(str(item_id)), RunItem.status == "queued")
            .values(dispatched_at=datetime.now(UTC))
        )


def recover_stalled() -> int:
    now = datetime.now(UTC)
    cutoff = now - timedelta(seconds=60)
    with _sessions().begin() as db:
        stale = db.scalars(
            select(ExperimentBudgetReservation)
            .join(RunItem, RunItem.id == ExperimentBudgetReservation.run_item_id)
            .where(
                ExperimentBudgetReservation.state == "reserved",
                ExperimentBudgetReservation.created_at < now - timedelta(minutes=5),
                (RunItem.lease_expires_at.is_(None)) | (RunItem.lease_expires_at < now),
            )
            .with_for_update()
        ).all()
        for reservation in stale:
            exp = db.scalar(
                select(Experiment)
                .where(Experiment.id == reservation.experiment_id)
                .with_for_update()
            )
            if exp:
                exp.budget_reserved -= reservation.amount
            reservation.state = "released"
        ids = list(
            db.scalars(
                select(RunItem.id)
                .where(
                    RunItem.status == "queued",
                    (RunItem.dispatched_at.is_(None)) | (RunItem.dispatched_at < cutoff),
                )
                .order_by(RunItem.position)
                .limit(500)
            )
        )
        ids += list(
            db.scalars(
                select(RunItem.id)
                .where(
                    RunItem.status == "running",
                    RunItem.lease_expires_at < now,
                )
                .order_by(RunItem.position)
                .limit(max(0, 500 - len(ids)))
            )
        )
    for item_id in ids:
        dispatch_item(item_id)
    return len(ids)


def _call_cost(snapshot, provider, model, input_tokens, output_tokens):
    row = next(
        (p for p in snapshot or [] if p["provider"] == provider and p["model"] == model), None
    )
    if row is None:
        return None
    return (
        Decimal(input_tokens) * Decimal(row["input_per_million"])
        + Decimal(output_tokens) * Decimal(row["output_per_million"])
    ) / Decimal(1_000_000)


def _worst_case(snapshot, provider, model, prompt_text, params):
    # Conservative heuristic: charge one input token per Unicode code point. This intentionally
    # overestimates ordinary prose; output uses max_tokens or the documented 1024 token cap.
    input_tokens = len(prompt_text)
    output_tokens = int(params.get("max_tokens", 1024))
    return _call_cost(snapshot, provider, model, input_tokens, output_tokens)


def reserve_experiment_call(experiment_id, item_id, attempt, kind, amount):
    """Reserve under an experiment row lock so concurrent workers cannot overspend."""
    if amount is None:
        return True
    amount = Decimal(amount).quantize(Decimal("0.000001"))
    with _sessions().begin() as db:
        exp = db.scalar(select(Experiment).where(Experiment.id == experiment_id).with_for_update())
        if exp is None or exp.budget_limit is None:
            return True
        if exp.budget_spent + exp.budget_reserved + amount > exp.budget_limit:
            return False
        existing = db.scalar(
            select(ExperimentBudgetReservation).where(
                ExperimentBudgetReservation.run_item_id == item_id,
                ExperimentBudgetReservation.attempt == attempt,
                ExperimentBudgetReservation.kind == kind,
            )
        )
        if existing and existing.state == "reserved":
            return True
        db.add(
            ExperimentBudgetReservation(
                experiment_id=experiment_id,
                run_item_id=item_id,
                attempt=attempt,
                kind=kind,
                amount=amount,
                state="reserved",
            )
        )
        exp.budget_reserved += amount
    return True


def settle_experiment_call(item_id, attempt, kind, actual_cost=None, billed=False):
    with _sessions().begin() as db:
        reservation = db.scalar(
            select(ExperimentBudgetReservation)
            .where(
                ExperimentBudgetReservation.run_item_id == item_id,
                ExperimentBudgetReservation.attempt == attempt,
                ExperimentBudgetReservation.kind == kind,
                ExperimentBudgetReservation.state == "reserved",
            )
            .with_for_update()
        )
        if reservation is None:
            return
        exp = db.scalar(
            select(Experiment).where(Experiment.id == reservation.experiment_id).with_for_update()
        )
        exp.budget_reserved -= reservation.amount
        if billed and actual_cost is not None:
            exp.budget_spent += Decimal(actual_cost)
            reservation.state = "settled"
        else:
            reservation.state = "released"


@contextmanager
def provider_slot(provider: str):
    """Redis lease semaphore: crashed holders expire and cannot strand capacity."""
    cfg = get_settings()
    limits = {
        k.strip(): int(v)
        for k, v in (
            part.split("=", 1) for part in cfg.provider_concurrency.split(",") if "=" in part
        )
    }
    limit = max(1, limits.get(provider, 1))
    expiry = 90 if provider == "ollama" else 30
    client = redis.Redis.from_url(cfg.redis_url)
    key = f"tracepilot:provider:{provider}:slots"
    token = f"{socket.gethostname()}:{uuid.uuid4()}"
    acquire = client.register_script("""
local members = redis.call('ZRANGEBYSCORE', KEYS[1], '-inf', ARGV[1])
if #members > 0 then redis.call('ZREM', KEYS[1], unpack(members)) end
if redis.call('ZCARD', KEYS[1]) < tonumber(ARGV[2]) then
 redis.call('ZADD', KEYS[1], ARGV[3], ARGV[4]); redis.call('EXPIRE', KEYS[1], ARGV[5]); return 1
end
return 0
""")
    deadline = time.monotonic() + 30
    while not acquire(keys=[key], args=[time.time(), limit, time.time() + expiry, token, expiry]):
        if time.monotonic() >= deadline:
            raise TimeoutError("provider concurrency slot unavailable")
        time.sleep(0.025)
    try:
        yield
    finally:
        client.zrem(key, token)
        client.close()


def _result_key(run: EvaluationRun, external_id: str, kind: str, name: str, version: str) -> str:
    material = [str(run.id), external_id, run.config_digest, kind, name, version]
    return hashlib.sha256(json.dumps(material, separators=(",", ":")).encode()).hexdigest()


def _finish(db, run: EvaluationRun) -> None:
    # Lock the run: two workers ending the last two items would otherwise each count the other's
    # item as still running, and nothing would ever close the run.
    db.flush()
    db.refresh(run, with_for_update=True)
    counts: dict[str, int] = {
        status: count
        for status, count in db.execute(
            select(RunItem.status, func.count())
            .where(RunItem.run_id == run.id)
            .group_by(RunItem.status)
        )
    }
    run.total_cases = sum(counts.values())
    run.succeeded = counts.get("succeeded", 0)
    run.failed = counts.get("failed", 0)
    run.cancelled = counts.get("cancelled", 0)
    run.skipped = counts.get("skipped", 0) + (
        db.scalar(
            select(func.count())
            .select_from(RunResult)
            .join(RunItem)
            .where(RunItem.run_id == run.id, RunResult.skipped.is_(True))
        )
        or 0
    )
    if counts.keys() <= {"succeeded", "failed", "cancelled", "skipped"}:
        if run.cancel_requested_at:
            run.status = "cancelled"
        else:
            run.status = "failed" if counts and run.failed == run.total_cases else "succeeded"
        run.finished_at = datetime.now(UTC)
    else:
        run.status = "running"
        run.started_at = run.started_at or datetime.now(UTC)


def execute_item(item_id: str) -> dict:
    now = datetime.now(UTC)
    lease = now + timedelta(minutes=5)
    owner = f"{socket.gethostname()}:{uuid.uuid4()}"
    with _sessions().begin() as db:
        claimed = db.execute(
            text("""
UPDATE run_items SET status='running', lease_owner=:owner, lease_expires_at=:lease,
 attempts=attempts+1, started_at=COALESCE(started_at, :now)
WHERE id=:id AND (status='queued' OR (status='running' AND lease_expires_at < :now)) RETURNING id
"""),
            {"id": uuid.UUID(item_id), "owner": owner, "lease": lease, "now": now},
        ).scalar()
        if not claimed:
            return {"claimed": False}
        item = db.get(RunItem, uuid.UUID(item_id))
        run = db.get(EvaluationRun, item.run_id)
        item_data = dict(item.content)
        config = dict(run.config)
        attempt = item.attempts
        project_id, run_id = item.project_id, run.id
        if run.cancel_requested_at:
            item.status, item.finished_at = "cancelled", now
            _finish(db, run)
            return {"cancelled": True}
    case, errors = validate_case(item_data)
    if errors or case is None:
        _fail_item(uuid.UUID(item_id), "invalid_case", False)
        return {"failed": True}
    try:
        provider = config.get("provider", "mock")
        testpaid_enabled = os.environ.get("TRACEPILOT_TEST_PAID_PROVIDER") == "1"
        cfg = get_settings()
        generator = PROVIDER_GENERATOR
        if provider == "ollama":
            try:
                generator = get_provider(
                    "ollama",
                    {"base_url": cfg.ollama_url},
                    {"TRACEPILOT_ENABLE_LIVE_PROVIDERS": str(cfg.enable_live_providers)},
                ).generate
            except ProviderDisabled:
                raise ValueError("provider_not_configured") from None
        elif provider != "mock" and not (provider == "testpaid" and testpaid_enabled):
            raise ValueError("provider_not_configured")
        experiment_id = config.get("experiment_id")
        snapshot = []
        if experiment_id:
            with _sessions()() as db:
                experiment = db.get(Experiment, uuid.UUID(experiment_id))
                snapshot = (experiment.manifest or {}).get("pricing_snapshot", [])
            ceiling = _worst_case(
                snapshot, provider, config["model"], config["prompt_text"], config.get("params", {})
            )
            if not reserve_experiment_call(experiment_id, item_id, attempt, "primary", ceiling):
                _skip_budget_item(uuid.UUID(item_id), run_id, owner)
                return {"skipped": True, "skip_reason": "budget_exhausted"}
        with provider_slot(provider):
            if (
                testpaid_enabled
                and provider == "testpaid"
                and config["model"]
                in {
                    "testpaid-flaky-usage",
                    "testpaid-flaky-no-usage",
                }
            ):
                calls = _testpaid_attempts.get(item_id, 0)
                _testpaid_attempts[item_id] = calls + 1
                if calls == 0:
                    error = ConnectionError("synthetic transient provider failure")
                    if config["model"] == "testpaid-flaky-usage":
                        error.__dict__["usage"] = (100, 20)
                    raise error
            output = generator(
                case,
                config["prompt_text"],
                config["model"],
                config.get("params", {}),
                config.get("seed", 20261222),
            )
        if testpaid_enabled and provider == "testpaid":
            output = output.__class__(
                **{
                    **output.__dict__,
                    "input_tokens": 100,
                    "output_tokens": 20,
                    "provider": "testpaid",
                    "model": config["model"],
                }
            )
        if experiment_id:
            actual = _call_cost(
                snapshot, provider, config["model"], output.input_tokens, output.output_tokens
            )
            settle_experiment_call(item_id, attempt, "primary", actual, billed=True)
        evaluator_specs = config.get("evaluators", [])
        judge_specs = config.get("judge_rubrics", [])
    except (
        TimeoutError,
        ConnectionError,
        ProviderError,
        # Redis has its own classes; a dropped connection must not fail the item for good.
        redis.ConnectionError,
        redis.TimeoutError,
    ) as exc:
        if config.get("experiment_id"):
            usage = getattr(exc, "usage", None)
            actual = (
                _call_cost(snapshot, provider, config["model"], usage[0], usage[1])
                if usage
                else None
            )
            settle_experiment_call(item_id, attempt, "primary", actual, billed=bool(usage))
        transient = not isinstance(exc, ProviderError) or exc.transient
        _fail_item(uuid.UUID(item_id), type(exc).__name__, transient)
        return {"retry": True} if transient else {"failed": True}
    except Exception as exc:
        if config.get("experiment_id"):
            usage = getattr(exc, "usage", None)
            actual = (
                _call_cost(snapshot, provider, config["model"], usage[0], usage[1])
                if usage
                else None
            )
            settle_experiment_call(item_id, attempt, "primary", actual, billed=bool(usage))
        _fail_item(
            uuid.UUID(item_id),
            "provider_not_configured"
            if str(exc) == "provider_not_configured"
            else "provider_error",
            False,
        )
        return {"failed": True}
    results: list[
        tuple[
            str,
            str,
            str,
            float | None,
            bool | None,
            bool,
            str | None,
            str | None,
            bool,
            str | None,
        ]
    ] = []
    for spec in evaluator_specs:
        if _cancelled(run_id):
            _cancel_item(uuid.UUID(item_id))
            return {"cancelled": True}
        ev = get_evaluator(spec["name"], spec.get("version", "1"))
        eval_config = dict(spec.get("config", {}))
        if spec.get("threshold") is not None:
            eval_config["threshold"] = spec["threshold"]
        result = ev.evaluate(case, output, eval_config)
        results.append(
            (
                "evaluator",
                ev.name,
                ev.version,
                result.score,
                result.passed,
                result.skipped,
                result.skip_reason,
                result.explanation,
                False,
                None,
            )
        )
    for spec in judge_specs:
        if _cancelled(run_id):
            _cancel_item(uuid.UUID(item_id))
            return {"cancelled": True}
        try:
            rubric = get_rubric(spec["name"], spec.get("version", "1"))
            # This in-process deterministic judge has no provider billing or token usage.
            scored = SimulatedJudge().score(rubric, case, output)
            results.append(
                (
                    "judge",
                    rubric.name,
                    rubric.version,
                    scored.normalized_score,
                    None,
                    False,
                    None,
                    scored.explanation,
                    True,
                    None,
                )
            )
        except Exception:
            results.append(
                (
                    "judge",
                    spec.get("name", "unknown"),
                    spec.get("version", "1"),
                    None,
                    None,
                    True,
                    "judge_error",
                    None,
                    True,
                    "judge_failed",
                )
            )
    with _sessions().begin() as db:
        item = db.get(RunItem, uuid.UUID(item_id))
        run = db.get(EvaluationRun, run_id)
        if item is None or run is None or item.status != "running" or item.lease_owner != owner:
            return {"claimed": True, "lease_lost": True}
        for (
            kind,
            name,
            version,
            score,
            passed,
            skipped,
            reason,
            explanation,
            simulated,
            judge_error,
        ) in results:
            db.execute(
                text("""
INSERT INTO run_results (
 id, project_id, run_item_id, kind, name, version, result_key, score, passed, skipped,
 skip_reason, explanation, simulated, judge_error)
VALUES (:id,:project,:item,:kind,:name,:version,:key,:score,:passed,:skipped,:reason,:explanation,
        :simulated,:judge_error)
ON CONFLICT (result_key) DO NOTHING
"""),
                {
                    "id": uuid.uuid4(),
                    "project": project_id,
                    "item": item.id,
                    "kind": kind,
                    "name": name,
                    "version": version,
                    "key": _result_key(run, item.external_id, kind, name, version),
                    "score": score,
                    "passed": passed,
                    "skipped": skipped,
                    "reason": reason,
                    "explanation": explanation,
                    "simulated": simulated,
                    "judge_error": judge_error,
                },
            )
        item.output = {
            "text": output.text,
            "tool_calls": [{"name": x.name, "arguments": x.arguments} for x in output.tool_calls],
            "cited_doc_ids": output.cited_doc_ids,
            "structured": output.structured,
        }
        item.latency_ms, item.input_tokens, item.output_tokens = (
            output.latency_ms,
            output.input_tokens,
            output.output_tokens,
        )
        item.status, item.finished_at, item.lease_owner, item.lease_expires_at = (
            "succeeded",
            datetime.now(UTC),
            None,
            None,
        )
        _finish(db, run)
    return {"succeeded": True}


def _skip_budget_item(item_id, run_id, owner):
    with _sessions().begin() as db:
        item, run = db.get(RunItem, item_id), db.get(EvaluationRun, run_id)
        if item is None or item.lease_owner != owner:
            return
        item.status, item.error_type, item.error_category = "skipped", "budget_exhausted", None
        item.skip_reason = "budget_exhausted"
        item.finished_at, item.lease_owner, item.lease_expires_at = datetime.now(UTC), None, None
        _finish(db, run)


def _cancelled(run_id):
    with _sessions()() as db:
        return (
            db.scalar(select(EvaluationRun.cancel_requested_at).where(EvaluationRun.id == run_id))
            is not None
        )


def _cancel_item(item_id):
    with _sessions().begin() as db:
        item = db.get(RunItem, item_id)
        run = db.get(EvaluationRun, item.run_id)
        item.status, item.finished_at = "cancelled", datetime.now(UTC)
        _finish(db, run)


def _fail_item(item_id, error_type, transient):
    retry = False
    with _sessions().begin() as db:
        item = db.get(RunItem, item_id)
        run = db.get(EvaluationRun, item.run_id)
        retry = transient and item.attempts < item.max_attempts and not run.cancel_requested_at
        if retry:
            delay = min(30, 2 ** max(0, item.attempts - 1)) + secrets.randbelow(1000) / 1000
            item.status, item.dispatched_at, item.lease_owner, item.lease_expires_at = (
                "queued",
                datetime.now(UTC) + timedelta(seconds=delay),
                None,
                None,
            )
        else:
            item.status, item.finished_at = "failed", datetime.now(UTC)
            item.error_type, item.error_category = (
                error_type[:64],
                "transient" if transient else "permanent",
            )
        _finish(db, run)
    if retry:
        time.sleep(min(2, delay))
        dispatch_item(item_id)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("recover")
    full = sub.add_parser("full-suite")
    full.add_argument("--project-id", type=uuid.UUID, required=True)
    args = parser.parse_args(argv)
    if args.command == "recover":
        print(f"Re-enqueued {recover_stalled()} stalled run items.")
        return 0
    from tracepilot_api.datasets import FILES, load_synthetic
    from tracepilot_api.models import Dataset, DatasetSnapshot

    load_synthetic(args.project_id)
    started = time.monotonic()
    with _sessions()() as db:
        snapshots = db.execute(
            select(Dataset.name, DatasetSnapshot)
            .join(Dataset, Dataset.id == DatasetSnapshot.dataset_id)
            .where(DatasetSnapshot.project_id == args.project_id)
            .order_by(DatasetSnapshot.created_at.desc())
        ).all()
        selected: dict[str, DatasetSnapshot] = {}
        for dataset_name, snapshot in snapshots:
            selected.setdefault(dataset_name, snapshot)
    failures = 0
    skipped = 0
    total = 0
    for name in FILES:
        snapshot = selected.get(name)
        if snapshot is None:
            continue
        cases = []
        with _sessions()() as db:
            cases = list(
                db.scalars(
                    select(SnapshotCase)
                    .where(SnapshotCase.snapshot_id == snapshot.id)
                    .order_by(SnapshotCase.position)
                )
            )
        if not cases:
            continue
        config = {
            "provider": "mock",
            "model": "mock-medium",
            "params": {},
            "prompt_text": "Use tools, cite sources and return structured JSON when appropriate.",
            "evaluators": [{"name": "task_completion", "version": "1", "config": {}}],
            "judge_rubrics": [],
            "seed": 20261222,
        }
        digest = hashlib.sha256(
            json.dumps(config, sort_keys=True, separators=(",", ":")).encode()
        ).hexdigest()
        run = EvaluationRun(
            project_id=args.project_id,
            snapshot_id=snapshot.id,
            name=f"full-suite {name}",
            config=config,
            config_digest=digest,
            status="queued",
            total_cases=len(cases),
        )
        with _sessions().begin() as db:
            db.add(run)
            db.flush()
            run_id = run.id
            items = [
                RunItem(
                    project_id=args.project_id,
                    run_id=run.id,
                    position=row.position,
                    external_id=row.external_id,
                    content=row.content,
                )
                for row in cases
            ]
            db.add_all(items)
        for item in items:
            dispatch_item(item.id)
        total += len(items)
        while True:
            with _sessions()() as db:
                current = db.get(EvaluationRun, run_id)
                if current.status in {"succeeded", "failed", "cancelled"}:
                    failures += current.failed
                    skipped += current.skipped
                    break
            time.sleep(0.2)
    print(
        json.dumps(
            {
                "cases": total,
                "failed": failures,
                "skipped": skipped,
                "elapsed_seconds": round(time.monotonic() - started, 3),
            }
        )
    )
    return 1 if failures else 0


if __name__ == "__main__":
    raise SystemExit(main())
