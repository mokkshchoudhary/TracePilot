"""Email message builder with an injected sender boundary."""

from collections.abc import Callable
from email.message import EmailMessage


def send_notification(
    payload: dict, *, sender: Callable[[EmailMessage], None], recipient: str
) -> EmailMessage:
    message = EmailMessage()
    message["To"] = recipient
    message["Subject"] = f"TracePilot {payload['event']}: {payload['rule_name']}"
    message.set_content(
        f"{payload['metric']} value {payload['value']} (threshold {payload['threshold']})"
    )
    sender(message)
    return message
