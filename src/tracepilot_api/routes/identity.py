# ruff: noqa: B008

import hashlib
import secrets
import uuid
from datetime import UTC, datetime, timedelta
from typing import Literal, TypedDict

from argon2 import PasswordHasher
from argon2.exceptions import VerifyMismatchError
from fastapi import APIRouter, Depends, Query, Request, Response
from sqlalchemy import func, select, text, update
from sqlalchemy.orm import Session

from tracepilot_api.auth_schemas import (
    AuditList,
    AuditOut,
    AuthStatusOut,
    InvitationAcceptIn,
    InvitationCreated,
    InvitationIn,
    InvitationLookupOut,
    InvitationOut,
    KeyCreated,
    KeyCreateIn,
    KeyOut,
    LoginIn,
    LoginOut,
    MemberOut,
    MemberRoleIn,
    MembershipOut,
    MeOut,
    OkOut,
    OrganizationIn,
    OrganizationOut,
    ProjectIdentityOut,
    ProjectIn,
    SetupIn,
    UserOut,
)
from tracepilot_api.db import get_db
from tracepilot_api.errors import ApiError
from tracepilot_api.models import (
    ApiKey,
    AuditEvent,
    AuthSession,
    Invitation,
    LoginAttempt,
    Membership,
    Organization,
    Project,
    User,
)
from tracepilot_api.security import (
    Principal,
    digest,
    issue_key,
    optional_principal,
    require,
    resolve_principal,
)
from tracepilot_api.services.identity import email_digest, record_audit

router = APIRouter(prefix="/v1", tags=["identity"])
hasher = PasswordHasher()
DUMMY_HASH = hasher.hash("TracePilot constant-work dummy password")
ROLES = {"owner", "developer", "viewer"}


class SessionCookieOptions(TypedDict):
    path: str
    secure: bool
    samesite: Literal["lax", "strict", "none"]


def _session_user(principal: Principal) -> User:
    if principal.user is None:
        raise ApiError(401, "unauthorized", "An account session is required.")
    return principal.user


def _session_row(principal: Principal) -> AuthSession:
    if principal.session is None:
        raise ApiError(401, "unauthorized", "An account session is required.")
    return principal.session


def _user(user: User) -> UserOut:
    return UserOut(id=user.id, email=user.email, display_name=user.display_name)


def _secure(request: Request) -> bool:
    setting = request.app.state.settings.cookie_secure.lower()
    if setting in {"true", "1", "yes"}:
        return True
    if setting in {"false", "0", "no"}:
        return False
    return request.url.scheme == "https" or request.url.hostname not in {
        "localhost",
        "127.0.0.1",
        "::1",
    }


def _login(
    db: Session, user: User, request: Request, response: Response, *, is_demo: bool = False
) -> LoginOut:
    settings = request.app.state.settings
    now = datetime.now(UTC)
    raw, csrf = secrets.token_urlsafe(32), secrets.token_urlsafe(32)
    row = AuthSession(
        user_id=user.id,
        token_digest=digest(raw),
        csrf_digest=digest(csrf),
        expires_at=now + timedelta(hours=settings.session_idle_hours),
        absolute_expires_at=now + timedelta(days=settings.session_absolute_days),
        is_demo=is_demo,
    )
    db.add(row)
    db.commit()
    common: SessionCookieOptions = {"path": "/", "secure": _secure(request), "samesite": "lax"}
    response.set_cookie("tp_session", raw, httponly=True, **common)
    response.set_cookie(
        "tp_csrf", csrf, httponly=False, samesite="strict", path="/", secure=_secure(request)
    )
    return LoginOut(user=_user(user), csrf_token=csrf)


def _org_role(db: Session, principal: Principal, organization_id: uuid.UUID) -> str:
    if principal.kind != "session" or principal.user is None:
        raise ApiError(403, "forbidden", "This operation requires an account session.")
    role = db.scalar(
        select(Membership.role).where(
            Membership.organization_id == organization_id,
            Membership.user_id == _session_user(principal).id,
        )
    )
    if role is None:
        raise ApiError(404, "not_found", "Organization not found.")
    return role


def _org_permission(db: Session, principal: Principal, organization_id: uuid.UUID, permission: str):
    role = _org_role(db, principal, organization_id)
    from tracepilot_api.security import ROLE_PERMISSIONS

    if role not in ROLE_PERMISSIONS[permission]:
        raise ApiError(403, "forbidden", "This account does not have the required permission.")


@router.get("/auth/status", response_model=AuthStatusOut, operation_id="auth_status")
def auth_status(
    request: Request,
    db: Session = Depends(get_db),
):
    count = db.scalar(select(func.count()).select_from(User)) or 0
    user = None
    raw = request.cookies.get("tp_session")
    if raw:
        session = db.scalar(
            select(AuthSession).where(
                AuthSession.token_digest == digest(raw),
                AuthSession.revoked_at.is_(None),
                AuthSession.expires_at > datetime.now(UTC),
            )
        )
        user_row = db.get(User, session.user_id) if session else None
        if user_row and not user_row.disabled_at:
            user = _user(user_row)
    return {
        "setup_required": count == 0,
        "user": user,
        "demo_mode": request.app.state.settings.tracepilot_mode == "demo",
    }


@router.post("/auth/demo", response_model=LoginOut, operation_id="auth_demo")
def demo_login(request: Request, response: Response, db: Session = Depends(get_db)):
    if request.app.state.settings.tracepilot_mode != "demo":
        raise ApiError(404, "not_found", "Demo mode is not enabled.")
    ip = request.client.host if request.client else "unknown"
    ip_hash = hashlib.sha256(ip.encode()).hexdigest()
    since = datetime.now(UTC) - timedelta(minutes=15)
    attempts = (
        db.scalar(
            select(func.count())
            .select_from(LoginAttempt)
            .where(
                LoginAttempt.ip_digest == ip_hash,
                LoginAttempt.created_at >= since,
            )
        )
        or 0
    )
    if attempts >= 30:
        raise ApiError(
            429,
            "rate_limited",
            "Too many sign-in attempts. Try again later.",
            {"Retry-After": "900"},
        )
    user = db.scalar(
        select(User).where(User.email == "demo-viewer@example.invalid", User.disabled_at.is_(None))
    )
    if user is None:
        raise ApiError(503, "demo_unavailable", "Synthetic demo data has not been seeded.")
    db.add(LoginAttempt(subject_digest=email_digest(user.email), ip_digest=ip_hash, succeeded=True))
    db.commit()
    return _login(db, user, request, response, is_demo=True)


@router.post("/auth/setup", response_model=LoginOut, operation_id="auth_setup")
def setup(payload: SetupIn, request: Request, response: Response, db: Session = Depends(get_db)):
    db.execute(text("SELECT pg_advisory_xact_lock(746289134)"))
    if db.scalar(select(func.count()).select_from(User)):
        db.rollback()
        raise ApiError(409, "setup_complete", "Initial setup has already been completed.")
    email = payload.email.strip().lower()
    if "@" not in email:
        raise ApiError(422, "invalid_request", "A valid email address is required.")
    user = User(
        email=email,
        display_name=payload.display_name.strip(),
        password_hash=hasher.hash(payload.password),
    )
    db.add(user)
    db.flush()
    local = db.scalar(
        select(Organization)
        .where(Organization.name == "Local organization")
        .order_by(Organization.created_at)
    )
    if local and not db.scalar(
        select(Membership.organization_id).where(Membership.organization_id == local.id)
    ):
        org = local
        org.name = payload.organization_name
        db.execute(
            update(Project).where(Project.organization_id == org.id).values(organization_id=org.id)
        )
    else:
        org = Organization(name=payload.organization_name)
        db.add(org)
        db.flush()
    db.add(Membership(organization_id=org.id, user_id=user.id, role="owner"))
    record_audit(
        db,
        organization_id=org.id,
        actor_user_id=user.id,
        action="setup.completed",
        target_type="organization",
        target_id=str(org.id),
    )
    db.commit()
    return _login(db, user, request, response)


@router.post("/auth/login", response_model=LoginOut, operation_id="auth_login")
def login(payload: LoginIn, request: Request, response: Response, db: Session = Depends(get_db)):
    email = payload.email.strip().lower()
    subject = email_digest(email)
    ip = request.client.host if request.client else "unknown"
    ip_hash = hashlib.sha256(ip.encode()).hexdigest()
    since = datetime.now(UTC) - timedelta(minutes=15)
    subject_fails = (
        db.scalar(
            select(func.count())
            .select_from(LoginAttempt)
            .where(
                LoginAttempt.subject_digest == subject,
                LoginAttempt.succeeded.is_(False),
                LoginAttempt.created_at >= since,
            )
        )
        or 0
    )
    ip_fails = (
        db.scalar(
            select(func.count())
            .select_from(LoginAttempt)
            .where(
                LoginAttempt.ip_digest == ip_hash,
                LoginAttempt.succeeded.is_(False),
                LoginAttempt.created_at >= since,
            )
        )
        or 0
    )
    if subject_fails >= 5 or ip_fails >= 30:
        raise ApiError(
            429,
            "rate_limited",
            "Too many failed login attempts. Try again later.",
            {"Retry-After": "900"},
        )
    user = db.scalar(select(User).where(User.email == email, User.disabled_at.is_(None)))
    valid = False
    try:
        valid = hasher.verify(user.password_hash if user else DUMMY_HASH, payload.password)
    except VerifyMismatchError:
        valid = False
    if not user or not valid:
        db.add(LoginAttempt(subject_digest=subject, ip_digest=ip_hash, succeeded=False))
        db.commit()
        raise ApiError(401, "unauthorized", "Email or password is incorrect.")
    if hasher.check_needs_rehash(user.password_hash):
        user.password_hash = hasher.hash(payload.password)
    db.add(LoginAttempt(subject_digest=subject, ip_digest=ip_hash, succeeded=True))
    db.commit()
    return _login(db, user, request, response)


@router.post("/auth/logout", response_model=OkOut, operation_id="auth_logout")
def logout(request: Request, response: Response, db: Session = Depends(get_db)):
    raw = request.cookies.get("tp_session")
    csrf = request.headers.get("X-CSRF-Token")
    origin = request.headers.get("Origin")
    settings = request.app.state.settings
    if origin and origin not in settings.origin_set:
        raise ApiError(403, "origin_not_allowed", "Request origin is not allowed.")
    session = db.scalar(select(AuthSession).where(AuthSession.token_digest == digest(raw or "")))
    if session:
        if not csrf or digest(csrf) != session.csrf_digest:
            raise ApiError(403, "csrf_failed", "A valid CSRF token is required.")
        session.revoked_at = datetime.now(UTC)
        db.commit()
    response.delete_cookie("tp_session", path="/")
    response.delete_cookie("tp_csrf", path="/")
    return {"ok": True}


@router.get("/auth/me", response_model=MeOut, operation_id="auth_me")
def me(
    request: Request,
    principal: Principal = Depends(resolve_principal),
    db: Session = Depends(get_db),
):
    if principal.kind != "session":
        raise ApiError(401, "unauthorized", "An account session is required.")
    rows = db.execute(
        select(Membership, Organization)
        .join(Organization)
        .where(Membership.user_id == _session_user(principal).id)
    ).all()
    csrf = request.cookies.get("tp_csrf", "") if request else ""
    return MeOut(
        **_user(_session_user(principal)).model_dump(),
        csrf_token=csrf,
        memberships=[
            MembershipOut(organization_id=m.organization_id, organization_name=o.name, role=m.role)
            for m, o in rows
        ],
    )


@router.get(
    "/organizations", response_model=list[OrganizationOut], operation_id="list_organizations"
)
def organizations(
    principal: Principal = Depends(require("project:read")),
    db: Session = Depends(get_db),
):
    if principal.kind != "session":
        return []
    rows = db.execute(
        select(Organization, Membership.role)
        .join(Membership)
        .where(Membership.user_id == _session_user(principal).id)
        .order_by(Organization.created_at)
    ).all()
    return [
        OrganizationOut(id=o.id, name=o.name, role=role, created_at=o.created_at)
        for o, role in rows
    ]


@router.post("/organizations", response_model=OrganizationOut, operation_id="create_organization")
def create_organization(
    payload: OrganizationIn,
    principal: Principal = Depends(require("projects:manage")),
    db: Session = Depends(get_db),
):
    if principal.kind != "session":
        raise ApiError(403, "forbidden", "An account session is required.")
    org = Organization(name=payload.name)
    db.add(org)
    db.flush()
    db.add(Membership(organization_id=org.id, user_id=_session_user(principal).id, role="owner"))
    record_audit(
        db,
        organization_id=org.id,
        actor_user_id=_session_user(principal).id,
        action="organization.created",
        target_type="organization",
        target_id=str(org.id),
    )
    db.commit()
    return OrganizationOut(id=org.id, name=org.name, role="owner", created_at=org.created_at)


@router.get(
    "/organizations/{organization_id}/members",
    response_model=list[MemberOut],
    operation_id="list_members",
)
def members(
    organization_id: uuid.UUID,
    principal: Principal = Depends(require("members:manage")),
    db: Session = Depends(get_db),
):
    _org_permission(db, principal, organization_id, "members:manage")
    rows = db.execute(
        select(Membership, User)
        .join(User)
        .where(Membership.organization_id == organization_id)
        .order_by(User.email)
    ).all()
    return [
        MemberOut(
            user_id=u.id,
            email=u.email,
            display_name=u.display_name,
            role=m.role,
            created_at=m.created_at,
        )
        for m, u in rows
    ]


@router.patch(
    "/organizations/{organization_id}/members/{user_id}",
    response_model=MemberOut,
    operation_id="update_member",
)
def update_member(
    organization_id: uuid.UUID,
    user_id: uuid.UUID,
    payload: MemberRoleIn,
    principal: Principal = Depends(require("members:manage")),
    db: Session = Depends(get_db),
):
    _org_permission(db, principal, organization_id, "members:manage")
    row = db.get(Membership, (organization_id, user_id))
    if not row:
        raise ApiError(404, "not_found", "Member not found.")
    if row.role == "owner" and payload.role != "owner":
        owners = db.scalars(
            select(Membership)
            .where(Membership.organization_id == organization_id, Membership.role == "owner")
            .with_for_update()
        )
        if len(owners.all()) <= 1:
            raise ApiError(409, "last_owner", "The last organization owner cannot be demoted.")
    row.role = payload.role
    user = db.get(User, user_id)
    if user is None:
        raise ApiError(404, "not_found", "Member not found.")
    record_audit(
        db,
        organization_id=organization_id,
        actor_user_id=_session_user(principal).id,
        action="membership.role_changed",
        target_type="membership",
        target_id=str(user_id),
        metadata={"role": payload.role},
    )
    db.commit()
    return MemberOut(
        user_id=user.id,
        email=user.email,
        display_name=user.display_name,
        role=row.role,
        created_at=row.created_at,
    )


@router.delete(
    "/organizations/{organization_id}/members/{user_id}",
    response_model=OkOut,
    operation_id="remove_member",
)
def remove_member(
    organization_id: uuid.UUID,
    user_id: uuid.UUID,
    principal: Principal = Depends(require("members:manage")),
    db: Session = Depends(get_db),
):
    _org_permission(db, principal, organization_id, "members:manage")
    row = db.get(Membership, (organization_id, user_id))
    if not row:
        raise ApiError(404, "not_found", "Member not found.")
    if row.role == "owner":
        owners = db.scalars(
            select(Membership)
            .where(Membership.organization_id == organization_id, Membership.role == "owner")
            .with_for_update()
        )
        if len(owners.all()) <= 1:
            raise ApiError(409, "last_owner", "The last organization owner cannot be removed.")
    db.delete(row)
    record_audit(
        db,
        organization_id=organization_id,
        actor_user_id=_session_user(principal).id,
        action="membership.removed",
        target_type="membership",
        target_id=str(user_id),
    )
    db.commit()
    return {"ok": True}


@router.get("/projects", response_model=list[ProjectIdentityOut], operation_id="list_projects")
def list_projects(
    principal: Principal = Depends(require("project:read")),
    db: Session = Depends(get_db),
):
    if principal.kind == "key":
        rows = db.scalars(select(Project).where(Project.id == principal.project_id)).all()
    else:
        rows = db.scalars(
            select(Project)
            .join(Membership, Membership.organization_id == Project.organization_id)
            .where(Membership.user_id == _session_user(principal).id)
            .order_by(Project.created_at)
        ).all()
        if principal.session is not None and principal.session.is_demo:
            rows = [project for project in rows if project.is_demo]
    return [
        ProjectIdentityOut(
            id=p.id,
            organization_id=p.organization_id,
            name=p.name,
            is_demo=p.is_demo,
            created_at=p.created_at,
        )
        for p in rows
    ]


@router.post("/projects", response_model=ProjectIdentityOut, operation_id="create_project")
def create_project(
    payload: ProjectIn,
    principal: Principal = Depends(require("projects:manage")),
    db: Session = Depends(get_db),
):
    _org_permission(db, principal, payload.organization_id, "projects:manage")
    project = Project(name=payload.name, organization_id=payload.organization_id)
    db.add(project)
    db.flush()
    record_audit(
        db,
        organization_id=payload.organization_id,
        project_id=project.id,
        actor_user_id=_session_user(principal).id,
        action="project.created",
        target_type="project",
        target_id=str(project.id),
    )
    db.commit()
    return ProjectIdentityOut(
        id=project.id,
        organization_id=project.organization_id,
        name=project.name,
        is_demo=project.is_demo,
        created_at=project.created_at,
    )


@router.get(
    "/projects/{project_id}/keys", response_model=list[KeyOut], operation_id="list_project_keys"
)
def list_keys(
    project_id: uuid.UUID,
    principal: Principal = Depends(require("keys:manage")),
    db: Session = Depends(get_db),
):
    project = db.get(Project, project_id)
    if not project:
        raise ApiError(404, "not_found", "Project not found.")
    _org_permission(db, principal, project.organization_id, "keys:manage")
    return db.scalars(
        select(ApiKey).where(ApiKey.project_id == project_id).order_by(ApiKey.created_at)
    ).all()


@router.post(
    "/projects/{project_id}/keys", response_model=KeyCreated, operation_id="create_project_key"
)
def create_key(
    project_id: uuid.UUID,
    payload: KeyCreateIn,
    principal: Principal = Depends(require("keys:manage")),
    db: Session = Depends(get_db),
):
    project = db.get(Project, project_id)
    if not project:
        raise ApiError(404, "not_found", "Project not found.")
    _org_permission(db, principal, project.organization_id, "keys:manage")
    raw, secret_digest = issue_key()
    item = ApiKey(
        project_id=project_id,
        name=payload.name,
        scopes=payload.scopes,
        key_digest=secret_digest,
        created_by=_session_user(principal).id,
    )
    db.add(item)
    record_audit(
        db,
        organization_id=project.organization_id,
        project_id=project_id,
        actor_user_id=_session_user(principal).id,
        action="key.created",
        target_type="api_key",
        target_id=str(item.id),
        metadata={"name": payload.name, "scopes": payload.scopes, "key": raw},
    )
    db.flush()
    db.commit()
    return KeyCreated(
        id=item.id,
        project_id=item.project_id,
        name=item.name,
        scopes=item.scopes,
        created_at=item.created_at,
        revoked_at=item.revoked_at,
        created_by=item.created_by,
        key=raw,
    )


@router.post(
    "/projects/{project_id}/keys/{key_id}/rotate",
    response_model=KeyCreated,
    operation_id="rotate_project_key",
)
def rotate_key(
    project_id: uuid.UUID,
    key_id: uuid.UUID,
    principal: Principal = Depends(require("keys:manage")),
    db: Session = Depends(get_db),
):
    project = db.get(Project, project_id)
    old = db.get(ApiKey, key_id)
    if not project or not old or old.project_id != project_id:
        raise ApiError(404, "not_found", "Project key not found.")
    _org_permission(db, principal, project.organization_id, "keys:manage")
    if old.revoked_at:
        raise ApiError(409, "key_revoked", "This key is already revoked.")
    raw, secret_digest = issue_key()
    old.revoked_at = datetime.now(UTC)
    new = ApiKey(
        project_id=project_id,
        name=old.name,
        scopes=old.scopes,
        key_digest=secret_digest,
        created_by=_session_user(principal).id,
        rotated_from_id=old.id,
    )
    db.add(new)
    record_audit(
        db,
        organization_id=project.organization_id,
        project_id=project_id,
        actor_user_id=_session_user(principal).id,
        action="key.rotated",
        target_type="api_key",
        target_id=str(old.id),
        metadata={"name": old.name, "scopes": old.scopes, "key": raw},
    )
    db.commit()
    return KeyCreated(
        id=new.id,
        project_id=new.project_id,
        name=new.name,
        scopes=new.scopes,
        created_at=new.created_at,
        revoked_at=None,
        created_by=new.created_by,
        key=raw,
    )


@router.delete(
    "/projects/{project_id}/keys/{key_id}",
    response_model=OkOut,
    operation_id="revoke_project_key",
)
def revoke_key(
    project_id: uuid.UUID,
    key_id: uuid.UUID,
    principal: Principal = Depends(require("keys:manage")),
    db: Session = Depends(get_db),
):
    project = db.get(Project, project_id)
    item = db.get(ApiKey, key_id)
    if not project or not item or item.project_id != project_id:
        raise ApiError(404, "not_found", "Project key not found.")
    _org_permission(db, principal, project.organization_id, "keys:manage")
    item.revoked_at = datetime.now(UTC)
    record_audit(
        db,
        organization_id=project.organization_id,
        project_id=project_id,
        actor_user_id=_session_user(principal).id,
        action="key.revoked",
        target_type="api_key",
        target_id=str(item.id),
    )
    db.commit()
    return {"ok": True}


@router.get("/audit", response_model=AuditList, operation_id="list_audit")
def audit(
    organization_id: uuid.UUID,
    project_id: uuid.UUID | None = None,
    limit: int = Query(50, ge=1, le=100),
    cursor: str | None = None,
    principal: Principal = Depends(require("audit:read")),
    db: Session = Depends(get_db),
):
    _org_permission(db, principal, organization_id, "audit:read")
    query = select(AuditEvent).where(AuditEvent.organization_id == organization_id)
    if project_id:
        query = query.where(AuditEvent.project_id == project_id)
    if cursor:
        try:
            cursor_id = uuid.UUID(cursor)
        except ValueError:
            raise ApiError(400, "invalid_cursor", "Audit cursor is invalid.") from None
        anchor = db.scalar(
            select(AuditEvent.created_at).where(
                AuditEvent.id == cursor_id, AuditEvent.organization_id == organization_id
            )
        )
        if anchor is None:
            raise ApiError(400, "invalid_cursor", "Audit cursor is invalid.")
        query = query.where(
            (AuditEvent.created_at < anchor)
            | ((AuditEvent.created_at == anchor) & (AuditEvent.id < cursor_id))
        )
    rows = db.scalars(
        query.order_by(AuditEvent.created_at.desc(), AuditEvent.id.desc()).limit(limit + 1)
    ).all()
    more = len(rows) > limit
    rows = rows[:limit]
    return AuditList(
        items=[
            AuditOut(
                id=x.id,
                organization_id=x.organization_id,
                project_id=x.project_id,
                actor_user_id=x.actor_user_id,
                actor_key_id=x.actor_key_id,
                action=x.action,
                target_type=x.target_type,
                target_id=x.target_id,
                metadata=x.metadata_json,
                created_at=x.created_at,
            )
            for x in rows
        ],
        next_cursor=str(rows[-1].id) if more and rows else None,
    )


@router.post(
    "/organizations/{organization_id}/invitations",
    response_model=InvitationCreated,
    operation_id="create_invitation",
)
def create_invitation(
    organization_id: uuid.UUID,
    payload: InvitationIn,
    principal: Principal = Depends(require("members:manage")),
    db: Session = Depends(get_db),
):
    _org_permission(db, principal, organization_id, "members:manage")
    raw = secrets.token_urlsafe(32)
    now = datetime.now(UTC)
    item = Invitation(
        organization_id=organization_id,
        role=payload.role,
        token_digest=digest(raw),
        created_by=_session_user(principal).id,
        expires_at=now + timedelta(hours=payload.expires_in_hours),
    )
    db.add(item)
    record_audit(
        db,
        organization_id=organization_id,
        actor_user_id=_session_user(principal).id,
        action="invitation.created",
        target_type="invitation",
        target_id=str(item.id),
        metadata={"role": payload.role, "token": raw},
    )
    db.flush()
    db.commit()
    return InvitationCreated(
        id=item.id,
        organization_id=organization_id,
        role=item.role,
        created_at=item.created_at,
        expires_at=item.expires_at,
        state="pending",
        invite_path=f"/invite/{raw}",
    )


def _invitation_state(item: Invitation) -> str:
    if item.revoked_at:
        return "revoked"
    if item.accepted_at:
        return "accepted"
    if item.expires_at <= datetime.now(UTC):
        return "expired"
    return "pending"


@router.get(
    "/organizations/{organization_id}/invitations",
    response_model=list[InvitationOut],
    operation_id="list_invitations",
)
def list_invitations(
    organization_id: uuid.UUID,
    principal: Principal = Depends(require("members:manage")),
    db: Session = Depends(get_db),
):
    _org_permission(db, principal, organization_id, "members:manage")
    return [
        InvitationOut(
            id=x.id,
            organization_id=x.organization_id,
            role=x.role,
            created_at=x.created_at,
            expires_at=x.expires_at,
            state=_invitation_state(x),
        )
        for x in db.scalars(
            select(Invitation)
            .where(Invitation.organization_id == organization_id)
            .order_by(Invitation.created_at.desc())
        )
    ]


@router.delete(
    "/organizations/{organization_id}/invitations/{invitation_id}",
    response_model=OkOut,
    operation_id="revoke_invitation",
)
def revoke_invitation(
    organization_id: uuid.UUID,
    invitation_id: uuid.UUID,
    principal: Principal = Depends(require("members:manage")),
    db: Session = Depends(get_db),
):
    _org_permission(db, principal, organization_id, "members:manage")
    item = db.get(Invitation, invitation_id)
    if not item or item.organization_id != organization_id:
        raise ApiError(404, "not_found", "Invitation not found.")
    item.revoked_at = datetime.now(UTC)
    record_audit(
        db,
        organization_id=organization_id,
        actor_user_id=_session_user(principal).id,
        action="invitation.revoked",
        target_type="invitation",
        target_id=str(item.id),
    )
    db.commit()
    return {"ok": True}


@router.get(
    "/invitations/{token}",
    response_model=InvitationLookupOut,
    operation_id="lookup_invitation",
)
def lookup_invitation(token: str, db: Session = Depends(get_db)):
    item = db.scalar(select(Invitation).where(Invitation.token_digest == digest(token)))
    if not item:
        raise ApiError(410, "invitation_unavailable", "This invitation is no longer available.")
    org = db.get(Organization, item.organization_id)
    if org is None:
        raise ApiError(410, "invitation_unavailable", "This invitation is no longer available.")
    return {
        "organization_name": org.name,
        "role": item.role,
        "expires_at": item.expires_at,
        "state": _invitation_state(item),
    }


@router.post("/invitations/{token}/accept", operation_id="accept_invitation")
def accept_invitation(
    token: str,
    request: Request,
    response: Response,
    payload: InvitationAcceptIn | None = None,
    principal: Principal | None = Depends(optional_principal),
    db: Session = Depends(get_db),
):
    # resolve_principal is optional only for new-user acceptance.
    if principal is not None and principal.kind == "session":
        origin = request.headers.get("Origin")
        if origin and origin not in request.app.state.settings.origin_set:
            raise ApiError(403, "origin_not_allowed", "Request origin is not allowed.")
        csrf = request.headers.get("X-CSRF-Token")
        if not csrf or digest(csrf) != _session_row(principal).csrf_digest:
            raise ApiError(403, "csrf_failed", "A valid CSRF token is required.")
        user = _session_user(principal)
    else:
        payload = payload or InvitationAcceptIn()
        if not payload.email or not payload.password or not payload.display_name:
            raise ApiError(422, "invalid_request", "New account details are required.")
        email = payload.email.strip().lower()
        existing_user = db.scalar(select(User).where(User.email == email))
        if existing_user is None:
            user = User(
                email=email,
                password_hash=hasher.hash(payload.password),
                display_name=payload.display_name.strip(),
            )
            db.add(user)
            db.flush()
        elif not principal:
            # Existing accounts must authenticate before joining an organization.
            raise ApiError(401, "unauthorized", "Sign in before accepting this invitation.")
        else:
            user = existing_user
    now = datetime.now(UTC)
    item = db.scalar(
        update(Invitation)
        .where(
            Invitation.token_digest == digest(token),
            Invitation.accepted_at.is_(None),
            Invitation.revoked_at.is_(None),
            Invitation.expires_at > now,
        )
        .values(accepted_at=now, accepted_by=user.id)
        .returning(Invitation)
    )
    if item is None:
        db.rollback()
        raise ApiError(410, "invitation_unavailable", "This invitation is no longer available.")
    db.execute(
        text(
            "INSERT INTO memberships (organization_id,user_id,role) "
            "VALUES (:org,:user,:role) "
            "ON CONFLICT (organization_id,user_id) DO NOTHING"
        ),
        {"org": item.organization_id, "user": user.id, "role": item.role},
    )
    record_audit(
        db,
        organization_id=item.organization_id,
        actor_user_id=user.id,
        action="membership.added",
        target_type="membership",
        target_id=str(user.id),
        metadata={"role": item.role},
    )
    record_audit(
        db,
        organization_id=item.organization_id,
        actor_user_id=user.id,
        action="invitation.accepted",
        target_type="invitation",
        target_id=str(item.id),
    )
    db.commit()
    if principal is None:
        return _login(db, user, request, response)
    return {"ok": True, "organization_id": item.organization_id}
