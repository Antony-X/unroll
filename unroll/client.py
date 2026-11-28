"""The Unroll client: send pairs, get people's votes back. Standard library only.

    import unroll

    client = unroll.Client("http://127.0.0.1:8800")                       # a local `unroll serve`
    client = unroll.Client(api_key=open(...).read().strip())              # the hosted API (key required)

    job = client.judge([("a.png", "b.png")], ask="Which is prettier?")
    job.vote_url, job.wait(timeout=600), job.results()

Where requests go when you do not say (unroll.judge, Client() without base_url):
    $UNROLL_BASE_URL if set; else the hosted API (https://api.unroll-pitch.workers.dev) if an API key is given or
    $UNROLL_API_KEY is set; else a local server at http://127.0.0.1:8800.
$UNROLL_API_KEY is only sent to $UNROLL_BASE_URL or the hosted API, never to an address you pass yourself
(pass api_key= for that), so a key cannot leak to a server you did not mean to trust.

The same Client also keeps the 0.1 preview's flower tap-server methods (next_pair, vote, image, count, results);
see unroll/tap.py.
"""
from __future__ import annotations

import os
import uuid
from typing import Any, Iterable, Sequence
from urllib.parse import quote

from ._http import Transport
from .errors import UnrollError
from .items import RawItem, Text, _Media, as_item
from .jobs import Job, JobStatus
from .tap import Pair, PaintingScore, Results, TapServerMixin, prepare_round

HOSTED_URL = "https://api.unroll-pitch.workers.dev"
LOCAL_URL = "http://127.0.0.1:8800"
PAIRS_PER_REQUEST = 500
DEFAULT_ASK = "Which is better?"

__all__ = ["Client", "HOSTED_URL", "LOCAL_URL", "Pair", "PaintingScore", "Results", "UnrollError", "prepare_round"]


def _resolve(base_url: str | None, api_key: str | None) -> tuple[str, str | None]:
    env_url = os.environ.get("UNROLL_BASE_URL") or None
    env_key = os.environ.get("UNROLL_API_KEY") or None
    if api_key is not None and not isinstance(api_key, str):
        raise TypeError("api_key must be a string (pass timeout= by keyword)")
    if base_url is None:
        url = env_url or (HOSTED_URL if (api_key or env_key) else LOCAL_URL)
    else:
        url = base_url
    url = url.rstrip("/")
    key = api_key
    if key is None and env_key and url in (HOSTED_URL, (env_url or "").rstrip("/")):
        key = env_key
    return url, key


class Client(TapServerMixin):
    """A connection to an Unroll server: the hosted API, a local `unroll serve`, or the flower tap server.

    base_url   the server (see the module docstring for the default)
    api_key    sent as "Authorization: Bearer <key>"; the hosted API needs one to create and read jobs
    timeout    seconds per request (long-polls add their wait on top)
    retries    extra tries for requests that are safe to repeat, after network errors and 429/502/503/504
    """

    def __init__(self, base_url: str | None = None, api_key: str | None = None, *, timeout: float = 30.0,
                 retries: int = 3, backoff: float = 0.5) -> None:
        url, key = _resolve(base_url, api_key)
        self._http = Transport(url, key, timeout=timeout, retries=retries, backoff=backoff)

    @property
    def base_url(self) -> str:
        return self._http.base_url

    @property
    def timeout(self) -> float:
        return self._http.timeout

    def __repr__(self) -> str:
        return f"<unroll.Client {self.base_url} {'with' if self._http.api_key else 'without'} API key>"

    # ------------------------------------------------------------------ the job API
    def health(self) -> dict[str, Any]:
        """GET /v1/health: {"ok": true, "backend": "local" | "hosted", "version", "auth", "limits", ...}."""
        return dict(self._http.json("GET", "/v1/health"))

    def judge(self, pairs: Iterable[Any], ask: str = DEFAULT_ASK, *, votes_per_pair: int = 3,
              ids: Sequence[str] | None = None, metadata: dict[str, Any] | None = None,
              ttl_hours: int | None = None) -> Job:
        """Create a job: people will see each pair with the question `ask` and pick one.

        pairs            each pair is (a, b), [a, b], or {"a": ..., "b": ..., "id": ..., "metadata": {...}}.
                         An item is text, an image/sound/video (a file path, bytes, or an https URL), or
                         unroll.Text/Image/Audio/Video for an explicit type (rules: unroll/items.py).
        votes_per_pair   how many votes each pair should get (1 to 100); a pair is not shown again after that
        ids              one id per pair (default: the dict's "id", else "p1", "p2", ...)
        metadata         any JSON object kept with the job (up to 8 KB), e.g. {"step": 120}
        ttl_hours        hours until the job and its votes are deleted (1 to 168, default 168 = 7 days)

        Local files are uploaded (each distinct file once). Returns at once: share job.vote_url, then use
        job.wait(), job.stream() or job.results().
        """
        prepared = self._prepare(list(pairs), ids)
        if not prepared:
            raise ValueError("judge() needs at least one pair")
        body: dict[str, Any] = {"ask": ask, "votes_per_pair": votes_per_pair, "metadata": metadata or {}}
        if ttl_hours is not None:
            body["ttl_hours"] = ttl_hours
        uploads = any(isinstance(it, _Media) and it.is_upload for p in prepared for it in (p[1], p[2]))
        first = [] if uploads else [self._pair_json(p, {}) for p in prepared[:PAIRS_PER_REQUEST]]
        data = self._http.json("POST", "/v1/jobs", json_body={**body, "pairs": first}, retry=True,
                               headers={"Idempotency-Key": uuid.uuid4().hex})
        job = Job(self, data)
        try:
            rest = prepared if uploads else prepared[PAIRS_PER_REQUEST:]
            if rest:
                self._send_pairs(job, rest)
        except BaseException:
            try:                                       # do not leave a half-made job behind
                job.delete()
            except UnrollError:
                pass
            raise
        return job

    def get_job(self, job_id: str) -> Job:
        """A job by id (raises NotFoundError if it does not exist, expired, or belongs to another key)."""
        return Job(self, self._http.json("GET", "/v1/jobs/" + quote(job_id, safe="")))

    def list_jobs(self, limit: int = 100) -> list[JobStatus]:
        """Your live jobs, newest first (up to `limit`)."""
        out: list[JobStatus] = []
        cursor = None
        while len(out) < limit:
            d = self._http.json("GET", "/v1/jobs", query={"limit": min(100, limit - len(out)), "cursor": cursor})
            out += [JobStatus.from_api(j) for j in d["jobs"]]
            cursor = d.get("next_cursor")
            if not cursor:
                break
        return out

    def delete_job(self, job_id: str) -> None:
        """Delete a job and all its pairs, files and votes."""
        self._http.request("DELETE", "/v1/jobs/" + quote(job_id, safe=""))

    # ------------------------------------------------------------------ helpers
    @staticmethod
    def _prepare(pairs: list[Any], ids: Sequence[str] | None,
                 taken: Iterable[str] = ()) -> list[tuple[str, Any, Any, dict[str, Any]]]:
        """Normalise pairs to (id, item a, item b, metadata). Pairs without an id get "p1", "p2", ... skipping
        ids already used (in this call or in `taken`), so every pair sent has an id and a retry is harmless."""
        if ids is not None and len(ids) != len(pairs):
            raise ValueError(f"ids has {len(ids)} entries for {len(pairs)} pairs")
        rows: list[list[Any]] = []
        for i, p in enumerate(pairs):
            meta: dict[str, Any] = {}
            pid = None
            if isinstance(p, dict):
                unknown = set(p) - {"a", "b", "id", "metadata"}
                if unknown or "a" not in p or "b" not in p:
                    raise ValueError(f"pair {i}: a dict pair needs 'a' and 'b' (and may have 'id', 'metadata'); "
                                     f"got keys {sorted(p)}")
                a, b, pid, meta = p["a"], p["b"], p.get("id"), dict(p.get("metadata") or {})
            elif isinstance(p, (tuple, list)) and len(p) == 2:
                a, b = p
            else:
                raise ValueError(f"pair {i}: expected (a, b) or a dict with 'a' and 'b', got {type(p).__name__}")
            if ids is not None:
                pid = ids[i]
            rows.append([None if pid is None else str(pid), as_item(a), as_item(b), meta])
        used: set[str] = set()
        for r in rows:
            if r[0] is not None:
                if r[0] in used:
                    raise ValueError(f"pair id {r[0]!r} is used twice")
                used.add(r[0])
        used |= set(taken)
        n = 0
        for r in rows:
            if r[0] is None:
                n += 1
                while f"p{n}" in used:
                    n += 1
                r[0] = f"p{n}"
                used.add(r[0])
        return [(r[0], r[1], r[2], r[3]) for r in rows]

    @staticmethod
    def _item_json(item: Any, media_ids: dict[Any, str]) -> dict[str, Any]:
        if isinstance(item, Text):
            return {"type": "text", "text": item.text}
        if isinstance(item, RawItem):
            return item.value
        if isinstance(item, _Media):
            if item.url is not None:
                return {"type": item.kind, "url": item.url}
            return {"type": item.kind, "media_id": media_ids[item]}
        raise TypeError(f"not an item: {item!r}")

    def _pair_json(self, p: tuple[str, Any, Any, dict[str, Any]], media_ids: dict[Any, str]) -> dict[str, Any]:
        out = {"id": p[0], "a": self._item_json(p[1], media_ids), "b": self._item_json(p[2], media_ids)}
        if p[3]:
            out["metadata"] = p[3]
        return out

    def _send_pairs(self, job: Job, prepared: list[tuple[str, Any, Any, dict[str, Any]]]) -> int:
        media_ids: dict[Any, str] = {}
        for p in prepared:
            for item in (p[1], p[2]):
                if isinstance(item, _Media) and item.is_upload and item not in media_ids:
                    data, mime = item.read()
                    up = self._http.json("POST", job._path + "/media", data=data, content_type=mime, retry=True)
                    media_ids[item] = up["media_id"]
        added = 0
        for start in range(0, len(prepared), PAIRS_PER_REQUEST):
            chunk = [self._pair_json(p, media_ids) for p in prepared[start:start + PAIRS_PER_REQUEST]]
            added += int(self._http.json("POST", job._path + "/pairs", json_body={"pairs": chunk}, retry=True)["added"])
        return added

    def _add_pairs(self, job: Job, pairs: Sequence[Any], ids: Sequence[str] | None) -> int:
        existing = {p["id"] for p in job.pairs()}
        prepared = self._prepare(list(pairs), ids, taken=existing)
        if not prepared:
            return 0
        return self._send_pairs(job, prepared)
