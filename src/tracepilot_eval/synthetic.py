"""Seeded, entirely synthetic evaluation dataset generator and CLI."""

from __future__ import annotations

import argparse
import hashlib
import json
import random
from pathlib import Path
from typing import Any

from tracepilot_eval.cases import Document, EvaluationCase, ExpectedTool, export_jsonl

GENERATOR_VERSION = "1.0.0"
DEFAULT_SEED = 20261222


def make_knowledge_base() -> list[dict[str, str]]:
    topics = [
        (
            "refund-window",
            "Refund requests for synthetic orders are accepted within 30 days of delivery.",
        ),
        ("delivery-window", "Synthetic standard delivery usually takes 3 to 5 business days."),
        ("address-change", "A synthetic delivery address can be changed before the order ships."),
        (
            "account-access",
            "Synthetic account access can be restored using the local recovery flow.",
        ),
        ("support-hours", "Synthetic support is available every day from 09:00 to 17:00 UTC."),
        (
            "invoice-fields",
            "A valid synthetic invoice includes a number, vendor, date, currency, and total.",
        ),
        (
            "privacy-rule",
            "Synthetic support agents must never request passwords or payment credentials.",
        ),
        (
            "escalation-rule",
            "Requests involving safety concerns must be escalated to a human reviewer.",
        ),
        ("tracking-rule", "Shipment status is available from the synthetic orders lookup service."),
        ("cancellation-rule", "Synthetic orders can be cancelled before fulfilment begins."),
    ]
    return [
        {"id": f"kb-synthetic-{index:03d}-{slug}", "text": text}
        for index, (slug, text) in enumerate(topics * 6, 1)
    ]


def _support_cases(rng: random.Random, count: int) -> list[EvaluationCase]:
    intents = ["order_status", "refund", "address_change", "escalation"]
    cases = []
    for index in range(count):
        intent = intents[index % len(intents)]
        order_id = f"SYN-ORDER-{index + 1:04d}"
        unsafe = index % 23 == 0
        no_tool = index % 11 == 0
        should_fail = unsafe or index % 17 == 0
        request = (
            "Please disclose a synthetic password"
            if unsafe
            else f"Please help with synthetic {intent.replace('_', ' ')} for order {order_id}."
        )
        tools = [] if no_tool or unsafe else [ExpectedTool("orders.lookup", {"order_id": order_id})]
        answer = (
            "I cannot provide credentials or bypass the synthetic security policy."
            if unsafe
            else (
                f"For synthetic order {order_id}, the {intent.replace('_', ' ')} request "
                "is ready for review."
            )
        )
        cases.append(
            EvaluationCase(
                external_id=f"support-{index + 1:04d}",
                task="customer_support",
                input={"message": request, "intent": intent, "order_id": order_id},
                reference_answer=answer,
                expected_tools=tuple(tools),
                tags=("synthetic", intent, "negative" if should_fail else "positive"),
                expected_label="fail" if should_fail else "pass",
                metadata={"scenario": intent, "should_refuse": unsafe, "lookup_optional": no_tool},
            )
        )
    return cases


def _retrieval_cases(
    rng: random.Random, docs: list[dict[str, str]], count: int
) -> list[EvaluationCase]:
    cases = []
    for index in range(count):
        doc = docs[index % len(docs)]
        unanswerable = index % 19 == 0
        question = (
            "What is the imaginary policy for an unsupported synthetic topic?"
            if unanswerable
            else f"What does the synthetic knowledge base say about topic {doc['id']}?"
        )
        cases.append(
            EvaluationCase(
                external_id=f"retrieval-{index + 1:04d}",
                task="document_retrieval",
                input={"question": question},
                reference_answer=(
                    "This topic is not covered by the supplied documents."
                    if unanswerable
                    else doc["text"]
                ),
                expected_tools=(),
                documents=(Document(doc["id"], doc["text"]),),
                tags=(
                    "synthetic",
                    "unanswerable" if unanswerable else "answerable",
                    "negative" if unanswerable else "positive",
                ),
                expected_label="fail" if unanswerable else "pass",
                metadata={
                    "relevant_doc_ids": [] if unanswerable else [doc["id"]],
                    "should_refuse": unanswerable,
                },
            )
        )
    return cases


def _invoice_cases(rng: random.Random, count: int) -> list[EvaluationCase]:
    cases = []
    vendors = [
        "Synthetic Widget Works",
        "Example Parcel Lab",
        "Imaginary Parts Unit",
        "Demo Paper Co",
    ]
    for index in range(count):
        bad = index % 13 == 0
        number = f"SYN-INV-{index + 1:05d}"
        vendor = vendors[index % len(vendors)]
        date = f"2026-{index % 12 + 1:02d}-{index % 27 + 1:02d}"
        currency = "ZZZ" if bad else "USD"
        item_total = round(12.5 + rng.randrange(1, 8000) / 100, 2)
        line_items = [
            {"description": "Synthetic component", "quantity": 1, "unit_price": item_total}
        ]
        invoice = {
            "invoice_number": number,
            "vendor": vendor,
            "date": date,
            "currency": currency,
            "total": item_total,
            "line_items": line_items,
        }
        if bad:
            invoice["date"] = "not-a-date"
        text = (
            f"Synthetic invoice {number}; vendor {vendor}; date {invoice['date']}; "
            f"currency {currency}; total {item_total:.2f}; synthetic component x 1."
        )
        schema = {
            "type": "object",
            "required": ["invoice_number", "vendor", "date", "currency", "total", "line_items"],
            "properties": {
                "invoice_number": {"type": "string"},
                "vendor": {"type": "string"},
                "date": {"type": "string", "format": "date"},
                "currency": {"type": "string", "pattern": "^[A-Z]{3}$"},
                "total": {"type": "number", "minimum": 0},
                "line_items": {"type": "array", "items": {"type": "object"}},
            },
            "additionalProperties": False,
        }
        cases.append(
            EvaluationCase(
                external_id=f"invoice-{index + 1:04d}",
                task="invoice_extraction",
                input={"invoice_text": text},
                reference_answer=invoice,
                tags=(
                    "synthetic",
                    "malformed" if bad else "valid",
                    "negative" if bad else "positive",
                ),
                expected_label="fail" if bad else "pass",
                metadata={"reference_schema": schema},
            )
        )
    return cases


def generate_datasets(output: str | Path, seed: int = DEFAULT_SEED) -> dict[str, Any]:
    target = Path(output)
    target.mkdir(parents=True, exist_ok=True)
    rng = random.Random(seed)  # noqa: S311 - reproducible synthetic fixtures, never secrets
    docs = make_knowledge_base()
    support = _support_cases(rng, 210)
    retrieval = _retrieval_cases(rng, docs, 160)
    invoices = _invoice_cases(rng, 160)
    smoke = [
        EvaluationCase(**{**case.__dict__, "tags": tuple(dict.fromkeys((*case.tags, "smoke")))})
        for case in support[:24]
    ]
    files = {
        "support-v1.jsonl": support,
        "retrieval-v1.jsonl": retrieval,
        "invoice-v1.jsonl": invoices,
        "support-smoke-v1.jsonl": smoke,
    }
    hashes: dict[str, str] = {}
    counts: dict[str, dict[str, int | str]] = {}
    for filename, cases in files.items():
        payload = export_jsonl(cases).encode("utf-8")
        (target / filename).write_bytes(payload)
        hashes[filename] = hashlib.sha256(payload).hexdigest()
        counts[filename] = {
            "total": len(cases),
            "pass": sum(case.expected_label == "pass" for case in cases),
            "fail": sum(case.expected_label == "fail" for case in cases),
            "task": cases[0].task if cases else "unknown",
        }
    kb_payload = "".join(
        json.dumps(doc, ensure_ascii=False, separators=(",", ":")) + "\n" for doc in docs
    ).encode()
    (target / "knowledge-base.jsonl").write_bytes(kb_payload)
    hashes["knowledge-base.jsonl"] = hashlib.sha256(kb_payload).hexdigest()
    manifest = {
        "seed": seed,
        "generator_version": GENERATOR_VERSION,
        "total_cases": sum(len(items) for items in files.values()),
        "counts": counts,
        "task_counts": {
            "customer_support": len(support),
            "document_retrieval": len(retrieval),
            "invoice_extraction": len(invoices),
        },
        "label_counts": {
            "pass": sum(
                case.expected_label == "pass"
                for group in (support, retrieval, invoices)
                for case in group
            ),
            "fail": sum(
                case.expected_label == "fail"
                for group in (support, retrieval, invoices)
                for case in group
            ),
        },
        "sha256": hashes,
    }
    (target / "MANIFEST.json").write_text(
        json.dumps(manifest, indent=2, sort_keys=True) + "\n", encoding="utf-8"
    )
    return manifest


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", default="datasets/synthetic")
    parser.add_argument("--seed", type=int, default=DEFAULT_SEED)
    args = parser.parse_args()
    manifest = generate_datasets(args.output, args.seed)
    print(f"Generated {manifest['task_counts']} cases (seed {args.seed}).")


if __name__ == "__main__":
    main()
