import hashlib
import json
from pathlib import Path

from tracepilot_eval.cases import import_jsonl
from tracepilot_eval.synthetic import generate_datasets


def test_generator_reproducibility_counts_and_manifest():
    root = Path(__file__).parent / ".generated-check"
    first, second = root / "a", root / "b"
    try:
        manifest = generate_datasets(first)
        second_manifest = generate_datasets(second)
        assert manifest == second_manifest
        files = sorted(path.name for path in first.iterdir())
        assert files == sorted(path.name for path in second.iterdir())
        for filename in files:
            a, b = (first / filename).read_bytes(), (second / filename).read_bytes()
            assert a == b
            if filename != "MANIFEST.json":
                assert hashlib.sha256(a).hexdigest() == manifest["sha256"][filename]
        assert manifest["task_counts"] == {
            "customer_support": 210,
            "document_retrieval": 160,
            "invoice_extraction": 160,
        }
        assert manifest["label_counts"]["pass"] > 0 and manifest["label_counts"]["fail"] > 0
        for filename, minimum in (
            ("support-v1.jsonl", 200),
            ("retrieval-v1.jsonl", 150),
            ("invoice-v1.jsonl", 150),
        ):
            cases, errors = import_jsonl((first / filename).read_bytes())
            assert len(cases) >= minimum and not errors
        smoke, errors = import_jsonl((first / "support-smoke-v1.jsonl").read_bytes())
        assert 20 <= len(smoke) <= 30 and not errors
        assert all("smoke" in case.tags for case in smoke)
        assert len((first / "knowledge-base.jsonl").read_text().splitlines()) == 60
        assert json.loads((first / "MANIFEST.json").read_text())["seed"] == 20261222
    finally:
        import shutil

        shutil.rmtree(root, ignore_errors=True)
