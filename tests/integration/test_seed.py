import json
from contextlib import redirect_stdout
from io import StringIO

from sqlalchemy import func, select

from tracepilot_api.models import ApiKey, Project, Span, Trace


def test_seed_idempotency_demo_data_and_dev_key_rotation(client, monkeypatch):
    _, _, _, factory = client
    import tracepilot_api.seed as seed

    monkeypatch.setattr(seed, "make_session_factory", lambda: factory)
    out = StringIO()
    with redirect_stdout(out):
        assert seed.main([]) == 0
    with factory() as db:
        counts = (
            db.scalar(select(func.count()).select_from(Project)),
            db.scalar(select(func.count()).select_from(Trace)),
            db.scalar(select(func.count()).select_from(Span)),
        )
        projects = list(db.scalars(select(Project).where(Project.is_demo.is_(True))))
        assert len(projects) == 2
        demo = next(p for p in projects if p.name == "Synthetic demo")
        assert (
            db.scalar(select(func.count()).select_from(Trace).where(Trace.project_id == demo.id))
            == 150
        )
        assert (
            db.scalar(
                select(func.count())
                .select_from(Span)
                .where(
                    Span.project_id == demo.id,
                    Span.name == "orders.lookup",
                    Span.error_type == "TimeoutError",
                )
            )
            > 0
        )
    with redirect_stdout(StringIO()):
        assert seed.main([]) == 0
    with factory() as db:
        assert counts == (
            db.scalar(select(func.count()).select_from(Project)),
            db.scalar(select(func.count()).select_from(Trace)),
            db.scalar(select(func.count()).select_from(Span)),
        )
    from pathlib import Path

    path = Path(".tmp") / "seed-test-keys.json"
    out = StringIO()
    with redirect_stdout(out):
        seed.main(["--dev-keys-file", str(path)])
    assert not any(p["key"] in out.getvalue() for p in json.loads(path.read_text())["projects"])
    first = json.loads(path.read_text())["projects"]
    with redirect_stdout(StringIO()):
        seed.main(["--dev-keys-file", str(path)])
    second = json.loads(path.read_text())["projects"]
    with factory() as db:
        assert (
            db.scalar(
                select(func.count())
                .select_from(ApiKey)
                .where(ApiKey.name == "dev-proxy", ApiKey.revoked_at.is_(None))
            )
            == 2
        )
    for old in first:
        assert (
            client[0]
            .get("/v1/project", headers={"Authorization": f"Bearer {old['key']}"})
            .status_code
            == 401
        )
    for fresh in second:
        assert (
            client[0]
            .get("/v1/project", headers={"Authorization": f"Bearer {fresh['key']}"})
            .status_code
            == 200
        )
