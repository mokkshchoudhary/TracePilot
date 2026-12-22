import secrets
import uuid
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import select

from tracepilot_api.models import (
    ApiKey,
    AuditEvent,
    AuthSession,
    Invitation,
    Membership,
    Organization,
    Project,
    User,
)
from tracepilot_api.security import digest, issue_key


def _account(factory, *, org_name="org-a", role="owner", email=None):
    with factory.begin() as db:
        org = Organization(name=org_name)
        user = User(
            email=email or f"{uuid.uuid4().hex}@example.test",
            display_name="Test user",
            password_hash="unused",
        )
        db.add_all([org, user])
        db.flush()
        membership = Membership(organization_id=org.id, user_id=user.id, role=role)
        db.add(membership)
        project = Project(name="project", organization_id=org.id)
        db.add(project)
        db.flush()
        return org.id, user.id, project.id


def _session(factory, user_id, *, revoked=False, expires=None):
    token, csrf = secrets.token_urlsafe(32), secrets.token_urlsafe(32)
    with factory.begin() as db:
        db.add(
            AuthSession(
                user_id=user_id,
                token_digest=digest(token),
                csrf_digest=digest(csrf),
                expires_at=expires or datetime.now(UTC) + timedelta(hours=1),
                absolute_expires_at=datetime.now(UTC) + timedelta(days=7),
                revoked_at=datetime.now(UTC) if revoked else None,
            )
        )
    return token, csrf


def _session_headers(c, token, csrf=None, project_id=None, **extra):
    c.cookies.set("tp_session", token)
    headers = dict(extra)
    if csrf:
        headers["X-CSRF-Token"] = csrf
    if project_id:
        headers["X-TracePilot-Project"] = str(project_id)
    return headers


@pytest.mark.parametrize(
    "role,read_status,write_status",
    [("owner", 200, 403), ("developer", 200, 403), ("viewer", 200, 403)],
)
def test_trace_permissions_for_every_member_role(client, role, read_status, write_status):
    c, _, _, factory = client
    _, user_id, project_id = _account(factory, role=role)
    token, csrf = _session(factory, user_id)
    headers = _session_headers(c, token, csrf, project_id)
    assert c.get("/v1/traces", headers=headers).status_code == read_status
    body = {
        "trace_id": "1" * 32,
        "spans": [
            {
                "span_id": "a" * 16,
                "parent_span_id": None,
                "name": "root",
                "kind": "internal",
                "started_at": "2026-01-01T00:00:00Z",
                "ended_at": "2026-01-01T00:00:01Z",
                "status": "ok",
            }
        ],
    }
    response = c.post("/v1/traces", json=body, headers=headers)
    assert response.status_code == write_status
    if response.status_code == write_status and response.status_code == 403:
        assert response.json()["error"]["code"] == "forbidden"


@pytest.mark.parametrize(
    "role,expected",
    [("owner", 200), ("developer", 403), ("viewer", 403)],
)
def test_project_and_key_management_permissions_by_role(client, role, expected):
    c, _, _, factory = client
    org_id, user_id, project_id = _account(factory, role=role)
    token, csrf = _session(factory, user_id)
    headers = _session_headers(c, token, csrf)
    assert c.get(f"/v1/projects/{project_id}/keys", headers=headers).status_code == expected
    create = c.post(
        "/v1/projects",
        json={"organization_id": str(org_id), "name": "role project"},
        headers=headers,
    )
    assert create.status_code == expected
    if expected == 200:
        assert create.json()["organization_id"] == str(org_id)


def test_sessions_are_project_scoped_and_reject_expired_or_revoked(client):
    c, _, _, factory = client
    _, user_id, project_id = _account(factory)
    expired, _ = _session(factory, user_id, expires=datetime.now(UTC) - timedelta(seconds=1))
    revoked, _ = _session(factory, user_id, revoked=True)
    assert c.get("/v1/projects", headers=_session_headers(c, expired)).status_code == 401
    assert c.get("/v1/projects", headers=_session_headers(c, revoked)).status_code == 401
    token, _csrf = _session(factory, user_id)
    with factory() as db:
        other_org = Organization(name="other")
        db.add(other_org)
        db.flush()
        hidden = Project(name="hidden", organization_id=other_org.id)
        db.add(hidden)
        db.flush()
        hidden_id = hidden.id
    assert (
        c.get("/v1/project", headers=_session_headers(c, token, project_id=hidden_id)).status_code
        == 404
    )
    assert (
        c.get("/v1/project", headers=_session_headers(c, token, project_id=project_id)).status_code
        == 200
    )


def test_csrf_and_origin_are_enforced_for_session_mutations(client):
    c, _, _, factory = client
    org_id, user_id, _ = _account(factory)
    token, csrf = _session(factory, user_id)
    headers = _session_headers(c, token)
    path = f"/v1/organizations/{org_id}/invitations"
    assert c.post(path, json={"role": "viewer"}, headers=headers).status_code == 403
    assert (
        c.post(path, json={"role": "viewer"}, headers=headers | {"X-CSRF-Token": "wrong"}).json()[
            "error"
        ]["code"]
        == "csrf_failed"
    )
    blocked = headers | {"X-CSRF-Token": csrf, "Origin": "https://not-allowed.example"}
    response = c.post(path, json={"role": "viewer"}, headers=blocked)
    assert response.status_code == 403
    assert response.json()["error"]["code"] == "origin_not_allowed"
    allowed = headers | {"X-CSRF-Token": csrf}
    assert c.post(path, json={"role": "viewer"}, headers=allowed).status_code == 200


def test_login_setup_generic_errors_and_rate_limit(client):
    c, _, _, factory = client
    c.app.state.settings.cookie_secure = "false"
    # Setup is available only while no user exists; fixture creates none.
    payload = {
        "email": "Owner@Example.test",
        "password": "a-very-long-test-password",
        "display_name": "Owner",
        "organization_name": "First organization",
    }
    first = c.post("/v1/auth/setup", json=payload)
    assert first.status_code == 200
    assert first.json()["user"]["email"] == "owner@example.test"
    assert "httponly" in first.headers["set-cookie"].lower()
    assert "tp_csrf=" in first.headers["set-cookie"]
    assert c.get("/v1/auth/status").json()["user"]["email"] == "owner@example.test"
    assert c.post("/v1/auth/setup", json=payload).status_code == 409
    logout = c.post("/v1/auth/logout", headers={"X-CSRF-Token": first.json()["csrf_token"]})
    assert logout.status_code == 200
    assert c.get("/v1/auth/me").status_code == 401
    unknown = c.post("/v1/auth/login", json={"email": "none@example.test", "password": "wrong"})
    wrong = c.post("/v1/auth/login", json={"email": "owner@example.test", "password": "wrong"})
    assert unknown.status_code == wrong.status_code == 401
    assert unknown.json() == wrong.json()
    for _ in range(4):
        assert (
            c.post(
                "/v1/auth/login", json={"email": "owner@example.test", "password": "wrong"}
            ).status_code
            == 401
        )
    limited = c.post("/v1/auth/login", json={"email": "owner@example.test", "password": "wrong"})
    assert limited.status_code == 429
    assert limited.headers["retry-after"]


def test_key_scopes_rotation_revocation_and_cross_project_header(client):
    c, original, project_id, factory = client
    with factory.begin() as db:
        project = db.get(Project, project_id)
        raw, key_digest = issue_key()
        scoped = ApiKey(
            project_id=project_id, name="read-only", scopes=["traces:read"], key_digest=key_digest
        )
        db.add(scoped)
        db.flush()
        other = Project(name="other-project", organization_id=project.organization_id)
        db.add(other)
        db.flush()
        other_id = other.id
    assert c.get("/v1/traces", headers={"Authorization": f"Bearer {raw}"}).status_code == 200
    assert (
        c.post(
            "/v1/traces",
            json={"trace_id": "1" * 32, "spans": []},
            headers={"Authorization": f"Bearer {raw}"},
        ).status_code
        == 403
    )
    assert (
        c.get(
            "/v1/project",
            headers={"Authorization": f"Bearer {original}", "X-TracePilot-Project": str(other_id)},
        ).status_code
        == 404
    )
    # Simulate an owner session to exercise rotation directly through the API.
    org_id, owner_id, project_id2 = _account(factory, org_name="keys")
    token, csrf = _session(factory, owner_id)
    headers = _session_headers(c, token, csrf)
    created = c.post(
        f"/v1/projects/{project_id2}/keys",
        json={"name": "ci", "scopes": ["traces:read"]},
        headers=headers,
    )
    assert created.status_code == 200
    created_data = created.json()
    new = c.post(f"/v1/projects/{project_id2}/keys/{created_data['id']}/rotate", headers=headers)
    assert new.status_code == 200
    assert (
        c.get("/v1/project", headers={"Authorization": f"Bearer {created_data['key']}"}).status_code
        == 401
    )
    assert (
        c.get("/v1/project", headers={"Authorization": f"Bearer {new.json()['key']}"}).status_code
        == 200
    )
    assert c.get(f"/v1/projects/{project_id2}/keys", headers=headers).status_code == 200
    assert (
        c.delete(f"/v1/projects/{project_id2}/keys/{new.json()['id']}", headers=headers).status_code
        == 200
    )
    assert (
        c.get("/v1/project", headers={"Authorization": f"Bearer {new.json()['key']}"}).status_code
        == 401
    )


def test_admin_created_project_key_still_ingests_and_reads(client, monkeypatch):
    from contextlib import redirect_stdout
    from io import StringIO

    import tracepilot_api.admin as admin

    c, _, _, factory = client
    monkeypatch.setattr(admin, "make_session_factory", lambda: factory)
    output = StringIO()
    with redirect_stdout(output):
        assert admin.main(["create-project", "--name", "cli integration"]) == 0
    lines = dict(line.split(": ", 1) for line in output.getvalue().splitlines() if ": " in line)
    key = lines["project_key"]
    headers = {"Authorization": f"Bearer {key}"}
    body = {
        "trace_id": "9" * 32,
        "spans": [
            {
                "span_id": "a" * 16,
                "parent_span_id": None,
                "name": "support.request",
                "kind": "internal",
                "started_at": "2026-01-01T00:00:00Z",
                "ended_at": "2026-01-01T00:00:01Z",
                "status": "ok",
            }
        ],
    }
    assert c.post("/v1/traces", json=body, headers=headers).status_code == 201
    assert c.get("/v1/traces/" + "9" * 32, headers=headers).status_code == 200


def test_invitations_expire_revoke_accept_once_and_audit_redacts_secrets(client):
    c, _, _, factory = client
    org_id, owner_id, _ = _account(factory)
    token, csrf = _session(factory, owner_id)
    headers = _session_headers(c, token, csrf)
    response = c.post(
        f"/v1/organizations/{org_id}/invitations", json={"role": "developer"}, headers=headers
    )
    assert response.status_code == 200
    link = response.json()["invite_path"]
    invite_token = link.rsplit("/", 1)[1]
    assert c.get(f"/v1/invitations/{invite_token}").json()["role"] == "developer"
    c.cookies.clear()
    accepted = c.post(
        f"/v1/invitations/{invite_token}/accept",
        json={
            "email": "new@example.test",
            "password": "another-long-password",
            "display_name": "New",
        },
    )
    assert accepted.status_code == 200
    c.cookies.clear()
    assert (
        c.post(
            f"/v1/invitations/{invite_token}/accept",
            json={
                "email": "again@example.test",
                "password": "another-long-password",
                "display_name": "New",
            },
        ).status_code
        == 410
    )
    c.cookies.set("tp_session", token)
    listed = c.get(f"/v1/organizations/{org_id}/invitations", headers=headers)
    assert listed.status_code == 200 and "token" not in listed.text
    with factory() as db:
        items = db.scalars(select(AuditEvent).where(AuditEvent.organization_id == org_id)).all()
        encoded = " ".join(str(event.metadata_json) for event in items)
        assert invite_token not in encoded
        assert "another-long-password" not in encoded
        assert all(
            event.action in {"invitation.created", "invitation.accepted", "membership.added"}
            for event in items
        )


def test_audit_records_key_and_invitation_actions_without_plaintext(client):
    c, _, _, factory = client
    org_id, owner_id, project_id = _account(factory)
    token, csrf = _session(factory, owner_id)
    headers = _session_headers(c, token, csrf)
    key_response = c.post(
        f"/v1/projects/{project_id}/keys",
        json={"name": "local-ci", "scopes": ["traces:read"]},
        headers=headers,
    )
    assert key_response.status_code == 200
    key_text = key_response.json()["key"]
    invite_response = c.post(
        f"/v1/organizations/{org_id}/invitations", json={"role": "viewer"}, headers=headers
    )
    invite_token = invite_response.json()["invite_path"].rsplit("/", 1)[1]
    response = c.get("/v1/audit", params={"organization_id": str(org_id)}, headers=headers)
    assert response.status_code == 200
    assert {"key.created", "invitation.created"}.issubset(
        {event["action"] for event in response.json()["items"]}
    )
    with factory() as db:
        events = db.scalars(select(AuditEvent).where(AuditEvent.organization_id == org_id)).all()
        serialized = str([event.metadata_json for event in events])
    assert key_text not in serialized
    assert invite_token not in serialized
    assert "local-ci" in serialized


def test_last_owner_protection_and_viewer_cannot_manage_members(client):
    c, _, _, factory = client
    org_id, owner_id, _ = _account(factory)
    token, csrf = _session(factory, owner_id)
    owner_headers = _session_headers(c, token, csrf)
    with factory.begin() as db:
        developer = User(email="developer@example.test", display_name="Dev", password_hash="x")
        db.add(developer)
        db.flush()
        db.add(Membership(organization_id=org_id, user_id=developer.id, role="developer"))
        developer_id = developer.id
    assert (
        c.patch(
            f"/v1/organizations/{org_id}/members/{owner_id}",
            json={"role": "viewer"},
            headers=owner_headers,
        ).status_code
        == 409
    )
    assert (
        c.delete(
            f"/v1/organizations/{org_id}/members/{owner_id}", headers=owner_headers
        ).status_code
        == 409
    )
    token2, csrf2 = _session(factory, developer_id)
    response = c.patch(
        f"/v1/organizations/{org_id}/members/{owner_id}",
        json={"role": "viewer"},
        headers=_session_headers(c, token2, csrf2),
    )
    assert response.status_code == 403


def test_expired_and_revoked_invitations_are_unavailable(client):
    c, _, _, factory = client
    org_id, owner_id, _ = _account(factory)
    token, csrf = _session(factory, owner_id)
    headers = _session_headers(c, token, csrf)
    response = c.post(
        f"/v1/organizations/{org_id}/invitations", json={"role": "viewer"}, headers=headers
    )
    invitation_id = response.json()["id"]
    raw = response.json()["invite_path"].rsplit("/", 1)[1]
    assert (
        c.delete(
            f"/v1/organizations/{org_id}/invitations/{invitation_id}", headers=headers
        ).status_code
        == 200
    )
    c.cookies.clear()
    assert (
        c.post(
            f"/v1/invitations/{raw}/accept",
            json={
                "email": "revoked@example.test",
                "password": "long-password-value",
                "display_name": "X",
            },
        ).status_code
        == 410
    )
    c.cookies.set("tp_session", token)
    response = c.post(
        f"/v1/organizations/{org_id}/invitations", json={"role": "viewer"}, headers=headers
    )
    raw_expired = response.json()["invite_path"].rsplit("/", 1)[1]
    with factory.begin() as db:
        row = db.scalar(select(Invitation).where(Invitation.token_digest == digest(raw_expired)))
        row.expires_at = datetime.now(UTC) - timedelta(seconds=1)
    c.cookies.clear()
    assert (
        c.post(
            f"/v1/invitations/{raw_expired}/accept",
            json={
                "email": "expired@example.test",
                "password": "long-password-value",
                "display_name": "X",
            },
        ).status_code
        == 410
    )


def test_two_concurrent_invitation_accepts_have_one_winner(client):
    c, _, _, factory = client
    org_id, owner_id, _ = _account(factory)
    owner_token, owner_csrf = _session(factory, owner_id)
    create_headers = _session_headers(c, owner_token, owner_csrf)
    created = c.post(
        f"/v1/organizations/{org_id}/invitations",
        json={"role": "developer"},
        headers=create_headers,
    )
    raw = created.json()["invite_path"].rsplit("/", 1)[1]
    _, user_id, _ = _account(factory, org_name="invitee", role="viewer")
    user_token, user_csrf = _session(factory, user_id)

    def accept(_):
        c.cookies.set("tp_session", user_token)
        return c.post(
            f"/v1/invitations/{raw}/accept", json={}, headers={"X-CSRF-Token": user_csrf}
        ).status_code

    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(accept, range(2)))
    assert sorted(results) == [200, 410]
