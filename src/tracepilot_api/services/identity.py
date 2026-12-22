"""Identity persistence helpers and safe audit metadata handling."""

import hashlib
import re
import uuid

from sqlalchemy.orm import Session

from tracepilot_api.models import AuditEvent

_SENSITIVE = re.compile(
    r"(?:password|secret|token|digest|credential|authorization|cookie|key_material|(?:^|_)key(?:_|$))",
    re.I,
)


def redact_metadata(value):
    if isinstance(value, dict):
        return {
            str(key): redact_metadata(item)
            for key, item in value.items()
            if not _SENSITIVE.search(str(key))
        }
    if isinstance(value, list):
        return [redact_metadata(item) for item in value]
    if isinstance(value, tuple):
        return [redact_metadata(item) for item in value]
    if isinstance(value, str):
        # Audit details should be identifiers and labels, never arbitrary user input.
        return value[:256]
    if value is None or isinstance(value, (bool, int, float)):
        return value
    return str(value)[:256]


def record_audit(
    db: Session,
    *,
    organization_id: uuid.UUID,
    action: str,
    target_type: str,
    target_id: str,
    actor_user_id: uuid.UUID | None = None,
    actor_key_id: uuid.UUID | None = None,
    project_id: uuid.UUID | None = None,
    metadata: dict | None = None,
) -> AuditEvent:
    event = AuditEvent(
        organization_id=organization_id,
        project_id=project_id,
        actor_user_id=actor_user_id,
        actor_key_id=actor_key_id,
        action=action,
        target_type=target_type,
        target_id=str(target_id),
        metadata_json=redact_metadata(metadata or {}),
    )
    db.add(event)
    return event


def email_digest(email: str) -> str:
    return hashlib.sha256(email.strip().lower().encode()).hexdigest()
