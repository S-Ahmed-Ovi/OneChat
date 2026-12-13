"""Application errors with stable codes. The API turns them into one JSON envelope:

    {"error": {"code": "...", "message": "...", "request_id": "...", "details": {...}}}

Messages are written for end users; exception text from libraries is never sent to clients.
"""
from __future__ import annotations

from typing import Any


class AppError(Exception):
    status_code = 400
    code = "bad_request"
    message = "The request could not be processed."

    def __init__(self, message: str | None = None, *, code: str | None = None, details: dict[str, Any] | None = None):
        super().__init__(message or self.message)
        if message:
            self.message = message
        if code:
            self.code = code
        self.details = details or {}


class ValidationFailed(AppError):
    status_code = 422
    code = "validation_failed"
    message = "Some fields are not valid."


class Unauthenticated(AppError):
    status_code = 401
    code = "unauthenticated"
    message = "Sign in to continue."


class Forbidden(AppError):
    status_code = 403
    code = "forbidden"
    message = "You don't have access to this."


class NotFound(AppError):
    status_code = 404
    code = "not_found"
    message = "Not found."


class Conflict(AppError):
    status_code = 409
    code = "conflict"
    message = "This conflicts with existing data."


class RateLimited(AppError):
    status_code = 429
    code = "rate_limited"
    message = "Too many requests. Try again shortly."

    def __init__(self, retry_after_s: float, **kw):
        super().__init__(**kw)
        self.retry_after_s = max(1, int(retry_after_s + 0.999))


class QuotaExceeded(AppError):
    status_code = 402
    code = "quota_exceeded"
    message = "The plan's limit has been reached."


class ServiceUnavailable(AppError):
    status_code = 503
    code = "service_unavailable"
    message = "A required service is unavailable. Try again shortly."


class ProvidersExhausted(AppError):
    status_code = 503
    code = "providers_busy"
    message = "The AI service is busy. Try again in a moment."
