"""Opt-in metadata-only helpers for common application operations."""

from __future__ import annotations

import asyncio
import functools
from collections.abc import Callable
from typing import Any


def _default_usage(result: Any) -> dict[str, Any]:
    """Read token counts from common response shapes without retaining content."""
    usage = result.get("usage") if isinstance(result, dict) else getattr(result, "usage", None)
    if usage is None and isinstance(result, dict):
        usage = result

    def read(*names: str) -> Any:
        for name in names:
            value = usage.get(name) if isinstance(usage, dict) else getattr(usage, name, None)
            if value is not None:
                return value
        return None

    return {
        "input_tokens": read("prompt_tokens", "input_tokens"),
        "output_tokens": read("completion_tokens", "output_tokens"),
    }


class _ModelCall:
    def __init__(
        self,
        client: Any,
        name: str,
        provider: str,
        model: str,
        prompt_version: str | None,
        usage_getter: Callable[[Any], Any] | None,
    ):
        self.client, self.name, self.provider = client, name, provider
        self.model, self.prompt_version = model, prompt_version
        self.usage_getter = usage_getter or _default_usage

    def __enter__(self):
        self._span_context = self.client.span(self.name, kind="llm")
        self._span = self._span_context.__enter__()
        return self._span

    def __exit__(self, *args):
        return self._span_context.__exit__(*args)

    def __call__(self, fn):
        @functools.wraps(fn)
        async def async_wrapped(*args, **kwargs):
            with self.client.span(self.name, kind="llm") as span:
                result = await fn(*args, **kwargs)
                self._record(span, result)
                return result

        @functools.wraps(fn)
        def wrapped(*args, **kwargs):
            with self.client.span(self.name, kind="llm") as span:
                result = fn(*args, **kwargs)
                self._record(span, result)
                return result

        return async_wrapped if asyncio.iscoroutinefunction(fn) else wrapped

    def _record(self, span, result):
        usage = self.usage_getter(result)
        usage = usage if isinstance(usage, dict) else {}
        kwargs = {"model": self.model}
        for key in ("input_tokens", "output_tokens"):
            if usage.get(key) is not None:
                kwargs[key] = usage[key]
        span.set_usage(**kwargs)
        if hasattr(span, "set_provider"):
            span.set_provider(self.provider)
        if self.prompt_version is not None and hasattr(span, "set_prompt_version"):
            span.set_prompt_version(self.prompt_version)


def instrument_model_call(
    client: Any,
    name: str = "model.call",
    *,
    provider: str,
    model: str,
    prompt_version: str | None = None,
    usage_getter: Callable[[Any], Any] | None = None,
) -> _ModelCall:
    """Instrument a model function or a `with` block; only usage metadata is recorded."""
    return _ModelCall(client, name, provider, model, prompt_version, usage_getter)


def _operation(client: Any, name: str, kind: str):
    def decorator(fn):
        return client.trace(name, kind=kind)(fn)

    return decorator


def instrument_retrieval(client: Any, name: str = "retrieval.search"):
    """Decorate a retrieval function; inputs and retrieved documents are never captured."""
    return _operation(client, name, "retrieval")


def instrument_tool(client: Any, name: str):
    """Decorate a tool function; arguments and results are never captured."""
    return _operation(client, name, "tool")
