"""Versioned prompt lookup with a bounded, stale-on-outage cache."""

from __future__ import annotations

import re
import time
from collections import OrderedDict
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

import httpx


class PromptUnavailable(RuntimeError):
    """The prompt could not be fetched and no matching cached copy exists."""


class PromptNotFound(PromptUnavailable):
    """The requested prompt reference does not exist."""


class MissingPromptVariables(ValueError):
    """A render call omitted one or more declared prompt variables."""

    def __init__(self, names: list[str]):
        self.names = tuple(names)
        super().__init__("missing prompt variables: " + ", ".join(names))


@dataclass(frozen=True)
class Prompt:
    name: str
    version: int
    version_id: str
    label: str | None
    text: str
    variables: tuple[str, ...]
    ref: str
    stale: bool = False

    def render(self, **values: Any) -> str:
        missing = [name for name in self.variables if name not in values]
        if missing:
            raise MissingPromptVariables(missing)
        return re.sub(
            r"\{\{\s*([A-Za-z_][A-Za-z0-9_]*)\s*\}\}",
            lambda match: str(values[match.group(1)]),
            self.text,
        )


class PromptClient:
    def __init__(
        self,
        client: Any,
        *,
        ttl: float = 60.0,
        max_entries: int = 100,
        clock: Callable[[], float] = time.monotonic,
    ):
        if ttl < 0 or max_entries < 1:
            raise ValueError("ttl must be nonnegative and max_entries at least one")
        self.client, self.ttl, self.max_entries, self.clock = client, ttl, max_entries, clock
        self._cache: OrderedDict[tuple[str, str | None, int | None], tuple[float, Prompt]] = (
            OrderedDict()
        )

    def get(
        self, name: str, label: str | None = "production", version: int | None = None
    ) -> Prompt:
        if not isinstance(name, str) or not name or (version is not None and version < 1):
            raise ValueError("name must be nonempty and version must be positive")
        key = (name, label, version)
        cached = self._cache.get(key)
        now = self.clock()
        if cached and now - cached[0] < self.ttl:
            self._cache.move_to_end(key)
            return cached[1]
        params = {"version": version} if version is not None else {"label": label}
        path = f"/v1/prompts/{name}/resolve"
        try:
            with httpx.Client(
                timeout=self.client.timeout, transport=self.client._transport
            ) as http:
                response = http.get(
                    self.client.api_url + path,
                    params=params,
                    headers={"Authorization": f"Bearer {self.client._api_key}"},
                )
            if response.status_code == 404:
                raise PromptNotFound("prompt not found")
            response.raise_for_status()
            data = response.json()
            prompt = Prompt(
                name=data["name"],
                version=int(data["version"]),
                version_id=data["version_id"],
                label=data.get("label"),
                text=data["text"],
                variables=tuple(data["variables"]),
                ref=data["ref"],
            )
        except PromptNotFound:
            self._cache.pop(key, None)
            raise
        except (httpx.HTTPError, KeyError, TypeError, ValueError) as exc:
            if cached and (
                isinstance(exc, httpx.HTTPStatusError) and exc.response.status_code < 500
            ):
                raise PromptUnavailable("prompt lookup failed") from None
            if cached:
                self._cache.move_to_end(key)
                return Prompt(**{**cached[1].__dict__, "stale": True})
            raise PromptUnavailable("prompt lookup failed") from None
        self._cache[key] = (now, prompt)
        self._cache.move_to_end(key)
        while len(self._cache) > self.max_entries:
            self._cache.popitem(last=False)
        return prompt
