"""Safe, categorized model provider failures."""

from __future__ import annotations


class ProviderError(Exception):
    def __init__(self, message: str, *, transient: bool, category: str) -> None:
        super().__init__(message)
        self.transient = transient
        self.category = category


class ProviderTimeout(ProviderError):
    def __init__(self) -> None:
        super().__init__("provider request timed out", transient=True, category="timeout")


class RateLimited(ProviderError):
    def __init__(self, retry_after: float | None = None) -> None:
        self.retry_after = retry_after
        super().__init__(
            "provider rate limited the request", transient=True, category="rate_limited"
        )


class ProviderUnavailable(ProviderError):
    def __init__(self, status_code: int | None = None) -> None:
        self.status_code = status_code
        label = f" (HTTP {status_code})" if status_code is not None else ""
        super().__init__(f"provider unavailable{label}", transient=True, category="unavailable")


class InvalidResponse(ProviderError):
    def __init__(self) -> None:
        super().__init__(
            "provider returned an invalid response", transient=False, category="invalid_response"
        )


class ProviderRejected(ProviderError):
    def __init__(self, status_code: int) -> None:
        self.status_code = status_code
        super().__init__(
            f"provider rejected the request (HTTP {status_code})",
            transient=False,
            category="rejected",
        )


class ProviderDisabled(ProviderError):
    def __init__(self) -> None:
        super().__init__("live model providers are disabled", transient=False, category="disabled")
