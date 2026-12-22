import hashlib
import secrets
import uuid

from fastapi import Depends
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy import select
from sqlalchemy.orm import Session

from tracepilot_api.db import get_db
from tracepilot_api.errors import ApiError
from tracepilot_api.models import ApiKey

bearer = HTTPBearer(auto_error=False)


def issue_key() -> tuple[str, str]:
    raw = "tp_" + secrets.token_urlsafe(32)
    return raw, hashlib.sha256(raw.encode()).hexdigest()


def digest_key(raw: str) -> str:
    return hashlib.sha256(raw.encode()).hexdigest()


def require_project(
    credentials: HTTPAuthorizationCredentials | None = Depends(bearer),  # noqa: B008
    db: Session = Depends(get_db),  # noqa: B008
) -> uuid.UUID:
    if credentials is None or credentials.scheme.lower() != "bearer":
        raise ApiError(401, "unauthorized", "A valid project key is required.")
    item = db.scalar(
        select(ApiKey).where(
            ApiKey.key_digest == digest_key(credentials.credentials), ApiKey.revoked_at.is_(None)
        )
    )
    if item is None:
        raise ApiError(401, "unauthorized", "A valid project key is required.")
    return item.project_id
