"""Allowlisted, signed, restart-safe webhook delivery."""

import hashlib
import hmac
import json
import random
import urllib.error
import urllib.request
from datetime import datetime, timedelta

from sqlalchemy import select
from sqlalchemy.orm import Session

from tracepilot_api.config import Settings
from tracepilot_api.models import AlertRule, Incident, Notification


def incident_payload(db: Session, notification: Notification) -> dict:
    incident = db.get(Incident, notification.incident_id)
    rule = db.get(AlertRule, incident.rule_id) if incident else None
    if not incident or not rule:
        raise ValueError("notification incident is unavailable")
    return {
        "incident_id": str(incident.id),
        "rule_name": rule.name,
        "metric": rule.metric,
        "value": str(incident.last_value) if incident.last_value is not None else None,
        "threshold": str(rule.threshold),
        "status": incident.status,
        "project_id": str(incident.project_id),
        "event": notification.event,
        "opened_at": incident.opened_at.isoformat(),
        "resolved_at": incident.resolved_at.isoformat() if incident.resolved_at else None,
    }


def signature(secret: str, body: bytes, timestamp: int) -> str:
    digest = hmac.new(
        secret.encode(), str(timestamp).encode() + b"." + body, hashlib.sha256
    ).hexdigest()
    return f"t={timestamp},v1={digest}"


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def deliver_pending(db: Session, settings: Settings, now: datetime) -> int:
    if not settings.webhook_url:
        return 0
    pending = db.scalars(
        select(Notification)
        .where(
            Notification.kind == "webhook",
            Notification.delivery_state == "pending",
            Notification.next_attempt_at <= now,
        )
        .order_by(Notification.created_at)
        .limit(100)
        .with_for_update(skip_locked=True)
    ).all()
    for item in pending:
        # Re-check origin at send time too: configuration changes cannot widen the destination.
        from urllib.parse import urlsplit

        parts = urlsplit(settings.webhook_url)
        origin = f"{parts.scheme}://{parts.netloc}"
        allowlist = {
            x.strip().rstrip("/") for x in settings.webhook_allowlist.split(",") if x.strip()
        }
        item.attempts += 1
        if origin not in allowlist:
            item.delivery_state = "failed"
            item.next_attempt_at = None
            continue
        body = json.dumps(
            incident_payload(db, item), separators=(",", ":"), sort_keys=True
        ).encode()
        timestamp = int(now.timestamp())
        request = urllib.request.Request(  # noqa: S310 - origin was checked against explicit allowlist
            settings.webhook_url,
            data=body,
            method="POST",
            headers={
                "Content-Type": "application/json",
                "X-TracePilot-Signature": signature(settings.webhook_secret or "", body, timestamp),
                "X-TracePilot-Event": item.event,
            },
        )
        try:
            opener = urllib.request.build_opener(_NoRedirect)
            with opener.open(request, timeout=5) as response:  # noqa: S310 - allowlisted origin
                item.last_status_code = response.status
                if 200 <= response.status < 300:
                    item.delivery_state = "delivered"
                    item.next_attempt_at = None
                    continue
        except urllib.error.HTTPError as exc:
            item.last_status_code = exc.code
        except (urllib.error.URLError, TimeoutError, OSError):
            item.last_status_code = None
        if item.attempts >= 5:
            item.delivery_state = "failed"
            item.next_attempt_at = None
        else:
            item.next_attempt_at = now + timedelta(
                seconds=min(3600, 2**item.attempts) + random.SystemRandom().uniform(0, 1)
            )
    return len(pending)
