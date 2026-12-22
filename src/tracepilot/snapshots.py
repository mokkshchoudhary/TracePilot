"""Explicit opt-in content snapshots for TracePilot.

Snapshots are never captured automatically. Call ``preview`` to inspect the
redacted payload, then call ``capture(..., confirm=True)`` only after a human or
caller policy has approved storing that content. Requests use a synchronous
HTTPX client, a bounded 16 KiB default payload limit, and the parent client's
timeout. Failures return ``SnapshotResult(ok=False, error=...)`` by default;
pass ``raise_errors=True`` to receive the original exception.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from typing import Any

import httpx


@dataclass(frozen=True)
class SnapshotResult:
    ok: bool
    data: dict[str, Any] | None = None
    error: str | None = None
    status_code: int | None = None


class SnapshotClient:
    """Explicit synchronous snapshot helper bound to a TracePilot client."""

    def __init__(self, client, *, max_bytes: int = 16384, raise_errors: bool = False):
        self.client = client
        self.max_bytes = min(65536, max(1, max_bytes))
        self.raise_errors = raise_errors

    def _post(self, path: str, payload: dict, raise_errors: bool | None = None) -> SnapshotResult:
        try:
            encoded = json.dumps(
                payload.get("content", {}), separators=(",", ":"), ensure_ascii=False
            ).encode()
            if len(encoded) > self.max_bytes:
                raise ValueError("Snapshot content exceeds the client size limit.")
            with httpx.Client(
                timeout=self.client.timeout, transport=self.client._transport
            ) as http:
                response = http.post(
                    self.client.api_url + path, json=payload, headers=self.client._headers()
                )
            try:
                data = response.json()
            except ValueError:
                data = {"error": {"code": "invalid_response"}}
            if response.is_error:
                error = (
                    data.get("error", {}).get("code", f"http_{response.status_code}")
                    if isinstance(data, dict)
                    else f"http_{response.status_code}"
                )
                result = SnapshotResult(False, data, str(error), response.status_code)
            else:
                result = SnapshotResult(True, data, status_code=response.status_code)
            return result
        except Exception as exc:
            if self.raise_errors if raise_errors is None else raise_errors:
                raise
            return SnapshotResult(False, error=type(exc).__name__)

    def preview(
        self, trace_id: str, content: dict[str, Any], *, raise_errors: bool | None = None
    ) -> SnapshotResult:
        return self._post(
            "/v1/trace-snapshots/preview", {"trace_id": trace_id, "content": content}, raise_errors
        )

    def capture(
        self,
        trace_id: str,
        content: dict[str, Any],
        *,
        confirm: bool = True,
        raise_errors: bool | None = None,
    ) -> SnapshotResult:
        if not confirm:
            return SnapshotResult(False, error="opt_in_required", status_code=422)
        return self._post(
            "/v1/trace-snapshots",
            {"trace_id": trace_id, "content": content, "opt_in": True},
            raise_errors,
        )
