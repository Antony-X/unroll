"""Unroll: live human feedback for AI training. Send pairs of your model's tries and a question; people pick the
better one; their votes stream back while you train.

    import unroll

    job = unroll.judge([("try_a.png", "try_b.png")], ask="Which is prettier?")
    print(job.vote_url)                  # people open this and tap one of the two
    results = job.wait(timeout=600)      # every pair has its votes (or WaitTimeout)
    for pair in results:
        print(pair.id, pair.votes_a, pair.votes_b, pair.winner, round(pair.confidence, 2))

Where it goes: a local `unroll serve` (http://127.0.0.1:8800) by default, the hosted API when an API key is set
(UNROLL_API_KEY), or any server in UNROLL_BASE_URL. Votes come from whoever opens the vote link. See docs/SDK.md.
"""
from __future__ import annotations

from typing import Any, Iterable, Sequence

from ._version import __version__
from .client import HOSTED_URL, LOCAL_URL, Client
from .errors import (APIError, AuthenticationError, ConflictError, InvalidRequestError, NetworkError, NotFoundError,
                     PermissionDeniedError, RateLimitError, ServerError, UnrollError, WaitTimeout)
from .items import Audio, Image, Text, Video
from .jobs import Ballot, Job, JobResults, JobStatus, PairResult, Vote
from .tap import Pair, PaintingScore, Results, prepare_round

__all__ = [
    "__version__", "judge", "get_job", "list_jobs", "configure", "Client", "HOSTED_URL", "LOCAL_URL",
    "Job", "JobStatus", "JobResults", "PairResult", "Vote", "Ballot", "Text", "Image", "Audio", "Video",
    "UnrollError", "APIError", "NetworkError", "WaitTimeout", "InvalidRequestError", "AuthenticationError",
    "PermissionDeniedError", "NotFoundError", "ConflictError", "RateLimitError", "ServerError",
    # the 0.1 preview's flower tap-server client
    "Pair", "PaintingScore", "Results", "prepare_round",
]

_default: Client | None = None


def configure(base_url: str | None = None, api_key: str | None = None, **client_options: Any) -> Client:
    """Set the client that unroll.judge(), get_job() and list_jobs() use, and return it.
    Takes the same arguments as Client(base_url, api_key, timeout=..., retries=...)."""
    global _default
    _default = Client(base_url, api_key, **client_options)
    return _default


def _client() -> Client:
    global _default
    if _default is None:
        _default = Client()
    return _default


def judge(pairs: Iterable[Any], ask: str = "Which is better?", *, votes_per_pair: int = 3,
          ids: Sequence[str] | None = None, metadata: dict[str, Any] | None = None, ttl_hours: int | None = None) -> Job:
    """Ask people `ask` about every pair and return the Job (see Client.judge for every option).

        job = unroll.judge(pairs, ask="Which voice sounds natural?")
    """
    return _client().judge(pairs, ask, votes_per_pair=votes_per_pair, ids=ids, metadata=metadata, ttl_hours=ttl_hours)


def get_job(job_id: str) -> Job:
    """A job by id, from the default client."""
    return _client().get_job(job_id)


def list_jobs(limit: int = 100) -> list[JobStatus]:
    """Your live jobs, newest first, from the default client."""
    return _client().list_jobs(limit)
