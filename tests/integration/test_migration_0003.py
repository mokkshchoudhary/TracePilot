import os
import uuid
from urllib.parse import urlsplit, urlunsplit

import pytest
from alembic import command
from alembic.config import Config
from alembic.script import ScriptDirectory
from sqlalchemy import create_engine, text

from tracepilot_api.config import get_settings
from tracepilot_api.security import digest


@pytest.fixture(scope="module")
def migration_database_url():
    source = os.environ.get("TEST_DATABASE_URL")
    if not source:
        # Same default as conftest: the dev server with the disposable tracepilot_test name.
        dev = urlsplit(get_settings().effective_database_url)
        source = urlunsplit((dev.scheme, dev.netloc, "/tracepilot_test", dev.query, dev.fragment))
    parts = urlsplit(source)
    base_name = parts.path.lstrip("/")
    name = base_name + "_migration_test"
    dev_name = os.environ.get("POSTGRES_DB", "")
    if (
        not name.endswith("_test")
        or name in {base_name, dev_name}
        or name in {"tracepilot", "tracepilot_test"}
    ):
        pytest.exit("Refusing migration tests: unexpected database name.", returncode=2)
    url = urlunsplit((parts.scheme, parts.netloc, "/" + name, parts.query, parts.fragment))
    maintenance = urlunsplit((parts.scheme, parts.netloc, "/postgres", parts.query, parts.fragment))
    with create_engine(maintenance, isolation_level="AUTOCOMMIT").connect() as connection:
        if not connection.execute(
            text("SELECT 1 FROM pg_database WHERE datname=:name"), {"name": name}
        ).scalar():
            connection.execute(text(f'CREATE DATABASE "{name}"'))
    return url


def _config(url):
    cfg = Config("alembic.ini")
    cfg.set_main_option("sqlalchemy.url", url)
    return cfg


def test_migration_0003_empty_database_upgrade_downgrade_upgrade(migration_database_url):
    cfg = _config(migration_database_url)
    command.downgrade(cfg, "base")
    command.upgrade(cfg, "head")
    command.downgrade(cfg, "base")
    command.upgrade(cfg, "head")
    with create_engine(migration_database_url).connect() as connection:
        assert (
            connection.execute(text("SELECT version_num FROM alembic_version")).scalar()
            == ScriptDirectory.from_config(cfg).get_current_head()
        )


def test_migration_0003_backfills_m2_project_and_key(migration_database_url):
    cfg = _config(migration_database_url)
    command.downgrade(cfg, "0001")
    engine = create_engine(migration_database_url)
    with engine.begin() as connection:
        connection.execute(text("DELETE FROM projects"))
        project_id = uuid.uuid4()
        connection.execute(
            text("INSERT INTO projects (id,name) VALUES (:id,'m2 project')"),
            {"id": project_id},
        )
        connection.execute(
            text("INSERT INTO api_keys (id,project_id,key_digest) VALUES (:id,:project,:digest)"),
            {
                "id": uuid.uuid4(),
                "project": project_id,
                "digest": digest("tp_migration-old-key"),
            },
        )
    command.upgrade(cfg, "head")
    with engine.connect() as connection:
        owner_org = connection.execute(
            text("SELECT organization_id FROM projects WHERE id=:id"), {"id": project_id}
        ).scalar_one()
        org_name = connection.execute(
            text("SELECT name FROM organizations WHERE id=:id"), {"id": owner_org}
        ).scalar_one()
        scopes = connection.execute(
            text("SELECT scopes FROM api_keys WHERE project_id=:id"), {"id": project_id}
        ).scalar_one()
        assert org_name == "Local organization"
        assert set(scopes) == {"traces:read", "traces:write"}
