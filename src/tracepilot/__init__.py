"""TracePilot's metadata-only tracing SDK."""

from __future__ import annotations

import asyncio
import atexit
import contextvars
import functools
import json
import queue
import random
import re
import secrets
import threading
import time
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from email.utils import parsedate_to_datetime
from typing import Any, Literal, TypeVar

import httpx

__version__ = "0.1.0"
_NAME = re.compile(r"^[A-Za-z0-9_.:/-]{1,128}$")
_ERROR = re.compile(r"^[A-Za-z_][A-Za-z0-9_.]{0,63}$")
_PROVIDER = re.compile(r"^[a-z0-9][a-z0-9_.-]{0,63}$")
_PROMPT_VERSION = re.compile(r"^[A-Za-z0-9_.:@/-]{1,128}$")
_SERVICE = re.compile(r"^[A-Za-z0-9_.:/-]{1,64}$")
_KINDS = frozenset({"internal", "tool", "retrieval", "llm"})
_MAX_SPANS = 100
_current: contextvars.ContextVar[tuple[TracePilot, _TraceState, Span] | None] = (
    contextvars.ContextVar("tracepilot_current", default=None)
)
F = TypeVar("F", bound=Callable[..., Any])


def _now() -> datetime:
    return datetime.now(UTC)


def _iso(value: datetime) -> str:
    return value.isoformat(timespec="microseconds").replace("+00:00", "Z")


def _identifier(size: int) -> str:
    value = secrets.token_hex(size)
    return value if set(value) != {"0"} else "0" * (size * 2 - 1) + "1"


class _TraceState:
    def __init__(self, trace_id: str, environment: str, service: str | None):
        self.trace_id, self.environment, self.service = trace_id, environment, service
        self.spans: list[dict[str, Any]] = []
        self.lock = threading.Lock()


class Span:
    """A metadata-only span. Application values are never captured."""

    def __init__(
        self, client: TracePilot, state: _TraceState, name: str, kind: str, parent: str | None
    ):
        self._client, self._state = client, state
        self.name, self.kind, self.parent_span_id = name, kind, parent
        self.trace_id, self.span_id = state.trace_id, _identifier(8)
        self.started_at = _now()
        self._started_ns = time.perf_counter_ns()
        self.status = "ok"
        self.model: str | None = None
        self.input_tokens: int | None = None
        self.output_tokens: int | None = None
        self.error_type: str | None = None
        self.provider: str | None = None
        self.prompt_version: str | None = None
        self.cached_input_tokens: int | None = None
        self._token: contextvars.Token | None = None

    def set_usage(
        self,
        model: str | None = None,
        input_tokens: int | None = None,
        output_tokens: int | None = None,
        *,
        provider: str | None = None,
        cached_input_tokens: int | None = None,
    ) -> None:
        if model is not None:
            self.model = re.sub(r"[^A-Za-z0-9_.:/-]", "_", str(model))[:128] or "unknown"
        if provider is not None:
            candidate = re.sub(r"[^a-z0-9_.-]", "_", str(provider).lower())[:64]
            if not _PROVIDER.fullmatch(candidate):
                self._client._increment("invalid_fields")
                self.provider = None
            else:
                self.provider = candidate
        for field, value in (("input_tokens", input_tokens), ("output_tokens", output_tokens)):
            if value is not None:
                if isinstance(value, bool) or not isinstance(value, int) or value < 0:
                    self._client._increment("invalid_fields")
                    setattr(self, field, None)
                    continue
                if value > 10_000_000:
                    self._client._increment("invalid_fields")
                    setattr(self, field, None)
                    continue
                setattr(self, field, value)
        if (
            cached_input_tokens is None
            and self.cached_input_tokens is not None
            and (self.input_tokens is None or self.cached_input_tokens > self.input_tokens)
        ):
            self.cached_input_tokens = None
            self._client._increment("invalid_fields")
        if cached_input_tokens is not None:
            if (
                isinstance(cached_input_tokens, bool)
                or not isinstance(cached_input_tokens, int)
                or not 0 <= cached_input_tokens <= 10_000_000
                or self.input_tokens is None
                or cached_input_tokens > self.input_tokens
            ):
                self._client._increment("invalid_fields")
                self.cached_input_tokens = None
            else:
                self.cached_input_tokens = cached_input_tokens

    def set_prompt_version(self, value: str) -> None:
        candidate = re.sub(r"[^A-Za-z0-9_.:@/-]", "_", str(value))[:128]
        if not _PROMPT_VERSION.fullmatch(candidate):
            self._client._increment("invalid_fields")
            self.prompt_version = None
        else:
            self.prompt_version = candidate

    def set_error_type(self, name: str) -> None:
        self.error_type = name if _ERROR.fullmatch(name) else "Error"

    def set_status(self, status: str) -> None:
        if status not in ("ok", "error"):
            raise ValueError("status must be 'ok' or 'error'")
        self.status = status

    def __enter__(self) -> Span:
        self._token = _current.set((self._client, self._state, self))
        return self

    def __exit__(
        self, exc_type: type[BaseException] | None, exc: BaseException | None, tb: object
    ) -> Literal[False]:
        if exc is not None:
            self.status = "error"
            self.set_error_type(type(exc).__name__)
        self._finish()
        if self._token is not None:
            _current.reset(self._token)
        return False

    async def __aenter__(self) -> Span:
        return self.__enter__()

    async def __aexit__(
        self, exc_type: type[BaseException] | None, exc: BaseException | None, tb: object
    ) -> Literal[False]:
        return self.__exit__(exc_type, exc, tb)

    def _finish(self) -> None:
        duration = max(0, time.perf_counter_ns() - self._started_ns)
        end = self.started_at + timedelta(microseconds=duration / 1000)
        item: dict[str, Any] = {
            "span_id": self.span_id,
            "parent_span_id": self.parent_span_id,
            "name": self.name,
            "kind": self.kind,
            "started_at": _iso(self.started_at),
            "ended_at": _iso(end),
            "status": self.status,
        }
        for key in (
            "model",
            "input_tokens",
            "output_tokens",
            "error_type",
            "provider",
            "prompt_version",
            "cached_input_tokens",
        ):
            value = getattr(self, key)
            if value is not None:
                item[key] = value
        with self._state.lock:
            # The root always fits: children may use at most _MAX_SPANS - 1 slots.
            limit = _MAX_SPANS if self.parent_span_id is None else _MAX_SPANS - 1
            if len(self._state.spans) < limit:
                self._state.spans.append(item)
            else:
                self._client._increment("dropped_spans")
        if self.parent_span_id is None:
            self._client._complete_root(self._state)


class TracePilot:
    """Bounded best-effort exporter. Only static span metadata is transmitted."""

    def __init__(
        self,
        api_url: str,
        api_key: str,
        *,
        environment: str = "development",
        timeout: float = 5.0,
        max_queue: int = 1000,
        enabled: bool = True,
        service: str | None = None,
        transport: httpx.BaseTransport | None = None,
        batch_max_traces: int = 50,
        batch_max_bytes: int = 512 * 1024,
        batch_max_delay: float = 1.0,
        retry_max_attempts: int = 3,
        retry_base_delay: float = 0.2,
        retry_max_delay: float = 5.0,
        sample_rate: float = 1.0,
        always_sample_errors: bool = True,
        _sleep: Callable[[float], None] = time.sleep,
        _clock: Callable[[], float] = time.monotonic,
        _random: Callable[[], float] = random.random,
    ):
        self.api_url, self._api_key = api_url.rstrip("/"), api_key
        self._invalid_service = service is not None and (
            not isinstance(service, str) or _SERVICE.fullmatch(service) is None
        )
        self.service = service if service is None or not self._invalid_service else None
        self.environment, self.timeout, self.enabled = environment, timeout, enabled
        if not 0.0 <= sample_rate <= 1.0:
            raise ValueError("sample_rate must be between 0 and 1")
        self.batch_max_traces = max(1, min(50, batch_max_traces))
        self.batch_max_bytes = max(1, min(1024 * 1024, batch_max_bytes))
        self.batch_max_delay = max(0.0, batch_max_delay)
        self.retry_max_attempts = max(1, retry_max_attempts)
        self.retry_base_delay, self.retry_max_delay = (
            max(0.0, retry_base_delay),
            max(0.0, retry_max_delay),
        )
        self.sample_rate, self.always_sample_errors = sample_rate, always_sample_errors
        self._sleep, self._clock, self._random = _sleep, _clock, _random
        self._queue: queue.Queue[dict[str, Any] | None] = queue.Queue(maxsize=max(1, max_queue))
        self._lock = threading.Lock()
        self._stats: dict[str, Any] = {
            "enqueued": 0,
            "sent": 0,
            "dropped_queue_full": 0,
            "dropped_export_error": 0,
            "dropped_spans": 0,
            "invalid_names": 0,
            "invalid_fields": 0,
            "batches_sent": 0,
            "retries": 0,
            "dropped_rejected": 0,
            "dropped_auth": 0,
            "sampled_out": 0,
            "last_error": None,
        }
        if self._invalid_service:
            self._stats["invalid_fields"] += 1
        self._transport = transport
        self._closed = False
        self._flush_requested = threading.Event()
        self._batch_endpoint_missing = False
        self._pending_payload: dict[str, Any] | None = None
        self._worker = threading.Thread(
            target=self._send_loop, name="tracepilot-exporter", daemon=True
        )
        self._worker.start()
        atexit.register(self.flush, 1.0)
        self._prompts: Any = None

    @property
    def prompts(self):
        """Lazily created prompt resolver; prompt contents are fetched on demand."""
        if self._prompts is None:
            from tracepilot.prompts import PromptClient

            self._prompts = PromptClient(self)
        return self._prompts

    @classmethod
    def from_env(cls) -> TracePilot:
        import os

        key = os.environ.get("TRACEPILOT_API_KEY")
        if not key:
            raise ValueError("TRACEPILOT_API_KEY is required to send traces")
        return cls(
            os.environ.get("TRACEPILOT_API_URL", "http://127.0.0.1:8000"),
            key,
            environment=os.environ.get("TRACEPILOT_ENVIRONMENT", "development"),
            service=os.environ.get("TRACEPILOT_SERVICE"),
            sample_rate=float(os.environ.get("TRACEPILOT_SAMPLE_RATE", "1.0")),
            batch_max_delay=float(os.environ.get("TRACEPILOT_BATCH_MAX_DELAY", "1.0")),
        )

    def __repr__(self) -> str:
        return f"TracePilot(api_url={self.api_url!r}, environment={self.environment!r})"

    def _increment(self, key: str, amount: int = 1) -> None:
        with self._lock:
            self._stats[key] += amount

    def stats(self) -> dict[str, Any]:
        with self._lock:
            return dict(self._stats)

    def current_trace_id(self) -> str | None:
        active = _current.get()
        return active[1].trace_id if active and active[0] is self else None

    def _safe_name(self, name: str, *, strict: bool) -> str:
        if not isinstance(name, str) or not _NAME.fullmatch(name):
            if strict:
                raise ValueError("span name must match ^[A-Za-z0-9_.:/-]{1,128}$")
            safe = re.sub(r"[^A-Za-z0-9_.:/-]", "_", str(name))[:128] or "span"
            self._increment("invalid_names")
            return safe
        return name

    def span(self, name: str, kind: str = "internal") -> Span:
        safe = self._safe_name(name, strict=False)
        if kind not in _KINDS:
            self._increment("invalid_names")
            kind = "internal"
        active = _current.get()
        if active and active[0] is self:
            state, parent = active[1], active[2].span_id
        else:
            state, parent = _TraceState(_identifier(16), self.environment, self.service), None
        return Span(self, state, safe, kind, parent)

    def trace(self, name: str, kind: str = "internal") -> Callable[[F], F]:
        safe_name = self._safe_name(name, strict=True)
        if kind not in _KINDS:
            raise ValueError(f"kind must be one of {sorted(_KINDS)}")

        def decorate(fn: F) -> F:
            if asyncio.iscoroutinefunction(fn):

                @functools.wraps(fn)
                async def async_wrapped(*args: Any, **kwargs: Any) -> Any:
                    with self.span(safe_name, kind):
                        return await fn(*args, **kwargs)

                return async_wrapped  # type: ignore[return-value]

            @functools.wraps(fn)
            def wrapped(*args: Any, **kwargs: Any) -> Any:
                with self.span(safe_name, kind):
                    return fn(*args, **kwargs)

            return wrapped  # type: ignore[return-value]

        return decorate

    def _complete_root(self, state: _TraceState) -> None:
        if not self.enabled:
            return
        sampled = (int(state.trace_id, 16) / (1 << 128)) < self.sample_rate
        if not sampled and not (
            self.always_sample_errors and any(s["status"] == "error" for s in state.spans)
        ):
            self._increment("sampled_out")
            return
        payload = {
            "trace_id": state.trace_id,
            "environment": state.environment,
            "spans": sorted(state.spans, key=lambda x: x["span_id"]),
        }
        if state.service is not None:
            payload["service"] = state.service
        try:
            self._queue.put_nowait(payload)
            self._increment("enqueued")
        except (queue.Full, RuntimeError):
            self._increment("dropped_queue_full")

    def _send_loop(self) -> None:
        try:
            with httpx.Client(timeout=self.timeout, transport=self._transport) as client:
                while True:
                    if self._pending_payload is not None:
                        first, self._pending_payload = self._pending_payload, None
                    else:
                        try:
                            queued = self._queue.get(timeout=self.batch_max_delay)
                            if queued is None:
                                self._queue.task_done()
                                return
                            first = queued
                        except queue.Empty:
                            if self._closed:
                                return
                            continue
                    if first is None:
                        self._queue.task_done()
                        return
                    batch = [first]
                    size = self._batch_size(batch)
                    deadline = self._clock() + self.batch_max_delay
                    while len(batch) < self.batch_max_traces:
                        if size > self.batch_max_bytes:
                            break
                        if self._flush_requested.is_set():
                            try:
                                payload = self._queue.get_nowait()
                            except queue.Empty:
                                break
                            if payload is None:
                                self._queue.task_done()
                                self._closed = True
                                break
                            candidate_size = self._batch_size(batch + [payload])
                            if candidate_size > self.batch_max_bytes:
                                self._pending_payload = payload
                                break
                            batch.append(payload)
                            size = candidate_size
                            continue
                        remaining = deadline - self._clock()
                        if remaining <= 0:
                            break
                        try:
                            payload = self._queue.get(timeout=min(remaining, 0.05))
                        except queue.Empty:
                            continue
                        if payload is None:
                            self._queue.task_done()
                            self._closed = True
                            break
                        candidate_size = self._batch_size(batch + [payload])
                        if batch and candidate_size > self.batch_max_bytes:
                            # Keep one pending item without changing queue accounting.
                            self._pending_payload = payload
                            break
                        batch.append(payload)
                        size = candidate_size
                    try:
                        if len(batch) == 1 and size > self.batch_max_bytes:
                            self._send_single(client, batch)
                        else:
                            self._send_batch(client, batch)
                    finally:
                        for _ in batch:
                            self._queue.task_done()
                        if self._queue.empty() and self._pending_payload is None:
                            self._flush_requested.clear()
                    if (
                        getattr(self, "_closed", False)
                        and self._queue.empty()
                        and self._pending_payload is None
                    ):
                        return
        except Exception:
            # Worker construction failure must not impact application execution.
            self._export_error("worker_error")

    def _export_error(self, category: str, amount: int = 1) -> None:
        with self._lock:
            self._stats["dropped_export_error"] += amount
            self._stats["last_error"] = category

    @staticmethod
    def _payload_size(payload: dict[str, Any]) -> int:
        return len(json.dumps(payload, separators=(",", ":"), ensure_ascii=False).encode())

    @staticmethod
    def _batch_size(traces: list[dict[str, Any]]) -> int:
        return len(
            json.dumps({"traces": traces}, separators=(",", ":"), ensure_ascii=False).encode()
        )

    def _headers(self) -> dict[str, str]:
        return {"Authorization": f"Bearer {self._api_key}"}

    def _retry_delay(self, attempt: int, response: httpx.Response | None = None) -> float:
        cap = min(self.retry_max_delay, self.retry_base_delay * (2**attempt))
        delay = self._random() * cap
        if response is not None:
            raw = response.headers.get("Retry-After")
            if raw:
                try:
                    delay = min(self.retry_max_delay, max(delay, float(raw)))
                except ValueError:
                    try:
                        retry_at = parsedate_to_datetime(raw)
                        if retry_at.tzinfo is None:
                            retry_at = retry_at.replace(tzinfo=UTC)
                        delay = min(
                            self.retry_max_delay,
                            max(delay, (retry_at - datetime.now(UTC)).total_seconds()),
                        )
                    except (TypeError, ValueError, OverflowError):
                        pass
        return delay

    def _request_with_retry(
        self, client: httpx.Client, path: str, payload: Any
    ) -> httpx.Response | None:
        for attempt in range(self.retry_max_attempts):
            response = None
            category = "transport_error"
            try:
                response = client.post(self.api_url + path, json=payload, headers=self._headers())
                if response.status_code not in (429, 502, 503, 504):
                    return response
                category = f"http_{response.status_code}"
            except httpx.TimeoutException:
                category = "timeout"
            except httpx.ConnectError:
                category = "connect_error"
            except Exception:
                category = "transport_error"
            if attempt + 1 == self.retry_max_attempts:
                self._last_transport_error = category
                return None
            self._increment("retries")
            self._sleep(self._retry_delay(attempt, response))
        return None

    def _send_single(self, client: httpx.Client, traces: list[dict[str, Any]]) -> None:
        for trace in traces:
            response = self._request_with_retry(client, "/v1/traces", trace)
            if response is None:
                self._export_error(getattr(self, "_last_transport_error", "transport_error"))
                continue
            if response.status_code in (200, 201):
                self._increment("sent")
            elif response.status_code in (401, 403):
                self._increment("dropped_auth")
                self._export_error("auth")
            else:
                self._export_error(f"http_{response.status_code}")

    def _send_batch(
        self, client: httpx.Client, traces: list[dict[str, Any]], *, split: bool = True
    ) -> None:
        if self._batch_endpoint_missing:
            self._send_single(client, traces)
            return
        response = self._request_with_retry(client, "/v1/traces/batch", {"traces": traces})
        if response is None:
            self._export_error(
                getattr(self, "_last_transport_error", "transport_error"), len(traces)
            )
            return
        if response.status_code in (404, 405):
            self._batch_endpoint_missing = True
            self._send_single(client, traces)
            return
        # Older single-trace handlers sometimes return 201 for unknown paths.
        # A batch endpoint's documented success is 200, so retain compatibility
        # with those handlers by treating 201 as an unsupported batch route.
        if response.status_code == 201:
            self._batch_endpoint_missing = True
            self._send_single(client, traces)
            return
        if response.status_code in (401, 403):
            self._increment("dropped_auth", len(traces))
            self._export_error("auth")
            return
        if response.status_code == 413 and split and len(traces) > 1:
            middle = len(traces) // 2
            self._send_batch(client, traces[:middle], split=False)
            self._send_batch(client, traces[middle:], split=False)
            return
        if response.status_code != 200:
            self._export_error(f"http_{response.status_code}", len(traces))
            return
        try:
            results = response.json()["results"]
            if len(results) != len(traces):
                raise ValueError
            self._increment("batches_sent")
            for result in results:
                status = result["status"]
                if status in ("created", "duplicate"):
                    self._increment("sent")
                elif status in ("conflict", "invalid"):
                    self._increment("dropped_rejected")
                    self._set_last_error(result.get("error_code") or status)
                else:
                    raise ValueError
        except Exception:
            self._export_error("invalid_batch_response", len(traces))

    def _set_last_error(self, category: str) -> None:
        with self._lock:
            self._stats["last_error"] = re.sub(r"[^A-Za-z0-9_-]", "_", str(category))[:48]

    def flush(self, timeout: float = 5.0) -> bool:
        deadline = time.monotonic() + max(0.0, timeout)
        self._flush_requested.set()
        while self._queue.unfinished_tasks and time.monotonic() < deadline:
            time.sleep(min(0.01, max(0.0, deadline - time.monotonic())))
        return self._queue.unfinished_tasks == 0

    def shutdown(self, timeout: float = 5.0) -> None:
        if self._closed:
            return
        self._closed = True
        self.flush(timeout)
        try:
            self._queue.put_nowait(None)
        except queue.Full:
            pass
        self._worker.join(max(0.0, timeout))
