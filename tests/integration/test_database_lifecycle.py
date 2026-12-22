from urllib.parse import urlsplit, urlunsplit

from alembic import command
from alembic.config import Config
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, inspect, text
from sqlalchemy.orm import sessionmaker

from tracepilot_api.db import get_db
from tracepilot_api.main import create_app


def test_empty_database_migration_and_readiness(database_url):
    parts = urlsplit(database_url)
    name = "tracepilot_ready_test"
    assert name.endswith("_test") and name != parts.path.lstrip("/")
    url = urlunsplit((parts.scheme, parts.netloc, "/" + name, parts.query, parts.fragment))
    maintenance = urlunsplit((parts.scheme, parts.netloc, "/postgres", parts.query, parts.fragment))
    with create_engine(maintenance, isolation_level="AUTOCOMMIT").connect() as conn:
        conn.execute(text(f'DROP DATABASE IF EXISTS "{name}" WITH (FORCE)'))
        conn.execute(text(f'CREATE DATABASE "{name}"'))
    engine = create_engine(url)
    factory = sessionmaker(engine, expire_on_commit=False)
    app = create_app()

    def override():
        with factory() as db:
            yield db

    app.dependency_overrides[get_db] = override
    cfg = Config("alembic.ini")
    cfg.set_main_option("sqlalchemy.url", url)
    try:
        with TestClient(app) as client:
            assert client.get("/health/ready").status_code == 503
            command.upgrade(cfg, "head")
            assert client.get("/health/ready").status_code == 200
        inspector = inspect(engine)
        assert {"projects", "api_keys", "traces", "spans", "alembic_version"} <= set(
            inspector.get_table_names()
        )
        assert "ix_traces_project_started_trace" in {
            i["name"] for i in inspector.get_indexes("traces")
        }
        command.downgrade(cfg, "base")
        assert (
            inspect(engine).get_table_names() == ["alembic_version"]
            or not inspect(engine).get_table_names()
        )
    finally:
        engine.dispose()
        with create_engine(maintenance, isolation_level="AUTOCOMMIT").connect() as conn:
            conn.execute(text(f'DROP DATABASE IF EXISTS "{name}" WITH (FORCE)'))
