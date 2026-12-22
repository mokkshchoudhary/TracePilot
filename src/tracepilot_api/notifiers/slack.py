"""Slack-compatible fixture adapter. Does not send network requests."""


def build_message(payload: dict) -> dict:
    return {
        "text": (
            f"TracePilot {payload['event']}: {payload['rule_name']} "
            f"({payload['metric']}) = {payload['value']}"
        )
    }
