"""Application-level errors translated into a consistent JSON payload."""

from __future__ import annotations

from typing import Any


class AppError(Exception):
    def __init__(
        self,
        message: str,
        *,
        status_code: int = 400,
        code: str = "bad_request",
        extra: dict[str, Any] | None = None,
        retryable: bool = False,
    ) -> None:
        super().__init__(message)
        self.message = message
        self.status_code = status_code
        self.code = code
        self.extra = extra or {}
        self.retryable = retryable


class MediaError(AppError):
    def __init__(self, message: str, *, code: str = "media_error") -> None:
        super().__init__(message, status_code=422, code=code)


class EngineUnavailableError(AppError):
    def __init__(self, message: str, *, extra: dict[str, Any] | None = None) -> None:
        super().__init__(
            message,
            status_code=503,
            code="engine_unavailable",
            extra=extra,
            retryable=True,
        )


class YouTubeError(AppError):
    def __init__(self, message: str, *, code: str = "youtube_error") -> None:
        super().__init__(message, status_code=422, code=code, retryable=True)
