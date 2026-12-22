"""Provider construction and live-provider opt-in policy."""

from __future__ import annotations

import os
from collections.abc import Mapping
from typing import Any

from tracepilot_eval.providers.errors import ProviderDisabled
from tracepilot_eval.providers.mock import MockProvider
from tracepilot_eval.providers.ollama import OllamaProvider
from tracepilot_eval.providers.openai_compatible import OpenAICompatibleProvider

LIVE_NAMES = {"openai_compatible", "ollama"}


def _enabled(env: Mapping[str, str]) -> bool:
    return env.get("TRACEPILOT_ENABLE_LIVE_PROVIDERS", "").strip().lower() in {
        "1",
        "true",
        "yes",
        "on",
    }


def describe(name: str, env: Mapping[str, str] | None = None) -> dict[str, Any]:
    if name not in {"mock", *LIVE_NAMES}:
        raise ValueError("unknown provider")
    current = env if env is not None else os.environ
    live = name in LIVE_NAMES
    return {
        "name": name,
        "live": live,
        "enabled": not live or _enabled(current),
        "requires_secret": name == "openai_compatible",
    }


def get_provider(
    name: str, config: Mapping[str, Any] | None = None, env: Mapping[str, str] | None = None
):
    config = config or {}
    current = env if env is not None else os.environ
    if "api_key" in config:
        raise ValueError("provider config must reference api_key_env, not contain api_key")
    if name == "mock":
        return MockProvider()
    if name not in LIVE_NAMES:
        raise ValueError("unknown provider")
    if not _enabled(current):
        raise ProviderDisabled()
    if name == "openai_compatible":
        key_name = config.get("api_key_env")
        if key_name is not None and (not isinstance(key_name, str) or not key_name.isidentifier()):
            raise ValueError("api_key_env must be an environment variable name")
        key_lookup = (lambda: current.get(key_name)) if key_name else None
        return OpenAICompatibleProvider(
            base_url=config.get("base_url", "https://api.openai.com/v1"),
            api_key=key_lookup,
            timeout=config.get("timeout", 30),
            default_headers=config.get("default_headers"),
        )
    return OllamaProvider(
        base_url=config.get("base_url", "http://127.0.0.1:11434"),
        timeout=config.get("timeout", 60),
    )
