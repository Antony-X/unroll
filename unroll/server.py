"""The local Unroll server: the full /v1 job API plus the phone vote page, on your own computer. Standard library only.

    python -m unroll serve                 # or just:  unroll serve
    python -m unroll serve --port 8801 --data ./my-votes --host 127.0.0.1

Phones on the same Wi-Fi open the vote link it hands out (http://<this computer's LAN address>:<port>/v/<job>).
Jobs, pairs and votes are kept in <data>/unroll.sqlite3 and uploaded files in <data>/media/<job>/.

Who may call what:
  voter calls    the vote page (/v/<job>), GET /v1/jobs/<job>/next, POST /v1/jobs/<job>/votes and the job's media.
                 Open to anyone who can reach the port: that is how phones on the Wi-Fi vote.
  lab calls      everything else under /v1/jobs: create, list, read, delete, add pairs, upload, results, the vote
                 feed. Without a key they are accepted only from programs on this computer (a loopback address,
                 a loopback Host header, no proxy headers such as X-Forwarded-For), so a phone or a laptop on the
                 same Wi-Fi cannot read or delete your jobs. With --key (or UNROLL_SERVE_KEY) they are accepted from
                 anywhere with "Authorization: Bearer <key>".
Every request must name this server in its Host header (localhost, a loopback address, the address the request
arrived on, the --host name or the --public-url host): that stops web pages from reaching the server through DNS
rebinding. API requests that carry an Origin header must come from this server's own pages.

The hosted API (api/ in this repo) implements the same endpoints; docs/API.md documents both.
"""
from __future__ import annotations

import hashlib
import hmac
import ipaddress
import json
import os
import random
import re
import secrets
import shutil
import socket
import sqlite3
import sys
import threading
import time
import traceback
from base64 import b64encode
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlsplit

from . import stats
from ._media import KIND_OF_MIME, MEDIA_KINDS, compatible, normalize_mime, sniff
from ._version import __version__

STATIC = Path(__file__).resolve().parent / "static"

# The same numbers as the hosted API (api/src/index.js), which adds its rate limits and a cap on jobs per key.
LIMITS: dict[str, int] = {
    "json_body_bytes": 1_000_000,
    "media_bytes": 5_000_000,
    "media_bytes_per_job": 50_000_000,
    "pairs_per_job": 2000,
    "pairs_per_request": 500,
    "ask_chars": 300,
    "text_chars": 5000,
    "url_chars": 2048,
    "id_chars": 64,
    "job_metadata_bytes": 8192,
    "pair_metadata_bytes": 2048,
    "votes_per_pair_max": 100,
    "votes_per_pair_default": 3,
    "ttl_hours_max": 168,
    "ttl_hours_default": 168,
    "votes_per_job": 100_000,
    "long_poll_seconds": 25,
    "list_limit_max": 100,
}
LEASE_SECONDS = 60          # a pair handed to a rater counts as "in flight" this long, so raters spread over pairs
ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.:-]{0,63}$")
RATER_RE = re.compile(r"^[A-Za-z0-9_.:-]{1,64}$")
JOB_ID_RE = re.compile(r"^j_[a-z0-9]{16}$")
MEDIA_ID_RE = re.compile(r"^m_[a-z0-9]{16}$")
ALPHABET = "abcdefghijkmnpqrstuvwxyz23456789"      # no 0/o, 1/l: ids are read aloud and typed
DEFAULT_ASK = "Which is better?"
# set by HTTP proxies and tunnels: a request carrying one did not start on this computer, whatever its socket says
FORWARD_HEADERS = ("Forwarded", "X-Forwarded-For", "X-Forwarded-Host", "X-Real-IP", "CF-Connecting-IP",
                   "True-Client-IP")
HOST_RE = re.compile(r"(\[[0-9A-Fa-f:.]{2,45}\]|[A-Za-z0-9.\-]{1,253})(?::(\d{1,5}))?")
METHOD = ("Per pair: votes for A and B (skips are not votes); winner by majority; interval_a = Wilson 95% interval "
          "for the share of raters preferring A; p_a_better = P(share > 1/2) under a uniform Beta(1,1) prior; "
          "confidence = max(p_a_better, 1 - p_a_better). Assumes independent votes from one rater population.")


class Problem(Exception):
    """An API error: becomes {"error": {"code", "message", "status"}} with this HTTP status."""

    def __init__(self, status: int, code: str, message: str, **details: Any) -> None:
        super().__init__(message)
        self.status, self.code, self.message, self.details = status, code, message, details

    def body(self) -> dict[str, Any]:
        return {"error": {"code": self.code, "message": self.message, "status": self.status, **self.details}}


def new_id(prefix: str) -> str:
    return prefix + "".join(secrets.choice(ALPHABET) for _ in range(16))


def iso(t: float) -> str:
    return datetime.fromtimestamp(t, timezone.utc).isoformat(timespec="milliseconds").replace("+00:00", "Z")


def fingerprint(body: Any) -> str:
    """What an Idempotency-Key is bound to: SHA-256 of the body as canonical JSON (sorted keys)."""
    return hashlib.sha256(json.dumps(body, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode()).hexdigest()


def json_size(value: Any) -> int:
    return len(json.dumps(value, separators=(",", ":"), ensure_ascii=False).encode())


# --------------------------------------------------------------------------------------------------- validation
def check_item(value: Any, where: str, media: dict[str, str]) -> dict[str, Any]:
    """One item of a pair, checked. `media` maps this job's media ids to their kind."""
    if not isinstance(value, dict):
        raise Problem(400, "invalid_request", f"{where}: must be an object like "
                      '{"type": "text", "text": "..."} or {"type": "image", "url": "https://..."}')
    kind = value.get("type")
    if kind == "text":
        extra = set(value) - {"type", "text"}
        if extra:
            raise Problem(400, "invalid_request", f"{where}: unknown field {sorted(extra)[0]!r} for a text item")
        text = value.get("text")
        if not isinstance(text, str) or not text.strip():
            raise Problem(400, "invalid_request", f"{where}.text: must be a non-empty string")
        if len(text) > LIMITS["text_chars"]:
            raise Problem(400, "invalid_request", f"{where}.text: {len(text)} characters, the limit is {LIMITS['text_chars']}")
        return {"type": "text", "text": text}
    if kind in MEDIA_KINDS:
        extra = set(value) - {"type", "url", "media_id"}
        if extra:
            raise Problem(400, "invalid_request", f"{where}: unknown field {sorted(extra)[0]!r} for a {kind} item")
        has_url, has_media = "url" in value, "media_id" in value
        if has_url == has_media:
            raise Problem(400, "invalid_request", f"{where}: give exactly one of 'url' (an https link) or 'media_id' "
                          "(from POST /v1/jobs/{id}/media)")
        if has_url:
            url = value["url"]
            if not isinstance(url, str) or not url.startswith("https://") or len(url) > LIMITS["url_chars"] \
                    or any(c.isspace() or ord(c) < 32 for c in url) or len(url) < 12:
                raise Problem(400, "invalid_request", f"{where}.url: must be an https:// link of at most "
                              f"{LIMITS['url_chars']} characters, without spaces")
            return {"type": kind, "url": url}
        mid = value["media_id"]
        if not isinstance(mid, str) or mid not in media:
            raise Problem(400, "invalid_request", f"{where}.media_id: {mid!r} is not a file uploaded to this job")
        if media[mid] != kind:
            raise Problem(400, "invalid_request", f"{where}: media {mid} is a {media[mid]}, not a {kind}")
        return {"type": kind, "media_id": mid}
    raise Problem(400, "invalid_request", f"{where}.type: must be one of text, image, audio, video")


def check_pair(value: Any, where: str, media: dict[str, str]) -> tuple[str | None, dict, dict, dict]:
    if not isinstance(value, dict):
        raise Problem(400, "invalid_request", f"{where}: must be an object with 'a' and 'b'")
    extra = set(value) - {"id", "a", "b", "metadata"}
    if extra:
        raise Problem(400, "invalid_request", f"{where}: unknown field {sorted(extra)[0]!r} (allowed: id, a, b, metadata)")
    pid = value.get("id")
    if pid is not None and (not isinstance(pid, str) or not ID_RE.match(pid)):
        raise Problem(400, "invalid_request", f"{where}.id: 1 to 64 characters from A-Z a-z 0-9 _ . : -, "
                      "starting with a letter or digit")
    if "a" not in value or "b" not in value:
        raise Problem(400, "invalid_request", f"{where}: needs both 'a' and 'b'")
    meta = value.get("metadata", {})
    if not isinstance(meta, dict):
        raise Problem(400, "invalid_request", f"{where}.metadata: must be an object")
    if json_size(meta) > LIMITS["pair_metadata_bytes"]:
        raise Problem(400, "invalid_request", f"{where}.metadata: larger than {LIMITS['pair_metadata_bytes']} bytes of JSON")
    return pid, check_item(value["a"], f"{where}.a", media), check_item(value["b"], f"{where}.b", media), meta


def ip_of(text: str) -> ipaddress.IPv4Address | ipaddress.IPv6Address | None:
    """An IP address from text ("::ffff:1.2.3.4" counts as 1.2.3.4), or None if the text is a name."""
    try:
        ip = ipaddress.ip_address(text.strip("[]").split("%")[0])
    except ValueError:
        return None
    return ip.ipv4_mapped if isinstance(ip, ipaddress.IPv6Address) and ip.ipv4_mapped else ip


def split_host(value: str, default_port: int = 80) -> tuple[str, int] | None:
    """A Host header ("name", "name:port", "[v6]:port") as (lowercase name or address, port), or None if malformed."""
    m = HOST_RE.fullmatch(value or "")
    if not m:
        return None
    name = m.group(1).lower()
    name = name[1:-1] if name.startswith("[") else name
    return name, int(m.group(2)) if m.group(2) else default_port


def is_loopback_name(name: str) -> bool:
    ip = ip_of(name)
    return name == "localhost" or (ip is not None and ip.is_loopback)


def int_field(body: dict, name: str, default: int, lo: int, hi: int) -> int:
    v = body.get(name, default)
    if v is None:
        return default
    if isinstance(v, bool) or not isinstance(v, int) or not lo <= v <= hi:
        raise Problem(400, "invalid_request", f"{name}: must be a whole number from {lo} to {hi}")
    return v


# --------------------------------------------------------------------------------------------------- storage + logic
class Service:
    """Every endpoint's logic over one SQLite file. Thread-safe: one lock around the database."""

    def __init__(self, data_dir: Path) -> None:
        self.data_dir = Path(data_dir).resolve()
        self.media_dir = self.data_dir / "media"
        self.media_dir.mkdir(parents=True, exist_ok=True)
        ignore = self.data_dir / ".gitignore"            # keep the data folder out of git, wherever it is made
        if not ignore.exists():
            ignore.write_text("# made by unroll serve: jobs, votes and uploaded files\n*\n", encoding="utf-8")
        self.db = sqlite3.connect(str(self.data_dir / "unroll.sqlite3"), check_same_thread=False, isolation_level=None)
        self.db.row_factory = sqlite3.Row
        self.lock = threading.RLock()
        self.changed = threading.Condition(threading.Lock())   # notified on every vote and delete ...
        self.version = 0                                        # ... which also bump this, under self.changed
        self.leases: dict[str, dict[str, dict[str, float]]] = {}
        self.last_purge = 0.0
        with self.lock:
            self.db.execute("PRAGMA journal_mode=WAL")
            self.db.executescript("""
                CREATE TABLE IF NOT EXISTS jobs (id TEXT PRIMARY KEY, ask TEXT NOT NULL, votes_per_pair INTEGER NOT NULL,
                    metadata TEXT NOT NULL, created REAL NOT NULL, expires REAL NOT NULL, pair_n INTEGER NOT NULL DEFAULT 0,
                    media_bytes INTEGER NOT NULL DEFAULT 0, idem TEXT UNIQUE);
                CREATE TABLE IF NOT EXISTS pairs (job TEXT NOT NULL, id TEXT NOT NULL, n INTEGER NOT NULL, a TEXT NOT NULL,
                    b TEXT NOT NULL, metadata TEXT NOT NULL, PRIMARY KEY (job, id));
                CREATE TABLE IF NOT EXISTS media (job TEXT NOT NULL, id TEXT NOT NULL, sha256 TEXT NOT NULL, kind TEXT NOT NULL,
                    mime TEXT NOT NULL, bytes INTEGER NOT NULL, PRIMARY KEY (job, id), UNIQUE (job, sha256));
                CREATE TABLE IF NOT EXISTS votes (job TEXT NOT NULL, seq INTEGER NOT NULL, pair TEXT NOT NULL,
                    choice TEXT NOT NULL, rater TEXT NOT NULL, ms INTEGER, first TEXT, at REAL NOT NULL, idem TEXT,
                    PRIMARY KEY (job, seq), UNIQUE (job, pair, rater));
                CREATE INDEX IF NOT EXISTS votes_idem ON votes (job, idem);
                """)
            cols = {r["name"] for r in self.db.execute("PRAGMA table_info(jobs)")}
            if "idem_fp" not in cols:                   # a data folder made before keys were bound to bodies
                self.db.execute("ALTER TABLE jobs ADD COLUMN idem_fp TEXT")
        self.purge()

    # ------------------------------------------------------------------ helpers
    def purge(self) -> int:
        """Delete expired jobs (runs at start and at most once a minute after)."""
        now = time.time()
        self.last_purge = now
        with self.lock:
            ids = [r["id"] for r in self.db.execute("SELECT id FROM jobs WHERE expires <= ?", (now,))]
        for jid in ids:
            self._drop(jid)
        return len(ids)

    def _drop(self, jid: str) -> None:
        with self.lock:
            for table, col in (("votes", "job"), ("pairs", "job"), ("media", "job"), ("jobs", "id")):
                self.db.execute(f"DELETE FROM {table} WHERE {col} = ?", (jid,))
            self.leases.pop(jid, None)
        shutil.rmtree(self.media_dir / jid, ignore_errors=True)
        self._bump()

    def _bump(self) -> None:
        """Wake the long-polls: something they may be waiting for changed."""
        with self.changed:
            self.version += 1
            self.changed.notify_all()

    def _job(self, jid: str) -> sqlite3.Row:
        if time.time() - self.last_purge > 60:
            self.purge()
        row = None
        if JOB_ID_RE.match(jid or ""):
            row = self.db.execute("SELECT * FROM jobs WHERE id = ?", (jid,)).fetchone()
        if row is None or row["expires"] <= time.time():
            raise Problem(404, "not_found", f"No job {jid!r}: it never existed, expired, or was deleted.")
        return row

    def _counts(self, jid: str) -> dict[str, list[int]]:
        """{pair id: [votes for a, votes for b, skips]}."""
        out: dict[str, list[int]] = {}
        for r in self.db.execute("SELECT pair, choice, COUNT(*) AS c FROM votes WHERE job = ? GROUP BY pair, choice", (jid,)):
            out.setdefault(r["pair"], [0, 0, 0])[{"a": 0, "b": 1, "skip": 2}[r["choice"]]] = r["c"]
        return out

    def _summary(self, job: sqlite3.Row, public: str) -> dict[str, Any]:
        jid = job["id"]
        counts = self._counts(jid)
        pair_ids = [r["id"] for r in self.db.execute("SELECT id FROM pairs WHERE job = ?", (jid,))]
        target = job["votes_per_pair"]
        done = sum(1 for p in pair_ids if sum(counts.get(p, [0, 0, 0])[:2]) >= target)
        votes = sum(c[0] + c[1] for c in counts.values())
        skips = sum(c[2] for c in counts.values())
        return {
            "id": jid, "ask": job["ask"], "status": "complete" if pair_ids and done == len(pair_ids) else "open",
            "votes_per_pair": target, "pairs_total": len(pair_ids), "pairs_complete": done, "votes": votes,
            "skips": skips, "created_at": iso(job["created"]), "expires_at": iso(job["expires"]),
            "vote_url": f"{public}/v/{jid}", "metadata": json.loads(job["metadata"]),
        }

    def _media_map(self, jid: str) -> dict[str, str]:
        return {r["id"]: r["kind"] for r in self.db.execute("SELECT id, kind FROM media WHERE job = ?", (jid,))}

    @staticmethod
    def _display(item: dict[str, Any], jid: str, origin: str) -> dict[str, Any]:
        if "media_id" in item:
            return {**item, "url": f"{origin}/v1/jobs/{jid}/media/{item['media_id']}"}
        return dict(item)

    def _insert_pairs(self, job: sqlite3.Row, pairs: Any, where: str = "pairs") -> tuple[int, int]:
        """Check and store pairs. A pair whose id exists with identical content is skipped (so a retried request
        is harmless); the same id with different content is a 409."""
        if not isinstance(pairs, list):
            raise Problem(400, "invalid_request", f"{where}: must be a list")
        if len(pairs) > LIMITS["pairs_per_request"]:
            raise Problem(413, "too_many_pairs", f"{where}: {len(pairs)} pairs in one request, the limit is "
                          f"{LIMITS['pairs_per_request']} (send the rest with POST /v1/jobs/{{id}}/pairs)")
        jid = job["id"]
        media = self._media_map(jid)
        checked = [check_pair(p, f"{where}[{i}]", media) for i, p in enumerate(pairs)]
        existing = {r["id"]: r for r in self.db.execute("SELECT * FROM pairs WHERE job = ?", (jid,))}
        seen: set[str] = set()
        new, same = [], 0
        n = job["pair_n"]
        for i, (pid, a, b, meta) in enumerate(checked):
            if pid is not None:
                if pid in seen:
                    raise Problem(409, "duplicate_pair_id", f"{where}[{i}].id: {pid!r} appears twice in this request")
                seen.add(pid)
                old = existing.get(pid)
                if old is not None:
                    if json.loads(old["a"]) == a and json.loads(old["b"]) == b and json.loads(old["metadata"]) == meta:
                        same += 1
                        continue
                    raise Problem(409, "duplicate_pair_id", f"{where}[{i}].id: this job already has a different pair {pid!r}")
            new.append([pid, a, b, meta])
        if len(existing) + len(new) > LIMITS["pairs_per_job"]:
            raise Problem(413, "too_many_pairs", f"a job holds at most {LIMITS['pairs_per_job']} pairs "
                          f"(it has {len(existing)}, this request adds {len(new)})")
        taken = set(existing) | seen
        for row in new:
            n += 1
            if row[0] is None:
                pid = f"p{n}"
                while pid in taken:
                    n += 1
                    pid = f"p{n}"
                row[0] = pid
                taken.add(pid)
            self.db.execute("INSERT INTO pairs (job, id, n, a, b, metadata) VALUES (?, ?, ?, ?, ?, ?)",
                            (jid, row[0], n, json.dumps(row[1]), json.dumps(row[2]), json.dumps(row[3])))
        self.db.execute("UPDATE jobs SET pair_n = ? WHERE id = ?", (n, jid))
        return len(new), same

    # ------------------------------------------------------------------ lab side
    def create(self, body: Any, idem: str | None, public: str) -> tuple[int, dict[str, Any]]:
        if not isinstance(body, dict):
            raise Problem(400, "invalid_request", "the body must be a JSON object")
        extra = set(body) - {"ask", "votes_per_pair", "metadata", "pairs", "ttl_hours"}
        if extra:
            raise Problem(400, "invalid_request", f"unknown field {sorted(extra)[0]!r} "
                          "(allowed: ask, votes_per_pair, metadata, pairs, ttl_hours)")
        ask = body.get("ask", DEFAULT_ASK)
        if not isinstance(ask, str) or not ask.strip() or len(ask) > LIMITS["ask_chars"]:
            raise Problem(400, "invalid_request", f"ask: a question of 1 to {LIMITS['ask_chars']} characters")
        target = int_field(body, "votes_per_pair", LIMITS["votes_per_pair_default"], 1, LIMITS["votes_per_pair_max"])
        ttl = int_field(body, "ttl_hours", LIMITS["ttl_hours_default"], 1, LIMITS["ttl_hours_max"])
        meta = body.get("metadata")
        if meta is None:
            meta = {}
        if not isinstance(meta, dict) or json_size(meta) > LIMITS["job_metadata_bytes"]:
            raise Problem(400, "invalid_request", f"metadata: an object of at most {LIMITS['job_metadata_bytes']} bytes of JSON")
        if idem is not None and (len(idem) > 128 or not idem.strip()):
            raise Problem(400, "invalid_request", "Idempotency-Key: 1 to 128 characters")
        fp = fingerprint(body) if idem else None
        with self.lock:
            if idem:
                old = self.db.execute("SELECT * FROM jobs WHERE idem = ?", (idem,)).fetchone()
                if old is not None and old["expires"] <= time.time():
                    self._drop(old["id"])               # expired, not yet purged: the key is free again
                elif old is not None:
                    if old["idem_fp"] is not None and old["idem_fp"] != fp:
                        raise Problem(422, "idempotency_key_reused", "this Idempotency-Key was already used to create a "
                                      "job from a different request body; send a new key for a new job")
                    return 200, self._summary(old, public)
            jid, now = new_id("j_"), time.time()
            self.db.execute("BEGIN")
            try:
                self.db.execute("INSERT INTO jobs (id, ask, votes_per_pair, metadata, created, expires, idem, idem_fp) "
                                "VALUES (?, ?, ?, ?, ?, ?, ?, ?)", (jid, ask.strip(), target, json.dumps(meta), now,
                                                                    now + ttl * 3600, idem, fp))
                job = self.db.execute("SELECT * FROM jobs WHERE id = ?", (jid,)).fetchone()
                self._insert_pairs(job, body.get("pairs", []))
                self.db.execute("COMMIT")
            except BaseException:
                self.db.execute("ROLLBACK")
                raise
            return 201, self._summary(self._job(jid), public)

    def get(self, jid: str, include_pairs: bool, public: str, origin: str) -> dict[str, Any]:
        with self.lock:
            job = self._job(jid)
            out = self._summary(job, public)
            if include_pairs:
                out["pairs"] = [{"id": r["id"], "a": self._display(json.loads(r["a"]), jid, origin),
                                 "b": self._display(json.loads(r["b"]), jid, origin), "metadata": json.loads(r["metadata"])}
                                for r in self.db.execute("SELECT * FROM pairs WHERE job = ? ORDER BY n", (jid,))]
            return out

    def list(self, limit: int, cursor: str | None, public: str) -> dict[str, Any]:
        offset = 0
        if cursor:
            if not cursor.isdigit():
                raise Problem(400, "invalid_request", "cursor: use the next_cursor value of the previous page")
            offset = int(cursor)
        with self.lock:
            rows = self.db.execute("SELECT * FROM jobs WHERE expires > ? ORDER BY created DESC, id LIMIT ? OFFSET ?",
                                   (time.time(), limit + 1, offset)).fetchall()
            jobs = [self._summary(r, public) for r in rows[:limit]]
        return {"jobs": jobs, "next_cursor": str(offset + limit) if len(rows) > limit else None}

    def add_pairs(self, jid: str, body: Any, public: str) -> dict[str, Any]:
        if not isinstance(body, dict) or set(body) != {"pairs"}:
            raise Problem(400, "invalid_request", 'the body must be {"pairs": [...]}')
        with self.lock:
            job = self._job(jid)
            self.db.execute("BEGIN")
            try:
                added, same = self._insert_pairs(job, body["pairs"])
                self.db.execute("COMMIT")
            except BaseException:
                self.db.execute("ROLLBACK")
                raise
            total = self.db.execute("SELECT COUNT(*) FROM pairs WHERE job = ?", (jid,)).fetchone()[0]
        return {"added": added, "unchanged": same, "pairs_total": total}

    def upload(self, jid: str, content_type: str | None, data: bytes) -> tuple[int, dict[str, Any]]:
        mime = normalize_mime(content_type)
        if mime not in KIND_OF_MIME:
            raise Problem(415, "unsupported_media_type", f"Content-Type {mime or '(none)'!r} is not accepted. "
                          f"Accepted: {', '.join(KIND_OF_MIME)}")
        found = sniff(data)
        if not compatible(mime, found):
            raise Problem(415, "unsupported_media_type", f"the file does not look like {mime} "
                          f"(its first bytes look like {found or 'no supported type'})")
        digest = hashlib.sha256(data).hexdigest()
        with self.lock:
            job = self._job(jid)
            old = self.db.execute("SELECT * FROM media WHERE job = ? AND sha256 = ?", (jid, digest)).fetchone()
            if old is not None:
                return 200, {"media_id": old["id"], "type": old["kind"], "mime": old["mime"], "bytes": old["bytes"],
                             "sha256": digest}
            if job["media_bytes"] + len(data) > LIMITS["media_bytes_per_job"]:
                raise Problem(413, "job_media_full", f"a job holds at most {LIMITS['media_bytes_per_job']} bytes of files")
            mid = new_id("m_")
            folder = self.media_dir / jid
            folder.mkdir(parents=True, exist_ok=True)
            (folder / mid).write_bytes(data)
            kind = KIND_OF_MIME[mime]
            self.db.execute("INSERT INTO media (job, id, sha256, kind, mime, bytes) VALUES (?, ?, ?, ?, ?, ?)",
                            (jid, mid, digest, kind, mime, len(data)))
            self.db.execute("UPDATE jobs SET media_bytes = media_bytes + ? WHERE id = ?", (len(data), jid))
        return 201, {"media_id": mid, "type": kind, "mime": mime, "bytes": len(data), "sha256": digest}

    def media(self, jid: str, mid: str) -> tuple[bytes, str]:
        with self.lock:
            self._job(jid)
            row = self.db.execute("SELECT * FROM media WHERE job = ? AND id = ?", (jid, mid)).fetchone() \
                if MEDIA_ID_RE.match(mid or "") else None
        if row is None:
            raise Problem(404, "not_found", f"No file {mid!r} in job {jid}.")
        return (self.media_dir / jid / mid).read_bytes(), row["mime"]

    def results(self, jid: str) -> dict[str, Any]:
        with self.lock:
            job = self._job(jid)
            counts = self._counts(jid)
            rows = self.db.execute("SELECT id, metadata FROM pairs WHERE job = ? ORDER BY n", (jid,)).fetchall()
            last = self.db.execute("SELECT COALESCE(MAX(seq), 0) FROM votes WHERE job = ?", (jid,)).fetchone()[0]
            summary = self._summary(job, "")
        target = job["votes_per_pair"]
        pairs = []
        for r in rows:
            a, b, skips = counts.get(r["id"], [0, 0, 0])
            pairs.append({"id": r["id"], **stats.summarize(a, b), "skips": skips, "complete": a + b >= target,
                          "metadata": json.loads(r["metadata"])})
        return {"job_id": jid, "ask": job["ask"], "status": summary["status"], "votes_per_pair": target,
                "votes": summary["votes"], "skips": summary["skips"], "last_seq": last, "method": METHOD, "pairs": pairs}

    def votes(self, jid: str, after: int, wait: float, limit: int) -> dict[str, Any]:
        deadline = time.time() + wait
        while True:
            with self.changed:
                seen = self.version       # read before the query, so a vote landing after it still wakes us
            with self.lock:
                job = self._job(jid)
                rows = self.db.execute("SELECT * FROM votes WHERE job = ? AND seq > ? ORDER BY seq LIMIT ?",
                                       (jid, after, limit + 1)).fetchall()
                summary = self._summary(job, "")
            left = deadline - time.time()
            if rows or left <= 0 or summary["status"] == "complete":
                break
            with self.changed:
                self.changed.wait_for(lambda seen=seen: self.version != seen, timeout=left)
        page = [self._vote_json(r) for r in rows[:limit]]
        return {"votes": page, "next_after": page[-1]["seq"] if page else after, "has_more": len(rows) > limit,
                "status": summary["status"], "votes_total": summary["votes"]}

    def delete(self, jid: str) -> dict[str, Any]:
        with self.lock:
            self._job(jid)
            self._drop(jid)
        return {"deleted": True, "id": jid}

    # ------------------------------------------------------------------ rater side (public)
    def next_pair(self, jid: str, rater: str, origin: str) -> dict[str, Any]:
        if not RATER_RE.match(rater or ""):
            raise Problem(400, "invalid_request", "rater: 1 to 64 characters from A-Z a-z 0-9 _ . : -")
        with self.lock:
            job = self._job(jid)
            target = job["votes_per_pair"]
            rows = self.db.execute("SELECT * FROM pairs WHERE job = ? ORDER BY n", (jid,)).fetchall()
            counts = self._counts(jid)
            mine = {r["pair"] for r in self.db.execute("SELECT pair FROM votes WHERE job = ? AND rater = ?", (jid, rater))}
            now = time.time()
            leases = self.leases.setdefault(jid, {})
            head = {"id": jid, "ask": job["ask"], "votes_per_pair": target, "pairs_total": len(rows)}
            votes_of = {r["id"]: sum(counts.get(r["id"], [0, 0, 0])[:2]) for r in rows}
            out: dict[str, Any] = {"job": head, "pair": None, "reason": None, "rater_votes": len(mine)}
            if not rows:
                out["reason"] = "no_pairs"
                return out
            if all(v >= target for v in votes_of.values()):
                out["reason"] = "job_complete"
                return out
            open_rows = [r for r in rows if r["id"] not in mine and votes_of[r["id"]] < target]
            if not open_rows:
                out["reason"] = "rater_done"
                return out

            def load(r: sqlite3.Row) -> tuple[int, float]:
                held = sum(1 for who, until in leases.get(r["id"], {}).items() if until > now and who != rater)
                return (votes_of[r["id"]] + held, random.random())
            pick = min(open_rows, key=load)
            leases.setdefault(pick["id"], {})[rater] = now + LEASE_SECONDS
            order = ["a", "b"] if random.random() < 0.5 else ["b", "a"]
            out["pair"] = {"id": pick["id"], "a": self._display(json.loads(pick["a"]), jid, origin),
                           "b": self._display(json.loads(pick["b"]), jid, origin), "order": order}
            return out

    def vote(self, jid: str, body: Any, idem: str | None) -> tuple[int, dict[str, Any]]:
        if not isinstance(body, dict):
            raise Problem(400, "invalid_request", "the body must be a JSON object")
        extra = set(body) - {"pair_id", "choice", "rater", "ms", "first"}
        if extra:
            raise Problem(400, "invalid_request", f"unknown field {sorted(extra)[0]!r} "
                          "(allowed: pair_id, choice, rater, ms, first)")
        pid, choice, rater = body.get("pair_id"), body.get("choice"), body.get("rater")
        if choice not in ("a", "b", "skip"):
            raise Problem(400, "invalid_request", 'choice: "a", "b" or "skip"')
        if not isinstance(rater, str) or not RATER_RE.match(rater):
            raise Problem(400, "invalid_request", "rater: 1 to 64 characters from A-Z a-z 0-9 _ . : -")
        ms = body.get("ms")
        if ms is not None and (isinstance(ms, bool) or not isinstance(ms, int) or not 0 <= ms <= 3_600_000):
            raise Problem(400, "invalid_request", "ms: whole milliseconds from 0 to 3600000, or leave it out")
        first = body.get("first")
        if first not in (None, "a", "b"):
            raise Problem(400, "invalid_request", 'first: "a" or "b" (the item shown first), or leave it out')
        if idem is not None and (len(idem) > 128 or not idem.strip()):
            raise Problem(400, "invalid_request", "Idempotency-Key: 1 to 128 characters")
        with self.lock:
            self._job(jid)
            if not isinstance(pid, str) or self.db.execute("SELECT 1 FROM pairs WHERE job = ? AND id = ?",
                                                           (jid, pid)).fetchone() is None:
                raise Problem(404, "pair_not_found", f"pair_id: job {jid} has no pair {pid!r}")
            if idem:
                same = self.db.execute("SELECT * FROM votes WHERE job = ? AND idem = ?", (jid, idem)).fetchone()
                if same is not None:
                    if (same["pair"], same["choice"], same["rater"], same["ms"], same["first"]) == (pid, choice, rater, ms, first):
                        return 200, {"vote": self._vote_json(same)}
                    raise Problem(422, "idempotency_key_reused", "this Idempotency-Key was already used for a different "
                                  "vote; send a new key for a new vote")
            if self.db.execute("SELECT 1 FROM votes WHERE job = ? AND pair = ? AND rater = ?", (jid, pid, rater)).fetchone():
                raise Problem(409, "already_voted", f"rater {rater!r} already voted on pair {pid!r}")
            seq = self.db.execute("SELECT COALESCE(MAX(seq), 0) + 1 FROM votes WHERE job = ?", (jid,)).fetchone()[0]
            if seq > LIMITS["votes_per_job"]:
                raise Problem(409, "vote_limit_reached", f"a job takes at most {LIMITS['votes_per_job']} votes")
            self.db.execute("INSERT INTO votes (job, seq, pair, choice, rater, ms, first, at, idem) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                            (jid, seq, pid, choice, rater, ms, first, time.time(), idem))
            self.leases.get(jid, {}).get(pid, {}).pop(rater, None)
            row = self.db.execute("SELECT * FROM votes WHERE job = ? AND seq = ?", (jid, seq)).fetchone()
        self._bump()
        return 201, {"vote": self._vote_json(row)}

    @staticmethod
    def _vote_json(r: sqlite3.Row) -> dict[str, Any]:
        return {"seq": r["seq"], "pair_id": r["pair"], "choice": r["choice"], "rater": r["rater"], "ms": r["ms"],
                "first": r["first"], "at": iso(r["at"])}


# --------------------------------------------------------------------------------------------------- pages
def _csp_page(name: str, extra: dict[str, str] | None = None) -> tuple[bytes, str]:
    """A page from static/ with its inline <style> and <script> allowed by hash (no 'unsafe-inline')."""
    html = (STATIC / name).read_text(encoding="utf-8")       # universal newlines: LF only, as browsers hash it
    for key, value in (extra or {}).items():
        html = html.replace(key, value)
    hashes = {}
    for tag in ("style", "script"):
        blocks = re.findall(rf"<{tag}>(.*?)</{tag}>", html, re.S)
        hashes[tag] = " ".join("'sha256-" + b64encode(hashlib.sha256(b.encode()).digest()).decode() + "'" for b in blocks)
    script_src, style_src = hashes["script"] or "'none'", hashes["style"] or "'none'"
    csp = (f"default-src 'none'; script-src {script_src}; style-src {style_src}; "
           "img-src 'self' https: data:; media-src 'self' https:; connect-src 'self'; base-uri 'none'; "
           "form-action 'none'; frame-ancestors 'none'")
    return html.encode(), csp


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    server_version = f"unroll/{__version__}"
    service: Service
    public_url: str
    fixed_public_url = False
    host_names: frozenset[str] = frozenset()        # names (not addresses) this server answers to: --host
    public_host: tuple[str, int] | None = None      # the --public-url host and port, if one was given
    key: str | None
    quiet = False

    # ------------------------------------------------------------------ plumbing
    def log_message(self, fmt: str, *args: Any) -> None:
        if not self.quiet:
            sys.stderr.write(f"{self.address_string()} {fmt % args}\n")

    def _headers(self, status: int, ctype: str, length: int, extra: dict[str, str] | None = None) -> None:
        self.send_response(status)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(length))
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("X-Robots-Tag", "noindex, nofollow")
        self.send_header("Referrer-Policy", "no-referrer")
        for k, v in (extra or {}).items():
            self.send_header(k, v)
        self.end_headers()

    def _json(self, status: int, body: Any, extra: dict[str, str] | None = None) -> None:
        data = json.dumps(body, ensure_ascii=False).encode()
        self._headers(status, "application/json; charset=utf-8", len(data), {"Cache-Control": "no-store", **(extra or {})})
        if self.command != "HEAD":
            self.wfile.write(data)

    def _bytes(self, status: int, data: bytes, ctype: str, extra: dict[str, str] | None = None) -> None:
        self._headers(status, ctype, len(data), extra)
        if self.command != "HEAD":
            self.wfile.write(data)

    def _check_host(self) -> str:
        """Refuse a request whose Host header names some other server; return the header. A web page can point a
        name it owns at 127.0.0.1 (DNS rebinding) and then read this server as if it were its own; the Host header
        is the one thing such a request cannot fake, so only names and addresses of this server are accepted."""
        host = self.headers.get("Host") or ""
        hp = split_host(host)
        if hp is None:
            raise Problem(400, "invalid_host", "send a Host header naming this server")
        name, port = hp
        if hp == self.public_host:
            return host
        ip, ours = ip_of(name), ip_of(self.connection.getsockname()[0])
        if port == self.server.server_address[1] and (
                is_loopback_name(name) or name in self.host_names or (ip is not None and ip == ours)):
            return host
        raise Problem(421, "unknown_host", f"this server does not answer to the name {name!r}. Use its address "
                      f"(for example {self.public_url}), or start it with --public-url for another name")

    def _is_local(self) -> bool:
        """True only for a request from a program on this computer that came straight here, not through a proxy or a
        tunnel (those run on this computer too, so the socket address alone does not tell)."""
        ip = ip_of(self.client_address[0])
        if ip is None or not ip.is_loopback or any(self.headers.get(h) for h in FORWARD_HEADERS):
            return False
        hp = split_host(self.headers.get("Host") or "")
        return hp is not None and is_loopback_name(hp[0])

    def _check_origin(self, host: str) -> None:
        """API calls sent by a web page carry an Origin header; accept only this server's own pages."""
        origin = (self.headers.get("Origin") or "").lower().rstrip("/")
        if not origin:
            return
        own = {f"http://{host.lower()}"}
        if self.fixed_public_url:
            u = urlsplit(self.public_url)
            own.add(f"{u.scheme}://{u.netloc}".lower())
        if origin not in own:
            raise Problem(403, "cross_origin", "API calls from other web pages are refused")

    def _origin(self) -> str:
        """The address this client used to reach us, for links to uploaded files: the --public-url when one was
        given (e.g. a tunnel), else the request's Host header, which _check_host has accepted (a phone on Wi-Fi and
        this PC use different ones)."""
        return self.public_url if self.fixed_public_url else f"http://{self.headers['Host']}"

    def _body(self, cap: int) -> bytes:
        length = self.headers.get("Content-Length")
        if length is None or not length.isdigit():
            raise Problem(411, "length_required", "send a Content-Length header with the body")
        n = int(length)
        if n > cap:
            self.close_connection = True
            raise Problem(413, "payload_too_large", f"the body is {n} bytes, the limit here is {cap}")
        return self.rfile.read(n)

    def _json_body(self) -> Any:
        ctype = normalize_mime(self.headers.get("Content-Type"))
        if ctype != "application/json":
            raise Problem(415, "unsupported_media_type", "send JSON with Content-Type: application/json")
        raw = self._body(LIMITS["json_body_bytes"])
        try:
            return json.loads(raw.decode("utf-8") or "null")
        except (UnicodeDecodeError, json.JSONDecodeError) as e:
            raise Problem(400, "invalid_json", f"the body is not valid JSON ({e})") from None

    def _require_key(self) -> None:
        """Gate for lab calls: the API key when the server has one, else the request must come from this computer."""
        if not self.key:
            if not self._is_local():
                port = self.server.server_address[1]
                raise Problem(403, "local_only", "this server has no API key, so lab calls (create, read, list, delete "
                              f"jobs, upload, results) are accepted only from this computer (http://127.0.0.1:{port}). "
                              "To allow them from elsewhere, restart it with UNROLL_SERVE_KEY set")
            return
        auth = self.headers.get("Authorization") or ""
        given = auth[7:].strip() if auth.lower().startswith("bearer ") else ""
        if not given:
            raise Problem(401, "unauthorized", "this server needs an API key: send Authorization: Bearer <key>")
        if not hmac.compare_digest(given.encode(), self.key.encode()):
            raise Problem(401, "unauthorized", "unknown API key")

    # ------------------------------------------------------------------ routing
    def do_GET(self) -> None:
        self._route("GET")

    def do_HEAD(self) -> None:
        self._route("GET")

    def do_POST(self) -> None:
        self._route("POST")

    def do_DELETE(self) -> None:
        self._route("DELETE")

    def do_PUT(self) -> None:
        self._route("PUT")

    def do_PATCH(self) -> None:
        self._route("PATCH")

    def _route(self, method: str) -> None:
        url = urlsplit(self.path)
        path = url.path.rstrip("/") or "/"
        query = {k: v[-1] for k, v in parse_qs(url.query).items()}
        try:
            host = self._check_host()
            if path.startswith("/v1/"):
                self._check_origin(host)
            self._dispatch(method, path, query)
        except Problem as p:
            self._json(p.status, p.body())
        except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError):
            self.close_connection = True
        except Exception as e:     # a bug: say so plainly, keep serving
            sys.stderr.write(f"unroll serve: internal error on {method} {path}: {e!r}\n{traceback.format_exc()}")
            self._json(500, Problem(500, "internal", "the server failed on this request; see its console").body())

    def _dispatch(self, method: str, path: str, q: dict[str, str]) -> None:
        svc = self.service
        parts = path.strip("/").split("/") if path != "/" else []

        if method == "GET" and path == "/":
            auth = "key" if self.key else "none" if self._is_local() else "local_only"
            here = f"http://127.0.0.1:{self.server.server_address[1]}/"
            html, csp = _csp_page("index.html", {"/*QR_JS*/": (STATIC / "qr.js").read_text(encoding="utf-8"),
                                                 "__AUTH__": auth, "__LOCAL__": here})
            return self._bytes(200, html, "text/html; charset=utf-8", {"Content-Security-Policy": csp, "Cache-Control": "no-store"})
        if method == "GET" and len(parts) == 2 and parts[0] == "v":
            html, csp = _csp_page("vote.html")
            return self._bytes(200, html, "text/html; charset=utf-8", {"Content-Security-Policy": csp, "Cache-Control": "no-store"})
        if method == "GET" and path == "/robots.txt":
            return self._bytes(200, b"User-agent: *\nDisallow: /\n", "text/plain; charset=utf-8")
        if method == "GET" and path == "/favicon.ico":
            return self._bytes(204, b"", "image/x-icon")
        if not parts or parts[0] != "v1":
            raise Problem(404, "not_found", f"no route {method} {path}. The API lives under /v1 (docs/API.md); "
                          "vote pages are at /v/<job id>")

        rest = parts[1:]
        if rest == ["health"] and method == "GET":
            return self._json(200, {"ok": True, "service": "unroll", "backend": "local", "api_version": "v1",
                                    "version": __version__, "auth": "api_key" if self.key else "none", "limits": LIMITS,
                                    "time": iso(time.time())})
        if rest == ["jobs"]:
            if method == "POST":
                self._require_key()
                status, job = svc.create(self._json_body(), self.headers.get("Idempotency-Key"), self.public_url)
                return self._json(status, job, {"Location": f"/v1/jobs/{job['id']}"})
            if method == "GET":
                self._require_key()
                limit = q.get("limit", "20")
                if not limit.isdigit() or not 1 <= int(limit) <= LIMITS["list_limit_max"]:
                    raise Problem(400, "invalid_request", f"limit: 1 to {LIMITS['list_limit_max']}")
                return self._json(200, svc.list(int(limit), q.get("cursor"), self.public_url))
            raise Problem(405, "method_not_allowed", "use GET or POST on /v1/jobs")
        if len(rest) >= 2 and rest[0] == "jobs":
            jid, tail = rest[1], rest[2:]
            if tail == [] and method == "GET":
                self._require_key()
                return self._json(200, svc.get(jid, q.get("include") == "pairs", self.public_url, self._origin()))
            if tail == [] and method == "DELETE":
                self._require_key()
                return self._json(200, svc.delete(jid))
            if tail == ["pairs"] and method == "POST":
                self._require_key()
                return self._json(201, svc.add_pairs(jid, self._json_body(), self.public_url))
            if tail == ["media"] and method == "POST":
                self._require_key()
                status, body = svc.upload(jid, self.headers.get("Content-Type"), self._body(LIMITS["media_bytes"]))
                return self._json(status, body)
            if len(tail) == 2 and tail[0] == "media" and method == "GET":
                data, mime = svc.media(jid, tail[1])
                return self._bytes(200, data, mime, {"Cache-Control": "private, max-age=3600",
                                                     "Content-Security-Policy": "default-src 'none'; sandbox"})
            if tail == ["results"] and method == "GET":
                self._require_key()
                return self._json(200, svc.results(jid))
            if tail == ["votes"] and method == "GET":
                self._require_key()
                after, wait, limit = self._int(q, "after", 0, 0, 10**9), self._int(q, "wait", 0, 0, LIMITS["long_poll_seconds"]), \
                    self._int(q, "limit", 500, 1, 1000)
                return self._json(200, svc.votes(jid, after, wait, limit))
            if tail == ["stream"] and method == "GET":
                self._require_key()
                last_id = self.headers.get("Last-Event-ID") or ""
                return self._sse(jid, self._int(q, "after", int(last_id) if last_id.isdigit() else 0, 0, 10**9))
            if tail == ["next"] and method == "GET":
                return self._json(200, svc.next_pair(jid, q.get("rater", ""), self._origin()))
            if tail == ["votes"] and method == "POST":
                status, body = svc.vote(jid, self._json_body(), self.headers.get("Idempotency-Key"))
                return self._json(status, body)
            known = {(): "GET, DELETE", ("pairs",): "POST", ("media",): "POST", ("results",): "GET", ("votes",): "GET, POST",
                     ("stream",): "GET", ("next",): "GET"}
            allowed = known.get(tuple(tail)) or ("GET" if len(tail) == 2 and tail[0] == "media" else None)
            if allowed:
                raise Problem(405, "method_not_allowed", f"{method} is not allowed here; use {allowed}")
        raise Problem(404, "not_found", f"no route {method} {path} (see docs/API.md)")

    @staticmethod
    def _int(q: dict[str, str], name: str, default: int, lo: int, hi: int) -> int:
        v = q.get(name)
        if v is None:
            return default
        if not v.isdigit() or not lo <= int(v) <= hi:
            raise Problem(400, "invalid_request", f"{name}: a whole number from {lo} to {hi}")
        return int(v)

    def _sse(self, jid: str, after: int) -> None:
        """Server-sent events: one "vote" event per vote (id = seq), a ": ping" comment every 15 s, and a final
        "complete" event once every pair has its votes. Resumes from ?after= or the Last-Event-ID header."""
        self.service.results(jid)             # 404 before any header is sent
        self.close_connection = True
        self.send_response(200)
        for k, v in (("Content-Type", "text/event-stream; charset=utf-8"), ("Cache-Control", "no-store"),
                     ("X-Content-Type-Options", "nosniff"), ("X-Robots-Tag", "noindex, nofollow"), ("Connection", "close")):
            self.send_header(k, v)
        self.end_headers()
        if self.command == "HEAD":            # the headers a GET would get, and no stream
            return
        self.wfile.write(b"retry: 3000\n\n")
        self.wfile.flush()
        while True:
            try:
                page = self.service.votes(jid, after, 15, 500)
            except Problem:                   # deleted or expired while we watched
                self.wfile.write(b'event: gone\ndata: {"reason": "deleted or expired"}\n\n')
                self.wfile.flush()
                return
            for v in page["votes"]:
                self.wfile.write(f"id: {v['seq']}\nevent: vote\ndata: {json.dumps(v)}\n\n".encode())
            after = page["next_after"]
            if not page["votes"]:
                self.wfile.write(b": ping\n\n")
            self.wfile.flush()
            if page["status"] == "complete" and not page["has_more"]:
                self.wfile.write(f"event: complete\ndata: {json.dumps({'votes_total': page['votes_total']})}\n\n".encode())
                self.wfile.flush()
                return


class _Server(ThreadingHTTPServer):
    daemon_threads = True
    # On Windows SO_REUSEADDR lets a second server take a port that is already in use: never do that.
    allow_reuse_address = os.name != "nt"


def lan_ip() -> str:
    """This computer's address on the local network (no packet is sent), or 127.0.0.1."""
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        s.connect(("10.255.255.255", 1))
        return str(s.getsockname()[0])
    except OSError:
        return "127.0.0.1"
    finally:
        s.close()


def make_server(host: str = "0.0.0.0", port: int = 8800, data_dir: str | Path = "unroll-data",
                public_url: str | None = None, key: str | None = None, quiet: bool = False) -> ThreadingHTTPServer:
    """Build (but do not start) the local server. Call .serve_forever() on the result, .shutdown() to stop.
    port=0 takes a free port; server.server_address[1] says which."""
    if public_url is not None:
        u = urlsplit(public_url)
        if u.scheme not in ("http", "https") or not u.hostname:
            raise ValueError(f"public_url must be an http:// or https:// address, got {public_url!r}")
    handler = type("BoundHandler", (Handler,), {"service": None, "key": key or None, "quiet": quiet})
    server = _Server((host, port), handler)            # take the port first: a failed start leaves no data folder
    port = server.server_address[1]
    handler.fixed_public_url = public_url is not None   # type: ignore[attr-defined]
    if public_url is None:
        shown = lan_ip() if host in ("0.0.0.0", "", "::") else ("127.0.0.1" if host in ("localhost",) else host)
        public_url = f"http://{shown}:{port}"
    else:
        u = urlsplit(public_url)
        handler.public_host = (u.hostname.lower(), u.port or (443 if u.scheme == "https" else 80))  # type: ignore
    handler.public_url = public_url.rstrip("/")         # type: ignore[attr-defined]
    handler.host_names = frozenset() if ip_of(host) is not None or host in ("", "localhost") \
        else frozenset({host.lower()})                  # type: ignore[attr-defined]
    try:
        handler.service = Service(Path(data_dir))       # type: ignore[attr-defined]
    except BaseException:
        server.server_close()
        raise
    return server
