"""Authentication, project resolution and central permission policy."""

import hashlib
import secrets
import uuid
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any, Protocol, cast

from fastapi import Depends, Request
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy import select
from sqlalchemy.orm import Session

from tracepilot_api.db import get_db
from tracepilot_api.errors import ApiError
from tracepilot_api.models import ApiKey, AuthSession, Membership, Project, User

bearer = HTTPBearer(auto_error=False)
ROLE_PERMISSIONS = {
    "traces:write": set(),
    "traces:read": {"owner", "developer", "viewer"},
    "project:read": {"owner", "developer", "viewer"},
    "prompts:read": {"owner", "developer", "viewer"},
    "evaluations:run": {"owner", "developer"},
    "datasets:manage": {"owner", "developer"},
    "prompts:manage": {"owner", "developer"},
    "experiments:run": {"owner", "developer"},
    "replays:run": {"owner", "developer"},
    "alerts:manage": {"owner", "developer"},
    "members:manage": {"owner"},
    "keys:manage": {"owner"},
    "projects:manage": {"owner"},
    "settings:manage": {"owner"},
    "audit:read": {"owner"},
    "pricing:manage": {"owner"},
}
KEY_SCOPES = {
    "traces:read": "traces:read",
    "project:read": "traces:read",
    "prompts:read": "prompts:read",
    "evaluations:run": "evaluations:run",
    "experiments:run": "evaluations:run",
    "traces:write": "traces:write",
}


def issue_key() -> tuple[str, str]:
    raw = "tp_" + secrets.token_urlsafe(32)
    return raw, digest(raw)


def digest(raw: str) -> str:
    return hashlib.sha256(raw.encode()).hexdigest()


@dataclass
class Principal:
    kind: str
    user: User | None = None
    key: ApiKey | None = None
    session: AuthSession | None = None
    project_id: uuid.UUID | None = None
    role: str | None = None


class PermissionDependency(Protocol):
    permission: str

    def __call__(self, *args: object, **kwargs: object) -> Principal: ...


def resolve_principal(
    request: Request,
    credentials: HTTPAuthorizationCredentials | None = Depends(bearer),  # noqa: B008
    db: Session = Depends(get_db),  # noqa: B008
) -> Principal:
    if credentials is not None:
        if credentials.scheme.lower() != "bearer":
            raise ApiError(401, "unauthorized", "A valid credential is required.")
        item = db.scalar(select(ApiKey).where(ApiKey.key_digest == digest(credentials.credentials)))
        if item is None or item.revoked_at is not None:
            raise ApiError(401, "unauthorized", "A valid credential is required.")
        project_ref = request.headers.get("X-TracePilot-Project") or request.query_params.get(
            "project_id"
        )
        if project_ref and str(item.project_id) != project_ref:
            raise ApiError(404, "not_found", "Project not found.")
        return Principal(kind="key", key=item, project_id=item.project_id)
    raw = request.cookies.get("tp_session")
    if not raw:
        raise ApiError(401, "unauthorized", "A valid session or project key is required.")
    session = db.scalar(select(AuthSession).where(AuthSession.token_digest == digest(raw)))
    now = datetime.now(UTC)
    if (
        session is None
        or session.revoked_at
        or session.expires_at <= now
        or session.absolute_expires_at <= now
    ):
        raise ApiError(401, "unauthorized", "A valid session or project key is required.")
    user = db.get(User, session.user_id)
    if user is None or user.disabled_at:
        raise ApiError(401, "unauthorized", "A valid session or project key is required.")
    session.expires_at = min(
        now + timedelta(hours=request.app.state.settings.session_idle_hours),
        session.absolute_expires_at,
    )
    db.commit()
    principal = Principal(kind="session", user=user, session=session)
    project_ref = request.headers.get("X-TracePilot-Project") or request.query_params.get(
        "project_id"
    )
    if project_ref:
        try:
            project_id = uuid.UUID(project_ref)
        except ValueError:
            raise ApiError(404, "not_found", "Project not found.") from None
        project = db.get(Project, project_id)
        membership = db.get(Membership, (project.organization_id, user.id)) if project else None
        if (
            not project
            or membership is None
            or (
                request.app.state.settings.tracepilot_mode == "demo"
                and (not session.is_demo or not project.is_demo)
            )
        ):
            raise ApiError(404, "not_found", "Project not found.")
        principal.project_id, principal.role = project_id, membership.role
    return principal


def optional_principal(
    request: Request,
    db: Session = Depends(get_db),  # noqa: B008
) -> Principal | None:
    if not request.cookies.get("tp_session") and not request.headers.get("authorization"):
        return None
    return resolve_principal(request, None, db)


def require(permission: str) -> PermissionDependency:
    if permission not in ROLE_PERMISSIONS:
        raise ValueError(f"Unknown permission: {permission}")

    def dependency(
        request: Request,
        principal: Principal = Depends(resolve_principal),  # noqa: B008
    ) -> Principal:
        if principal.kind == "key":
            if principal.key is None:
                raise ApiError(401, "unauthorized", "A valid credential is required.")
            required_scope = KEY_SCOPES.get(permission)
            if (
                principal.project_id is None
                or required_scope is None
                or required_scope not in (principal.key.scopes or [])
            ):
                raise ApiError(
                    403, "forbidden", "This credential does not have the required permission."
                )
            return principal
        if principal.session and principal.session.is_demo and permission == "evaluations:run":
            return principal
        if permission in {"traces:read", "prompts:read", "evaluations:run"}:
            if principal.project_id is None:
                raise ApiError(404, "not_found", "Project not found.")
        if principal.project_id is not None:
            # Membership is resolved in resolve_principal; project-level permissions use its role.
            if permission not in {
                "members:manage",
                "projects:manage",
                "settings:manage",
                "audit:read",
                "keys:manage",
            }:
                if principal.role not in ROLE_PERMISSIONS[permission]:
                    raise ApiError(
                        403, "forbidden", "This account does not have the required permission."
                    )
        elif permission not in {
            "members:manage",
            "projects:manage",
            "settings:manage",
            "audit:read",
            "keys:manage",
            "project:read",
        }:
            raise ApiError(404, "not_found", "Project not found.")
        if request.method in {"POST", "PUT", "PATCH", "DELETE"}:
            settings = request.app.state.settings
            origin = request.headers.get("Origin")
            if origin and origin not in settings.origin_set:
                raise ApiError(403, "origin_not_allowed", "Request origin is not allowed.")
            csrf = request.headers.get("X-CSRF-Token")
            if (
                not csrf
                or principal.session is None
                or digest(csrf) != principal.session.csrf_digest
            ):
                raise ApiError(403, "csrf_failed", "A valid CSRF token is required.")
        return principal

    dependency.__name__ = f"require_{permission.replace(':', '_').replace('-', '_')}"
    cast(Any, dependency).permission = permission
    return cast(PermissionDependency, dependency)


def require_project(
    principal: Principal = Depends(require("traces:read")),  # noqa: B008
) -> uuid.UUID:
    if principal.project_id is None:
        raise ApiError(404, "not_found", "Project not found.")
    return principal.project_id


def require_project_write(
    principal: Principal = Depends(require("traces:write")),  # noqa: B008
) -> uuid.UUID:
    if principal.project_id is None:
        raise ApiError(404, "not_found", "Project not found.")
    return principal.project_id


cast(Any, require_project).permission = "traces:read"
cast(Any, require_project_write).permission = "traces:write"


def require_dataset_read(
    principal: Principal = Depends(resolve_principal),  # noqa: B008
) -> Principal:
    """Dataset read access: normal project readers, plus evaluations:run keys."""
    if principal.project_id is None:
        raise ApiError(404, "not_found", "Project not found.")
    if principal.kind == "key":
        if principal.key is None:
            raise ApiError(401, "unauthorized", "A valid credential is required.")
        scopes = principal.key.scopes or []
        if not {"traces:read", "evaluations:run"}.intersection(scopes):
            raise ApiError(
                403, "forbidden", "This credential does not have the required permission."
            )
    elif principal.role not in ROLE_PERMISSIONS["project:read"]:
        raise ApiError(403, "forbidden", "This account does not have the required permission.")
    return principal


cast(Any, require_dataset_read).permission = "project:read"


def require_dataset_project(
    principal: Principal = Depends(require_dataset_read),  # noqa: B008
) -> uuid.UUID:
    if principal.project_id is None:
        raise ApiError(404, "not_found", "Project not found.")
    return principal.project_id


cast(Any, require_dataset_project).permission = "project:read"
