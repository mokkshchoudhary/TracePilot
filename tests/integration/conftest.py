import os
import socket
import threading
import time
import uuid
from urllib.parse import urlsplit, urlunsplit

import pytest
import uvicorn
from alembic import command
from alembic.config import Config
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, text
from sqlalchemy.orm import sessionmaker

from tracepilot_api.config import get_settings
from tracepilot_api.db import get_db
from tracepilot_api.main import create_app
from tracepilot_api.models import ApiKey, Organization, Project
from tracepilot_api.security import issue_key


def pytest_configure(config):
    config.addinivalue_line("markers", "slow: bounded full-scale integration workload")


def _test_url():
    base = os.getenv("TEST_DATABASE_URL") or get_settings().effective_database_url
    parts = urlsplit(base)
    dev_name = urlsplit(get_settings().effective_database_url).path.lstrip("/")
    test_name = parts.path.lstrip("/") if os.getenv("TEST_DATABASE_URL") else "tracepilot_test"
    if not test_name.endswith("_test") or test_name == dev_name:
        pytest.exit(
            "Refusing integration tests: database name must end with _test and "
            "differ from development.",
            returncode=2,
        )
    return urlunsplit((parts.scheme, parts.netloc, "/" + test_name, parts.query, parts.fragment))


@pytest.fixture(scope="session")
def database_url():
    url = _test_url()
    parts = urlsplit(url)
    maintenance = urlunsplit((parts.scheme, parts.netloc, "/postgres", parts.query, parts.fragment))
    with create_engine(maintenance, isolation_level="AUTOCOMMIT").connect() as conn:
        exists = conn.execute(
            text("SELECT 1 FROM pg_database WHERE datname=:name"), {"name": parts.path.lstrip("/")}
        ).scalar()
        if not exists:
            conn.execute(text('CREATE DATABASE "' + parts.path.lstrip("/") + '"'))
    cfg = Config("alembic.ini")
    cfg.set_main_option("sqlalchemy.url", url)
    command.upgrade(cfg, "head")
    return url


@pytest.fixture
def client(database_url):
    factory = sessionmaker(create_engine(database_url), expire_on_commit=False)
    with factory.begin() as db:
        db.execute(
            text(
                "TRUNCATE spans, traces, audit_events, invitations, login_attempts, sessions, "
                "memberships, users, api_keys, projects, organizations CASCADE"
            )
        )
        organization = Organization(name="integration")
        db.add(organization)
        db.flush()
        project = Project(name="integration", organization_id=organization.id)
        db.add(project)
        db.flush()
        raw, digest = issue_key()
        db.add(
            ApiKey(
                project_id=project.id,
                key_digest=digest,
                scopes=[
                    "traces:read",
                    "traces:write",
                    "prompts:read",
                    "evaluations:run",
                ],
            )
        )
        project_id = project.id
    app = create_app()
    app.state.db_session_factory = factory

    def override():
        with factory() as db:
            yield db

    app.dependency_overrides[get_db] = override
    try:
        yield TestClient(app), raw, project_id, factory
    finally:
        factory.kw["bind"].dispose()


@pytest.fixture
def evaluation_worker(database_url, monkeypatch):
    """Run the real Celery worker on isolated Redis DB 15 and the test DB."""
    import subprocess
    import sys

    import redis

    redis_url = os.getenv("TEST_REDIS_URL", "redis://127.0.0.1:6379/15")
    broker = redis.Redis.from_url(redis_url)
    broker.ping()
    broker.flushdb()
    monkeypatch.setenv("REDIS_URL", redis_url)
    monkeypatch.setenv("DATABASE_URL", database_url)
    monkeypatch.setenv("TRACEPILOT_TEST_PAID_PROVIDER", "1")
    from tracepilot_api.config import get_settings

    get_settings.cache_clear()
    from tracepilot_api.worker import celery_app

    # The module may already be imported (e.g. by /metrics) with another broker: rebind it.
    celery_app.conf.broker_url = redis_url

    worker = subprocess.Popen(
        [
            sys.executable,
            "-m",
            "celery",
            "-A",
            "tracepilot_api.worker",
            "worker",
            "--pool=solo",
            "--loglevel=ERROR",
            "--without-gossip",
            "--without-mingle",
            "--without-heartbeat",
            f"--hostname=test-{uuid.uuid4().hex}@%h",
        ],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        env=os.environ.copy(),
    )
    deadline = time.monotonic() + 10
    ready = False
    while time.monotonic() < deadline and worker.poll() is None:
        try:
            replies = celery_app.control.inspect(timeout=0.5).ping() or {}
            if replies:
                ready = True
                break
        except Exception:
            pass
        time.sleep(0.1)
    if not ready:
        worker.terminate()
        worker.wait(timeout=10)
        pytest.fail("real Celery worker did not answer readiness ping")
    try:
        yield
    finally:
        worker.terminate()
        worker.wait(timeout=10)
        broker.flushdb()
        broker.close()
        get_settings.cache_clear()


@pytest.fixture
def live_server(client):
    _, key, _, factory = client
    app = create_app()

    def override():
        with factory() as db:
            yield db

    app.dependency_overrides[get_db] = override
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
    config = uvicorn.Config(app, host="127.0.0.1", port=port, log_level="critical", lifespan="off")
    server = uvicorn.Server(config)
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    deadline = time.monotonic() + 5
    while not server.started and time.monotonic() < deadline:
        time.sleep(0.01)
    if not server.started:
        server.should_exit = True
        thread.join(5)
        pytest.fail("uvicorn test server did not start")
    try:
        yield f"http://127.0.0.1:{port}", key, factory
    finally:
        server.should_exit = True
        thread.join(5)
        assert not thread.is_alive(), "uvicorn test server did not stop cleanly"
