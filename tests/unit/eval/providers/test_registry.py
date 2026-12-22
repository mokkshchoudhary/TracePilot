"""Offline tests for provider selection and secret reference handling."""

import pytest

from tracepilot_eval.providers.errors import ProviderDisabled
from tracepilot_eval.providers.mock import MockProvider
from tracepilot_eval.providers.ollama import OllamaProvider
from tracepilot_eval.providers.openai_compatible import OpenAICompatibleProvider
from tracepilot_eval.providers.registry import describe, get_provider


@pytest.mark.parametrize("name", ["openai_compatible", "ollama"])
def test_live_providers_are_disabled_by_default(name):
    with pytest.raises(ProviderDisabled):
        get_provider(name, {}, {})
    assert describe(name, {}) == {
        "name": name,
        "live": True,
        "enabled": False,
        "requires_secret": name == "openai_compatible",
    }


def test_mock_registry_and_description_are_enabled_without_live_opt_in():
    assert isinstance(get_provider("mock", {}, {}), MockProvider)
    assert describe("mock", {}) == {
        "name": "mock",
        "live": False,
        "enabled": True,
        "requires_secret": False,
    }


def test_openai_secret_reference_is_resolved_from_env_at_call_time():
    env = {"TRACEPILOT_ENABLE_LIVE_PROVIDERS": "true", "OPENAI_API_KEY": "first"}
    provider = get_provider(
        "openai_compatible",
        {"base_url": "http://127.0.0.1:1", "api_key_env": "OPENAI_API_KEY"},
        env,
    )
    assert isinstance(provider, OpenAICompatibleProvider)
    env["OPENAI_API_KEY"] = "rotated"
    assert provider.api_key() == "rotated"
    assert "first" not in repr(provider) and "rotated" not in repr(provider)


def test_literal_api_key_is_rejected_even_when_live_providers_enabled():
    with pytest.raises(ValueError, match="api_key_env"):
        get_provider(
            "openai_compatible",
            {"api_key": "do-not-store-this"},
            {"TRACEPILOT_ENABLE_LIVE_PROVIDERS": "true"},
        )


def test_enabled_live_provider_construction_and_description():
    env = {"TRACEPILOT_ENABLE_LIVE_PROVIDERS": "1"}
    provider = get_provider("ollama", {"base_url": "http://localhost:1234", "timeout": 2}, env)
    assert isinstance(provider, OllamaProvider)
    assert provider.base_url == "http://localhost:1234" and provider.timeout == 2
    assert describe("ollama", env)["enabled"] is True
