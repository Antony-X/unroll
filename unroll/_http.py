"""HTTP for the client: JSON in and out, typed errors, timeouts and retries. Standard library only (urllib).

Redirects are followed only within the base URL's origin (scheme, host and port). urllib's own redirect handler
copies every header, the API key's Authorization header included, to wherever a server points; a redirect to any
other origin is refused here with an APIError (code "redirect_refused"), and nothing is sent there.
"""
from __future__ import annotations

import http.client
import json
import random
import socket
import time
import urllib.error
import urllib.parse
import urllib.request
from typing import Any

from ._version import __version__
from .errors import APIError, NetworkError, error_for_status

RETRY_STATUSES = (429, 502, 503, 504)
REDIRECT_STATUSES = (301, 302, 303, 307, 308)
MAX_RETRY_AFTER = 30.0


def origin_of(url: str) -> tuple[str, str, int]:
    """(scheme, host, port) of a URL, with the scheme's default port filled in."""
    u = urllib.parse.urlsplit(url)
    scheme = u.scheme.lower()
    return scheme, (u.hostname or "").lower(), u.port or (443 if scheme == "https" else 80)


class _SameOriginRedirects(urllib.request.HTTPRedirectHandler):
    """Follow a redirect only to the origin the request went to. Returning None leaves the 3xx answer as an
    HTTPError, which Transport turns into a clear error instead of sending the request elsewhere."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):  # type: ignore[no-untyped-def]
        target = urllib.parse.urljoin(req.full_url, newurl)
        if origin_of(target) != origin_of(req.full_url):
            return None
        return super().redirect_request(req, fp, code, msg, headers, newurl)


class Response:
    __slots__ = ("status", "headers", "body")

    def __init__(self, status: int, headers: dict[str, str], body: bytes) -> None:
        self.status, self.headers, self.body = status, headers, body

    def json(self) -> Any:
        return json.loads(self.body.decode("utf-8") or "null")


class Transport:
    """Sends requests to one base URL.

    timeout   seconds for one request (connect + read); long-polls add their wait on top.
    retries   how many times a request that is safe to repeat is tried again after a network error or a
              429/502/503/504 answer, waiting backoff * 2**attempt seconds (plus jitter), or the server's Retry-After.
    """

    def __init__(self, base_url: str, api_key: str | None = None, timeout: float = 30.0, retries: int = 3,
                 backoff: float = 0.5) -> None:
        if not base_url.startswith(("http://", "https://")):
            raise ValueError(f"base_url must start with http:// or https://, got {base_url!r}")
        if timeout <= 0:
            raise ValueError("timeout must be positive")
        if retries < 0:
            raise ValueError("retries must be 0 or more")
        self.base_url = base_url.rstrip("/")
        self.api_key = api_key
        self.timeout = float(timeout)
        self.retries = int(retries)
        self.backoff = float(backoff)
        self.user_agent = f"unroll-python/{__version__}"
        self._opener = urllib.request.build_opener(_SameOriginRedirects)

    def url(self, path: str, query: dict[str, Any] | None = None) -> str:
        q = {k: v for k, v in (query or {}).items() if v is not None}
        return self.base_url + path + ("?" + urllib.parse.urlencode(q) if q else "")

    def request(self, method: str, path: str, *, query: dict[str, Any] | None = None, json_body: Any = None,
                data: bytes | None = None, content_type: str | None = None, headers: dict[str, str] | None = None,
                timeout: float | None = None, retry: bool | None = None) -> Response:
        """One request. `retry=None` retries GET and DELETE only; pass True for a POST the server de-duplicates."""
        url = self.url(path, query)
        hdrs = {"User-Agent": self.user_agent, "Accept": "application/json", **(headers or {})}
        if self.api_key:
            hdrs["Authorization"] = "Bearer " + self.api_key
        if json_body is not None:
            data = json.dumps(json_body).encode()
            content_type = "application/json"
        if content_type:
            hdrs["Content-Type"] = content_type
        if retry is None:
            retry = method in ("GET", "HEAD", "DELETE")
        attempts = 1 + (self.retries if retry else 0)
        for attempt in range(attempts):
            last = attempt == attempts - 1
            req = urllib.request.Request(url, data=data, method=method, headers=hdrs)
            try:
                with self._opener.open(req, timeout=timeout or self.timeout) as resp:
                    return Response(resp.status, {k.lower(): v for k, v in resp.headers.items()}, resp.read())
            except urllib.error.HTTPError as e:
                body = e.read() if e.fp is not None else b""
                retry_after = _retry_after(e.headers.get("Retry-After") if e.headers else None)
                if method == "DELETE" and e.code == 404 and attempt > 0:
                    return Response(200, {}, b'{"deleted": true}')      # an earlier try got through
                if e.code in RETRY_STATUSES and not last:
                    self._sleep(attempt, retry_after)
                    continue
                if e.code in REDIRECT_STATUSES:
                    where = urllib.parse.urljoin(url, e.headers.get("Location") or "") if e.headers else ""
                    if where and origin_of(where) == origin_of(url):
                        why = f"urllib does not repeat a {method} on a {e.code} redirect"
                    else:
                        why = ("that is outside its own origin, so the client did not follow it and the request and "
                               "any API key stayed where you sent them. Use the final address as base_url if you "
                               "trust it")
                    raise APIError(f"{self.base_url} answered {e.code}, a redirect to {where or 'nowhere'}; {why}",
                                   status=e.code, code="redirect_refused", method=method, url=url) from None
                raise self._error(method, url, e.code, body, retry_after) from None
            except (urllib.error.URLError, http.client.HTTPException, ConnectionError, TimeoutError, socket.timeout) as e:
                if not last:
                    self._sleep(attempt, None)
                    continue
                reason = getattr(e, "reason", None) or e
                raise NetworkError(f"{method} {url}: cannot reach {self.base_url} ({reason})"
                                   + (f" after {attempts} tries" if attempts > 1 else "")) from None
        raise AssertionError("unreachable")

    def json(self, method: str, path: str, **kw: Any) -> Any:
        return self.request(method, path, **kw).json()

    def _sleep(self, attempt: int, retry_after: float | None) -> None:
        delay = retry_after if retry_after is not None else self.backoff * (2 ** attempt) * (1 + 0.25 * random.random())
        time.sleep(min(delay, MAX_RETRY_AFTER))

    @staticmethod
    def _error(method: str, url: str, status: int, body: bytes, retry_after: float | None) -> APIError:
        code, message, details = f"http_{status}", "", {}
        try:
            parsed = json.loads(body.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError):
            parsed = None
        err = parsed.get("error") if isinstance(parsed, dict) else None
        if isinstance(err, dict):                      # the /v1 API: {"error": {"code", "message", ...}}
            code = str(err.get("code") or code)
            message = str(err.get("message") or "")
            details = {k: v for k, v in err.items() if k not in ("code", "message", "status")}
        elif isinstance(err, str):                     # the flower tap server: {"error": "..."}
            message = err
        if not message:
            text = body.decode("utf-8", "replace").strip()
            message = text[:300] if text and text != "{}" else "(no error message in the response)"
        cls = error_for_status(status)
        return cls(message, status=status, code=code, method=method, url=url, details=details, retry_after=retry_after)


def _retry_after(value: str | None) -> float | None:
    if not value:
        return None
    try:
        return max(0.0, float(value))
    except ValueError:
        return None
