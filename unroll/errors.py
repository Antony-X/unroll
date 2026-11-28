"""Errors raised by the Unroll client.

Every error the client raises is an :class:`UnrollError`, so ``except unroll.UnrollError`` catches all of them.

    UnrollError
      NetworkError            the server could not be reached, or the connection failed or timed out
      WaitTimeout             Job.wait() ran out of time (also a built-in TimeoutError); Job.stream() just ends
      APIError                the server answered with an error (status, code and message from its JSON body)
          InvalidRequestError     400, 405, 411, 413, 415, 422: the request itself is wrong (the message says what)
          AuthenticationError     401: no API key, or an unknown one
          PermissionDeniedError   403
          NotFoundError           404, 410: no such job (or it expired, or it was deleted), pair or route
          ConflictError           409: e.g. this rater already voted on this pair
          RateLimitError          429: too many requests; ``retry_after`` says how long to wait
          ServerError             5xx
"""
from __future__ import annotations

from typing import Any


class UnrollError(RuntimeError):
    """Base class of every error raised by the Unroll client."""


class NetworkError(UnrollError):
    """The server could not be reached, or the connection failed or timed out (after the client's retries)."""


class WaitTimeout(UnrollError, TimeoutError):
    """Job.wait() reached its timeout. ``results`` holds the last results seen (or None). Job.stream() does not raise
    this: at its timeout the loop over its votes simply ends."""

    def __init__(self, message: str, results: Any = None) -> None:
        super().__init__(message)
        self.results = results


class APIError(UnrollError):
    """The server answered with an HTTP error.

    Attributes: ``status`` (HTTP status), ``code`` (stable machine-readable string such as ``"not_found"``),
    ``message`` (human-readable), ``details`` (extra fields from the error body), ``method`` and ``url``.
    """

    def __init__(self, message: str, *, status: int, code: str, method: str = "", url: str = "",
                 details: dict[str, Any] | None = None, retry_after: float | None = None) -> None:
        self.status = status
        self.code = code
        self.message = message
        self.method = method
        self.url = url
        self.details = details or {}
        self.retry_after = retry_after
        where = f"{method} {url}: " if method else ""
        super().__init__(f"{where}HTTP {status} {code}: {message}")


class InvalidRequestError(APIError):
    """400, 405, 411, 413, 415 or 422: the request is malformed or breaks a limit. The message names the field."""


class AuthenticationError(APIError):
    """401: the API key is missing or unknown."""


class PermissionDeniedError(APIError):
    """403: the key is valid but may not do this."""


class NotFoundError(APIError):
    """404 or 410: the job (or pair, media, route) does not exist, has expired, or was deleted."""


class ConflictError(APIError):
    """409: the request conflicts with stored state, e.g. a second vote by one rater on one pair."""


class RateLimitError(APIError):
    """429: too many requests. ``retry_after`` is the server's suggested wait in seconds (or None)."""


class ServerError(APIError):
    """5xx: the server failed. Requests that are safe to repeat are retried before this is raised."""


def error_for_status(status: int) -> type[APIError]:
    """The APIError subclass for an HTTP status."""
    if status in (400, 405, 411, 413, 415, 422):
        return InvalidRequestError
    if status == 401:
        return AuthenticationError
    if status == 403:
        return PermissionDeniedError
    if status in (404, 410):
        return NotFoundError
    if status == 409:
        return ConflictError
    if status == 429:
        return RateLimitError
    if status >= 500:
        return ServerError
    return APIError
