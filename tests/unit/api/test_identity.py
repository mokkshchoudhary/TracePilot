from tracepilot_api.main import app
from tracepilot_api.security import ROLE_PERMISSIONS, require
from tracepilot_api.services.identity import redact_metadata


def test_redaction_drops_sensitive_metadata_keys_recursively():
    value = {
        "label": "safe",
        "api_key": "plaintext",
        "nested": {"password": "pw", "count": 3, "token_digest": "digest"},
        "list": [{"session_token": "session", "status": "ok"}],
    }
    assert redact_metadata(value) == {
        "label": "safe",
        "nested": {"count": 3},
        "list": [{"status": "ok"}],
    }


def test_permission_table_covers_named_permissions_and_expected_roles():
    assert ROLE_PERMISSIONS["traces:read"] == {"owner", "developer", "viewer"}
    assert ROLE_PERMISSIONS["evaluations:run"] == {"owner", "developer"}
    assert ROLE_PERMISSIONS["keys:manage"] == {"owner"}
    for name in ROLE_PERMISSIONS:
        assert getattr(require(name), "permission") == name


def _routes(routes):
    for route in routes:
        if hasattr(route, "routes"):
            yield from _routes(route.routes)
        elif getattr(route, "path", "").startswith("/v1"):
            yield route


def _declared_permission(dependant):
    for dependency in dependant.dependencies:
        if getattr(dependency.call, "permission", None):
            return True
        if _declared_permission(dependency):
            return True
    return False


def test_every_protected_v1_route_declares_permission_dependency():
    public = {
        ("GET", "/v1/auth/status"),
        ("POST", "/v1/auth/setup"),
        ("POST", "/v1/auth/login"),
        ("POST", "/v1/auth/logout"),
        ("GET", "/v1/auth/me"),
        ("GET", "/v1/invitations/{token}"),
        ("POST", "/v1/invitations/{token}/accept"),
    }
    routes = list(_routes(app.routes))
    missing = []
    for route in routes:
        for method in route.methods - {"HEAD", "OPTIONS"}:
            if (method, route.path) not in public and not _declared_permission(route.dependant):
                missing.append(f"{method} {route.path}")
    assert not missing, f"Protected routes without permission declarations: {missing}"
