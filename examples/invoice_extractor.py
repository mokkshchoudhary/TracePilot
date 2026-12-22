"""Extract a deterministic structured record from a synthetic invoice."""

from __future__ import annotations

import argparse
import json
import os
import re

from tracepilot import TracePilot
from tracepilot.integrations import instrument_model_call

INVOICE_TEXT = "Synthetic invoice INV-9001 from Example Parts dated 2026-01-03 total USD 42.50"
FIELDS = {"invoice_number", "vendor", "date", "currency", "total", "line_items"}


class ExtractionValidationError(ValueError):
    pass


def validate(value):
    if (
        set(value) != FIELDS
        or not isinstance(value["line_items"], list)
        or not isinstance(value["total"], (int, float))
    ):
        raise ExtractionValidationError("synthetic invoice validation failed")


def build_extractor(client: TracePilot, scenario: str):
    @instrument_model_call(client, "invoice.extract", provider="mock", model="mock-invoice-v1")
    def extract():
        text = "malformed synthetic invoice" if scenario == "failure" else INVOICE_TEXT
        match = re.search(
            r"(INV-\d+) from (.+?) dated (\d{4}-\d{2}-\d{2}) total (USD) ([\d.]+)", text
        )
        if not match:
            raise ExtractionValidationError("synthetic invoice text is malformed")
        invoice, vendor, date, currency, total = match.groups()
        result = {
            "invoice_number": invoice,
            "vendor": vendor,
            "date": date,
            "currency": currency,
            "total": float(total),
            "line_items": [
                {"description": "Synthetic parts", "quantity": 1, "total": float(total)}
            ],
            "usage": {"input_tokens": 19, "output_tokens": 14},
        }
        validate({key: value for key, value in result.items() if key != "usage"})
        return result

    @client.trace("invoice.request")
    def run():
        return extract()

    return run


def run(client: TracePilot, scenario: str):
    try:
        result = build_extractor(client, scenario)()
        return result, scenario == "normal"
    except ExtractionValidationError:
        return None, scenario == "failure"


def main(argv=None):
    parser = argparse.ArgumentParser()
    parser.add_argument("--scenario", choices=("normal", "failure"), default="normal")
    parser.add_argument("--session-id")
    parser.add_argument("--offline", action="store_true")
    args = parser.parse_args(argv)
    client = TracePilot(
        os.getenv("TRACEPILOT_API_URL", "http://127.0.0.1:8000"),
        os.getenv("TRACEPILOT_API_KEY", "offline"),
        enabled=not args.offline,
    )
    result, ok = run(client, args.scenario)
    flushed = client.flush(5)
    if result is not None:
        print(json.dumps(result, indent=2))
    print(f"invoice_extractor scenario={args.scenario} status={'expected' if ok else 'unexpected'}")
    client.shutdown()
    return 0 if ok and flushed else 1


if __name__ == "__main__":
    raise SystemExit(main())
