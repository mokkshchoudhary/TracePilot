from datetime import datetime
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field


class StrictModel(BaseModel):
    model_config = ConfigDict(extra="forbid")


class SetupIn(StrictModel):
    email: str = Field(min_length=3, max_length=320)
    password: str = Field(min_length=12, max_length=256)
    display_name: str = Field(min_length=1, max_length=128)
    organization_name: str = Field(min_length=1, max_length=128)


class LoginIn(StrictModel):
    email: str = Field(min_length=3, max_length=320)
    password: str = Field(min_length=1, max_length=256)


class UserOut(BaseModel):
    id: UUID
    email: str
    display_name: str


class LoginOut(BaseModel):
    user: UserOut
    csrf_token: str


class AuthStatusOut(BaseModel):
    setup_required: bool
    user: UserOut | None
    demo_mode: bool = False


class OkOut(BaseModel):
    ok: bool


class InvitationLookupOut(BaseModel):
    organization_name: str
    role: str
    expires_at: datetime
    state: str


class MembershipOut(BaseModel):
    organization_id: UUID
    organization_name: str
    role: str


class MeOut(UserOut):
    memberships: list[MembershipOut]
    csrf_token: str


class OrganizationIn(StrictModel):
    name: str = Field(min_length=1, max_length=128)


class OrganizationOut(BaseModel):
    id: UUID
    name: str
    role: str
    created_at: datetime


class ProjectIn(StrictModel):
    organization_id: UUID
    name: str = Field(min_length=1, max_length=128)


class ProjectIdentityOut(BaseModel):
    id: UUID
    organization_id: UUID
    name: str
    is_demo: bool
    created_at: datetime


class MemberRoleIn(StrictModel):
    role: Literal["owner", "developer", "viewer"]


class MemberOut(BaseModel):
    user_id: UUID
    email: str
    display_name: str
    role: str
    created_at: datetime


class InvitationIn(StrictModel):
    role: Literal["owner", "developer", "viewer"]
    expires_in_hours: int = Field(default=72, ge=1, le=168)


class InvitationOut(BaseModel):
    id: UUID
    organization_id: UUID
    role: str
    created_at: datetime
    expires_at: datetime
    state: str


class InvitationCreated(InvitationOut):
    invite_path: str


class InvitationAcceptIn(StrictModel):
    email: str | None = Field(default=None, min_length=3, max_length=320)
    password: str | None = Field(default=None, min_length=12, max_length=256)
    display_name: str | None = Field(default=None, min_length=1, max_length=128)


class KeyCreateIn(StrictModel):
    name: str = Field(min_length=1, max_length=64)
    scopes: list[Literal["traces:write", "traces:read", "prompts:read", "evaluations:run"]] = Field(
        min_length=1
    )


class KeyOut(BaseModel):
    id: UUID
    project_id: UUID
    name: str | None
    scopes: list[str]
    created_at: datetime
    revoked_at: datetime | None
    created_by: UUID | None


class KeyCreated(KeyOut):
    key: str


class AuditOut(BaseModel):
    id: UUID
    organization_id: UUID
    project_id: UUID | None
    actor_user_id: UUID | None
    actor_key_id: UUID | None
    action: str
    target_type: str
    target_id: str
    metadata: dict
    created_at: datetime


class AuditList(BaseModel):
    items: list[AuditOut]
    next_cursor: str | None = None
