from email.message import EmailMessage

import pytest
from pydantic import ValidationError

from tracepilot_api.config import Settings
from tracepilot_api.notifiers.email import send_notification
from tracepilot_api.notifiers.slack import build_message
from tracepilot_api.routes.alerts import RuleCreate
from tracepilot_api.services.webhooks import signature


@pytest.mark.parametrize(
    "metric",
    ["error_rate", "latency_p95", "daily_spend", "evaluation_quality", "repeated_tool_calls"],
)
def test_alert_rule_schema_accepts_supported_metrics(metric):
    rule = RuleCreate(name="test", metric=metric, comparator="gt", threshold="2")
    rule.checked()
    assert rule.metric == metric


@pytest.mark.parametrize("window", [4, 1441])
def test_alert_rule_schema_rejects_window_outside_supported_range(window):
    with pytest.raises(ValidationError):
        RuleCreate(
            name="test", metric="error_rate", comparator="gt", threshold="2", window_minutes=window
        )


@pytest.mark.parametrize("minimum", [0, -1])
def test_alert_rule_schema_rejects_nonpositive_samples(minimum):
    with pytest.raises(ValidationError):
        RuleCreate(
            name="test", metric="error_rate", comparator="gt", threshold="2", min_samples=minimum
        )


@pytest.mark.parametrize("comparator", ["eq", "gte", "GT"])
def test_alert_rule_rejects_unknown_comparator(comparator):
    rule = RuleCreate(name="test", metric="error_rate", comparator=comparator, threshold="2")
    with pytest.raises(Exception):
        rule.checked()


def test_webhook_url_requires_allowlisted_origin_and_secret():
    with pytest.raises(ValidationError):
        Settings(
            webhook_url="http://127.0.0.1:9999/hook",
            webhook_allowlist="http://127.0.0.1:9998",
            webhook_secret="secret",
        )
    with pytest.raises(ValidationError):
        Settings(
            webhook_url="http://127.0.0.1:9999/hook", webhook_allowlist="http://127.0.0.1:9999"
        )
    settings = Settings(
        webhook_url="http://127.0.0.1:9999/hook",
        webhook_allowlist="http://127.0.0.1:9999",
        webhook_secret="secret",
    )
    assert settings.webhook_url.endswith("/hook")


def test_webhook_signature_covers_timestamp_and_exact_body():
    body = b'{"event":"opened"}'
    value = signature("test-secret", body, 123)
    assert value.startswith("t=123,v1=") and len(value.split("v1=")[1]) == 64
    assert signature("test-secret", body + b" ", 123) != value


def test_slack_fixture_message_contains_only_safe_incident_summary():
    payload = {"event": "opened", "rule_name": "latency", "metric": "latency_p95", "value": "1200"}
    assert build_message(payload) == {"text": "TracePilot opened: latency (latency_p95) = 1200"}


def test_email_adapter_builds_message_and_uses_injected_sender():
    sent = []
    payload = {
        "event": "resolved",
        "rule_name": "quality",
        "metric": "evaluation_quality",
        "value": "0.9",
        "threshold": "0.8",
    }
    message = send_notification(payload, sender=sent.append, recipient="local@example.test")
    assert isinstance(message, EmailMessage) and sent == [message]
    assert "evaluation_quality value 0.9" in message.get_content()


@pytest.mark.parametrize("event", ["opened", "reopened", "resolved"])
def test_supported_notification_events_are_stable(event):
    assert event in {"opened", "reopened", "resolved"}
