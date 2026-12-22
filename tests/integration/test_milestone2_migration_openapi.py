import json
from datetime import UTC, datetime
from pathlib import Path
from urllib.parse import urlsplit, urlunsplit
from uuid import uuid4

from alembic import command
from alembic.config import Config
from sqlalchemy import create_engine, text


def test_migration_0002_round_trip_and_backfills_span_count(database_url):
    parts = urlsplit(database_url)
    name = "tracepilot_m2_lifecycle_test"
    assert name.endswith("_test") and name != parts.path.lstrip("/")
    url = urlunsplit((parts.scheme, parts.netloc, "/" + name, parts.query, parts.fragment))
    maintenance = urlunsplit((parts.scheme, parts.netloc, "/postgres", parts.query, parts.fragment))
    with create_engine(maintenance, isolation_level="AUTOCOMMIT").connect() as conn:
        conn.execute(text(f'DROP DATABASE IF EXISTS "{name}" WITH (FORCE)'))
        conn.execute(text(f'CREATE DATABASE "{name}"'))
    cfg = Config("alembic.ini")
    cfg.set_main_option("sqlalchemy.url", url)
    engine = create_engine(url)
    try:
        command.upgrade(cfg, "head")
        command.downgrade(cfg, "0001")
        project, trace = uuid4(), "1" * 32
        with engine.begin() as conn:
            conn.execute(
                text("INSERT INTO projects (id, name, created_at) VALUES (:id, 'm1', :now)"),
                {"id": project, "now": datetime.now(UTC)},
            )
            conn.execute(
                text(
                    "INSERT INTO traces (project_id, trace_id, environment, name, started_at, "
                    "ended_at, status, payload_digest) VALUES (:p, :t, 'development', 'root', "
                    ":now, :now, 'ok', :digest)"
                ),
                {"p": project, "t": trace, "now": datetime.now(UTC), "digest": "a" * 64},
            )
            conn.execute(
                text(
                    "INSERT INTO spans (project_id, trace_id, span_id, parent_span_id, name, kind, "
                    "started_at, ended_at, status) VALUES (:p, :t, :s, NULL, 'root', 'internal', "
                    ":now, :now, 'ok')"
                ),
                {"p": project, "t": trace, "s": "a" * 16, "now": datetime.now(UTC)},
            )
        command.upgrade(cfg, "head")
        with engine.connect() as conn:
            assert (
                conn.execute(
                    text("SELECT span_count FROM traces WHERE project_id=:p AND trace_id=:t"),
                    {"p": project, "t": trace},
                ).scalar_one()
                == 1
            )
        command.downgrade(cfg, "0001")
        command.upgrade(cfg, "head")
    finally:
        engine.dispose()
        with create_engine(maintenance, isolation_level="AUTOCOMMIT").connect() as conn:
            conn.execute(text(f'DROP DATABASE IF EXISTS "{name}" WITH (FORCE)'))


def test_openapi_export_has_milestone2_operations(monkeypatch):
    import tracepilot_api.openapi as exporter

    output = Path(".tmp") / "tracepilot-openapi-test.json"
    monkeypatch.setattr("sys.stdout", None)
    assert exporter.main(["--output", str(output)]) == 0
    document = json.loads(output.read_text(encoding="utf-8"))
    operation_ids = {
        operation.get("operationId")
        for path in document["paths"].values()
        for operation in path.values()
        if isinstance(operation, dict)
    }
    assert {
        "list_traces",
        "get_trace",
        "ingest_trace",
        "list_sessions",
        "get_session",
        "get_project",
    } <= operation_ids
