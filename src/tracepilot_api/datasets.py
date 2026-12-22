"""Idempotent loader for the committed synthetic JSONL datasets."""

import argparse
import hashlib
import json
from pathlib import Path
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.orm import sessionmaker

from tracepilot_api.db import make_session_factory
from tracepilot_api.models import Dataset, DatasetCase, DatasetSnapshot, Project
from tracepilot_api.routes.datasets import _case_dict, _create_snapshot, _new_case
from tracepilot_api.security import Principal
from tracepilot_eval.cases import import_jsonl, validate_case

DATA_DIR = Path(__file__).resolve().parents[2] / "datasets" / "synthetic"
FILES = {
    "support-v1": "support-v1.jsonl",
    "retrieval-v1": "retrieval-v1.jsonl",
    "invoice-v1": "invoice-v1.jsonl",
    "support-smoke-v1": "support-smoke-v1.jsonl",
}
FILES["synthetic-500-v1"] = "synthetic-500-v1.jsonl"


def load_synthetic(
    project_id: UUID,
    directory: Path = DATA_DIR,
    factory: sessionmaker | None = None,
    manifest_data: dict | None = None,
    file_data: dict[str, bytes] | None = None,
) -> dict[str, int]:
    manifest = manifest_data or json.loads(
        (directory / "MANIFEST.json").read_text(encoding="utf-8")
    )
    parsed = {}
    for name, filename in FILES.items():
        if name == "synthetic-500-v1":
            continue
        raw = file_data[filename] if file_data is not None else (directory / filename).read_bytes()
        if hashlib.sha256(raw).hexdigest() != manifest.get("sha256", {}).get(filename):
            raise ValueError(f"Synthetic dataset manifest mismatch: {filename}")
        cases, errors = import_jsonl(raw)
        if errors:
            raise ValueError(f"Committed synthetic dataset is invalid: {filename}")
        parsed[name] = cases
    # Stable task-order concatenation, truncated to the requested 500 examples.
    parsed["synthetic-500-v1"] = (
        parsed["support-v1"] + parsed["retrieval-v1"] + parsed["invoice-v1"]
    )[:500]

    factory = factory or make_session_factory()
    output = {}
    with factory.begin() as db:
        project = db.get(Project, project_id)
        if project is None:
            raise ValueError("Project not found.")
        for name, cases in parsed.items():
            dataset = db.scalar(
                select(Dataset).where(Dataset.project_id == project_id, Dataset.name == name)
            )
            if dataset is None:
                dataset = Dataset(
                    project_id=project_id, name=name, description="Synthetic evaluation fixtures"
                )
                db.add(dataset)
                db.flush()
            existing = {
                row.external_id: row
                for row in db.scalars(
                    select(DatasetCase).where(DatasetCase.dataset_id == dataset.id)
                )
            }
            changed = set(existing) != {case.external_id for case in cases}
            for case in cases:
                old = existing.get(case.external_id)
                candidate = _new_case(db, project_id, dataset.id, case)
                if old is None:
                    db.add(candidate)
                    changed = True
                else:
                    validated, _ = validate_case(_case_dict(old))
                    normalized = validated.to_dict() if validated is not None else {}
                    if normalized != case.to_dict():
                        for field in (
                            "task",
                            "input",
                            "reference_answer",
                            "expected_tools",
                            "documents",
                            "tags",
                            "source_trace_id",
                            "expected_label",
                            "metadata_json",
                        ):
                            setattr(old, field, getattr(candidate, field))
                        changed = True
            output[name] = len(cases)
            has_snapshot = db.scalar(
                select(DatasetSnapshot.id).where(DatasetSnapshot.dataset_id == dataset.id).limit(1)
            )
            if changed or has_snapshot is None:
                _create_snapshot(db, dataset, Principal(kind="loader"))
    return output


def main(argv=None):
    parser = argparse.ArgumentParser()
    sub = parser.add_subparsers(dest="command", required=True)
    load = sub.add_parser("load-synthetic")
    load.add_argument("--project-id", type=UUID, required=True)
    load.add_argument("--snapshot", action="store_true", help="Force a new snapshot after loading.")
    args = parser.parse_args(argv)
    result = load_synthetic(args.project_id)
    if args.snapshot:
        factory = make_session_factory()
        with factory.begin() as db:
            for name in FILES:
                dataset = db.scalar(
                    select(Dataset).where(
                        Dataset.project_id == args.project_id, Dataset.name == name
                    )
                )
                if dataset is None:
                    raise ValueError(f"Synthetic dataset not found: {name}")
                _create_snapshot(db, dataset, Principal(kind="loader"))
    print(
        "Loaded synthetic datasets: " + ", ".join(f"{key}={count}" for key, count in result.items())
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
