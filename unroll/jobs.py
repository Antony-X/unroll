"""Jobs: a set of pairs, one question, and the votes people cast on them.

    job = unroll.judge([("a.png", "b.png"), ("c.png", "d.png")], ask="Which is prettier?")
    print(job.vote_url)                 # send this link to people (or open it on phones on the same Wi-Fi)
    for vote in job.stream():           # live, as people vote; ends when every pair has its votes
        print(vote.pair_id, vote.choice)
    results = job.results()             # per pair: votes for A and B, winner, interval, confidence
"""
from __future__ import annotations

import time
import uuid
from dataclasses import dataclass, field
from datetime import datetime
from typing import TYPE_CHECKING, Any, Iterator, Sequence
from urllib.parse import quote

from .errors import WaitTimeout

if TYPE_CHECKING:
    from .client import Client

LONG_POLL = 20          # seconds one long-poll request waits on the server (the API allows up to 25)


def _time(value: str | None) -> datetime | None:
    if not value:
        return None
    return datetime.fromisoformat(value.replace("Z", "+00:00"))


@dataclass(frozen=True)
class JobStatus:
    """A job's state and counts, as GET /v1/jobs/{id} returns them."""

    id: str
    ask: str
    state: str                  # "open" while some pair still needs votes, "complete" once every pair has them
    votes_per_pair: int
    pairs: int
    pairs_complete: int
    votes: int                  # votes for A or B, over all pairs (skips are not votes)
    skips: int
    created_at: datetime | None
    expires_at: datetime | None
    vote_url: str
    metadata: dict[str, Any] = field(default_factory=dict)

    @property
    def complete(self) -> bool:
        return self.state == "complete"

    @classmethod
    def from_api(cls, d: dict[str, Any]) -> "JobStatus":
        return cls(id=d["id"], ask=d["ask"], state=d["status"], votes_per_pair=d["votes_per_pair"],
                   pairs=d["pairs_total"], pairs_complete=d["pairs_complete"], votes=d["votes"], skips=d["skips"],
                   created_at=_time(d.get("created_at")), expires_at=_time(d.get("expires_at")), vote_url=d["vote_url"],
                   metadata=d.get("metadata") or {})


@dataclass(frozen=True)
class PairResult:
    """One pair's votes and what they support (the method is in unroll.stats).

    share_a       votes_a / votes, None before the first vote
    interval_a    Wilson 95% interval for the true share of raters who prefer A
    p_a_better    P(true share of A > 1/2 | votes) under a uniform prior
    winner        "a", "b", or None on a tie (including no votes)
    confidence    max(p_a_better, 1 - p_a_better)
    """

    id: str
    votes_a: int
    votes_b: int
    votes: int
    skips: int
    share_a: float | None
    interval_a: tuple[float, float]
    p_a_better: float
    winner: str | None
    confidence: float
    complete: bool
    metadata: dict[str, Any] = field(default_factory=dict)

    @classmethod
    def from_api(cls, d: dict[str, Any]) -> "PairResult":
        lo, hi = d["interval_a"]
        share = d["share_a"]
        return cls(id=d["id"], votes_a=d["votes_a"], votes_b=d["votes_b"], votes=d["votes"], skips=d["skips"],
                   share_a=None if share is None else float(share), interval_a=(float(lo), float(hi)),
                   p_a_better=float(d["p_a_better"]), winner=d["winner"], confidence=float(d["confidence"]),
                   complete=d["complete"], metadata=d.get("metadata") or {})


@dataclass(frozen=True)
class JobResults:
    """Every pair's result. Index it by pair id (results["p1"]) or iterate over it."""

    job_id: str
    ask: str
    state: str
    votes_per_pair: int
    votes: int
    skips: int
    last_seq: int               # the newest vote's sequence number (0 before the first vote)
    pairs: list[PairResult]
    method: str

    @property
    def complete(self) -> bool:
        return self.state == "complete"

    @property
    def winners(self) -> dict[str, str | None]:
        """{pair id: "a", "b" or None}."""
        return {p.id: p.winner for p in self.pairs}

    def __getitem__(self, pair_id: str) -> PairResult:
        for p in self.pairs:
            if p.id == pair_id:
                return p
        raise KeyError(pair_id)

    def __iter__(self) -> Iterator[PairResult]:
        return iter(self.pairs)

    def __len__(self) -> int:
        return len(self.pairs)

    @classmethod
    def from_api(cls, d: dict[str, Any]) -> "JobResults":
        return cls(job_id=d["job_id"], ask=d["ask"], state=d["status"], votes_per_pair=d["votes_per_pair"],
                   votes=d["votes"], skips=d["skips"], last_seq=d["last_seq"],
                   pairs=[PairResult.from_api(p) for p in d["pairs"]], method=d.get("method", ""))


@dataclass(frozen=True)
class Vote:
    """One vote as stored: choice "a", "b" or "skip"; `first` is the item that was shown first (top or left)."""

    seq: int
    pair_id: str
    choice: str
    rater: str
    ms: int | None
    first: str | None
    at: datetime | None

    @classmethod
    def from_api(cls, d: dict[str, Any]) -> "Vote":
        return cls(seq=d["seq"], pair_id=d["pair_id"], choice=d["choice"], rater=d["rater"], ms=d.get("ms"),
                   first=d.get("first"), at=_time(d.get("at")))


@dataclass(frozen=True)
class Ballot:
    """What a rater is shown next: one pair, and the order to show its two items in (order[0] first)."""

    job_id: str
    ask: str
    pair_id: str
    a: dict[str, Any]
    b: dict[str, Any]
    order: tuple[str, str]


class Job:
    """A job on a server. Made by unroll.judge() / Client.judge(), or fetched with Client.get_job(id)."""

    def __init__(self, client: "Client", data: dict[str, Any]) -> None:
        self._client = client
        self.id: str = data["id"]
        self.ask: str = data["ask"]
        self.vote_url: str = data["vote_url"]
        self.votes_per_pair: int = data["votes_per_pair"]
        self.metadata: dict[str, Any] = data.get("metadata") or {}
        self.created_at = _time(data.get("created_at"))
        self.expires_at = _time(data.get("expires_at"))

    def __repr__(self) -> str:
        return f"<unroll.Job {self.id} ask={self.ask!r} vote_url={self.vote_url!r}>"

    @property
    def _path(self) -> str:
        return "/v1/jobs/" + quote(self.id, safe="")

    # ------------------------------------------------------------------ reading
    def status(self) -> JobStatus:
        """The job's state and counts."""
        return JobStatus.from_api(self._client._http.json("GET", self._path))

    def pairs(self) -> list[dict[str, Any]]:
        """Every pair as stored: {"id", "a", "b", "metadata"}; uploaded files come with a "url"."""
        return list(self._client._http.json("GET", self._path, query={"include": "pairs"})["pairs"])

    def results(self) -> JobResults:
        """Every pair's votes for A and B, winner, interval and confidence, as of now."""
        return JobResults.from_api(self._client._http.json("GET", self._path + "/results"))

    def votes(self, after: int = 0, wait: float = 0, limit: int = 500) -> tuple[list[Vote], int, str]:
        """One page of votes with seq > after: (votes, next_after, job state). With wait > 0 the server holds the
        request up to that many seconds (at most 25) until a vote arrives: a long-poll."""
        wait = max(0, min(int(wait), 25))
        d = self._client._http.json("GET", self._path + "/votes", query={"after": after, "wait": wait, "limit": limit},
                                    timeout=self._client._http.timeout + wait)
        return [Vote.from_api(v) for v in d["votes"]], int(d["next_after"]), str(d["status"])

    def stream(self, after: int = 0, *, timeout: float | None = None, until_complete: bool = True) -> Iterator[Vote]:
        """Yield votes as people cast them (oldest first, starting after sequence number `after`).

        Ends when the job is complete (every pair has votes_per_pair votes) if until_complete, or when `timeout`
        seconds have passed; with neither it runs until you break out of the loop. Uses long-polls: the server
        answers a waiting request as soon as a vote is stored, rather than on a fixed polling interval."""
        deadline = None if timeout is None else time.monotonic() + timeout
        cursor = after
        while True:
            left = LONG_POLL if deadline is None else deadline - time.monotonic()
            if left <= 0:
                return
            page, cursor, state = self.votes(after=cursor, wait=min(LONG_POLL, max(1, int(left))))
            yield from page
            if until_complete and state == "complete" and not page:
                return

    def wait(self, min_votes: int | None = None, timeout: float | None = None) -> JobResults:
        """Block until every pair has at least `min_votes` votes for A or B (default: votes_per_pair), then return
        the results. Raises WaitTimeout (with the latest results in .results) after `timeout` seconds."""
        need = self.votes_per_pair if min_votes is None else int(min_votes)
        if not 1 <= need <= self.votes_per_pair:
            raise ValueError(f"min_votes must be from 1 to votes_per_pair ({self.votes_per_pair}): a pair stops being "
                             "shown once it has votes_per_pair votes")
        deadline = None if timeout is None else time.monotonic() + timeout
        while True:
            res = self.results()
            if res.pairs and all(p.votes >= need for p in res.pairs):
                return res
            left = LONG_POLL if deadline is None else deadline - time.monotonic()
            if left <= 0:
                short = sum(1 for p in res.pairs if p.votes < need)
                raise WaitTimeout(f"job {self.id}: {short} of {len(res.pairs)} pairs still have fewer than {need} votes "
                                  f"after {timeout} s (vote link: {self.vote_url})", results=res)
            self.votes(after=res.last_seq, wait=min(LONG_POLL, max(1, int(left))), limit=1)

    # ------------------------------------------------------------------ changing
    def add_pairs(self, pairs: Sequence[Any], ids: Sequence[str] | None = None) -> int:
        """Add more pairs (same forms as unroll.judge). Returns how many were added."""
        return self._client._add_pairs(self, pairs, ids)

    def delete(self) -> None:
        """Delete the job and everything in it (pairs, files, votes). The vote link stops working."""
        self._client._http.request("DELETE", self._path)

    # ------------------------------------------------------------------ rater side
    def next_pair(self, rater: str) -> Ballot | None:
        """What the vote page would show this rater next, or None when nothing is left for them. For building
        your own vote screen; votes must come from people."""
        d = self._client._http.json("GET", self._path + "/next", query={"rater": rater})
        p = d.get("pair")
        if not p:
            return None
        return Ballot(job_id=self.id, ask=d["job"]["ask"], pair_id=p["id"], a=p["a"], b=p["b"],
                      order=(p["order"][0], p["order"][1]))

    def vote(self, pair_id: str, choice: str, rater: str, *, ms: int | None = None, first: str | None = None) -> Vote:
        """Record one person's vote: choice "a", "b" or "skip". For your own vote screen; never invent votes.
        One vote per rater per pair (a second one is a ConflictError). Safe to retry: it carries an Idempotency-Key."""
        if choice not in ("a", "b", "skip"):
            raise ValueError('choice must be "a", "b" or "skip"')
        body: dict[str, Any] = {"pair_id": pair_id, "choice": choice, "rater": rater}
        if ms is not None:
            body["ms"] = int(ms)
        if first is not None:
            body["first"] = first
        d = self._client._http.json("POST", self._path + "/votes", json_body=body, retry=True,
                                    headers={"Idempotency-Key": uuid.uuid4().hex})
        return Vote.from_api(d["vote"])
