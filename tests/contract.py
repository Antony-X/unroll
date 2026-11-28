"""The API contract: one test suite that every server must pass, the local `unroll serve` and the hosted Worker alike.

A subclass sets `base_url` and `api_key` (in setUpClass) and mixes this into unittest.TestCase:
tests/test_local_api.py runs it against a local server, tests/test_hosted.py against the hosted API or a local
`wrangler dev` when UNROLL_API_KEY is set.

Votes here are cast through the API by clearly named test raters ("test-rater-..."), only in test code. Every job a
test makes is deleted at the end of the test.
"""
from __future__ import annotations

import base64
import hashlib
import json
import re
import threading
import time
import urllib.error
import urllib.request
import uuid
from typing import Any

from tests._support import DEMO_IMG, wav_tone

import unroll
from unroll import stats
from unroll.server import LIMITS

UA = "unroll-tests/" + unroll.__version__
PNG_A = (DEMO_IMG / "train12_p0.png").read_bytes()
PNG_B = (DEMO_IMG / "train12_p1.png").read_bytes()


class ApiContract:
    base_url: str = ""
    api_key: str | None = None
    backend: str = ""

    # ------------------------------------------------------------------ helpers
    def setUp(self) -> None:
        self.client = unroll.Client(self.base_url, self.api_key, timeout=20, retries=2)
        self.jobs: list[unroll.Job] = []

    def tearDown(self) -> None:
        for job in self.jobs:
            try:
                job.delete()
            except unroll.NotFoundError:
                pass

    def judge(self, *args: Any, **kw: Any) -> unroll.Job:
        job = self.client.judge(*args, **kw)
        self.jobs.append(job)
        return job

    def raw(self, method: str, path: str, body: Any = None, *, data: bytes | None = None, ctype: str | None = None,
            headers: dict[str, str] | None = None, key: bool = True) -> tuple[int, dict[str, str], Any]:
        """A request without the SDK: (status, headers, JSON or bytes). Never raises on HTTP errors."""
        # Cloudflare's browser check refuses urllib's default User-Agent (error 1010) on workers.dev; the SDK
        # sends its own, so these raw requests do too.
        hdrs = {"User-Agent": UA, **(headers or {})}
        if key and self.api_key:
            hdrs["Authorization"] = "Bearer " + self.api_key
        if body is not None:
            data, ctype = json.dumps(body).encode(), "application/json"
        if ctype:
            hdrs["Content-Type"] = ctype
        req = urllib.request.Request(self.base_url + path, data=data, method=method, headers=hdrs)
        try:
            with urllib.request.urlopen(req, timeout=30) as r:
                status, h, raw = r.status, {k.lower(): v for k, v in r.headers.items()}, r.read()
        except urllib.error.HTTPError as e:
            status, h, raw = e.code, {k.lower(): v for k, v in e.headers.items()}, e.read()
        if h.get("content-type", "").startswith("application/json"):
            return status, h, json.loads(raw.decode() or "null")
        return status, h, raw

    def assertProblem(self, result: tuple[int, dict[str, str], Any], status: int, code: str) -> None:
        got_status, _, body = result
        self.assertEqual(got_status, status, body)
        self.assertIsInstance(body, dict, body)
        self.assertEqual(set(body), {"error"}, body)
        self.assertEqual(body["error"]["code"], code, body)
        self.assertEqual(body["error"]["status"], status)
        self.assertTrue(body["error"]["message"])

    def drain(self, job: unroll.Job, rater: str, choose: Any) -> list[unroll.Ballot]:
        """Vote as `rater` until nothing is left for them; choose(ballot) gives "a", "b" or "skip"."""
        seen = []
        for _ in range(100):
            ballot = job.next_pair(rater)
            if ballot is None:
                return seen
            seen.append(ballot)
            job.vote(ballot.pair_id, choose(ballot), rater, ms=800, first=ballot.order[0])
        self.fail("next_pair never ran out")

    # ------------------------------------------------------------------ the contract
    def test_health(self) -> None:
        h = self.client.health()
        self.assertTrue(h["ok"])
        self.assertEqual(h["api_version"], "v1")
        self.assertEqual(h["version"], unroll.__version__)
        self.assertEqual(h["backend"], self.backend)
        self.assertEqual(h["limits"], LIMITS)          # both servers enforce the same numbers

    def test_text_job_votes_results_and_stats(self) -> None:
        pairs = [{"id": "greeting", "a": "Hi! How can I help you today?", "b": "State your problem.",
                  "metadata": {"prompt": 7}},
                 ("Refund done, 3 to 5 days.", "Refunded. It will show up in 3 to 5 working days. Sorry!")]
        job = self.judge(pairs, ask="Which reply is kinder?", votes_per_pair=3, metadata={"step": 12})
        self.assertTrue(job.id.startswith("j_"))
        self.assertTrue(job.vote_url.endswith("/v/" + job.id))
        st = job.status()
        self.assertEqual((st.state, st.pairs, st.votes, st.votes_per_pair), ("open", 2, 0, 3))
        self.assertEqual(st.metadata, {"step": 12})
        self.assertEqual(self.client.get_job(job.id).ask, "Which reply is kinder?")
        stored = job.pairs()
        self.assertEqual([p["id"] for p in stored], ["greeting", "p1"])
        self.assertEqual(stored[0]["a"], {"type": "text", "text": "Hi! How can I help you today?"})
        self.assertEqual(stored[0]["metadata"], {"prompt": 7})

        # three test raters: two pick A everywhere, one picks B everywhere
        for rater, pick in (("test-rater-1", "a"), ("test-rater-2", "a"), ("test-rater-3", "b")):
            ballots = self.drain(job, rater, lambda b, pick=pick: pick)
            self.assertEqual(sorted(b.pair_id for b in ballots), ["greeting", "p1"])     # each pair once
            for b in ballots:
                self.assertIn(tuple(b.order), (("a", "b"), ("b", "a")))
                self.assertEqual(b.ask, "Which reply is kinder?")
        res = job.results()
        self.assertTrue(res.complete)
        self.assertEqual((res.votes, res.skips, res.last_seq), (6, 0, 6))
        for p in res:
            self.assertEqual((p.votes_a, p.votes_b, p.votes, p.winner, p.complete), (2, 1, 3, "a", True))
            self.assertAlmostEqual(p.p_a_better, stats.p_a_better(2, 1), places=12)
            self.assertAlmostEqual(p.p_a_better, 0.6875, places=12)       # P(Bin(4, 1/2) <= 2) = 11/16
            self.assertAlmostEqual(p.confidence, 0.6875, places=12)
            lo, hi = stats.wilson_interval(2, 3)
            self.assertAlmostEqual(p.interval_a[0], lo, places=12)
            self.assertAlmostEqual(p.interval_a[1], hi, places=12)
            self.assertAlmostEqual(p.share_a or 0, 2 / 3, places=12)
        self.assertEqual(res["greeting"].metadata, {"prompt": 7})
        self.assertEqual(res.winners, {"greeting": "a", "p1": "a"})
        self.assertIsNone(job.next_pair("test-rater-4"))                    # complete: nothing left for anyone
        _, _, nxt = self.raw("GET", f"/v1/jobs/{job.id}/next?rater=test-rater-4", key=False)
        self.assertEqual(nxt["reason"], "job_complete")

        votes = list(job.stream(timeout=5))
        self.assertEqual([v.seq for v in votes], [1, 2, 3, 4, 5, 6])
        self.assertEqual({v.rater for v in votes}, {"test-rater-1", "test-rater-2", "test-rater-3"})
        self.assertTrue(all(v.ms == 800 and v.first in ("a", "b") and v.at is not None for v in votes))
        self.assertTrue(job.wait(timeout=5).complete)

    def test_media_upload_and_serving(self) -> None:
        wav = wav_tone(440)
        job = self.judge([(PNG_A, PNG_B), (unroll.Audio(wav), unroll.Audio(wav_tone(660))),
                          (unroll.Image("https://example.com/a.png"), "a caption instead")],
                         ask="Which is better?", votes_per_pair=1)
        pairs = job.pairs()
        self.assertEqual(pairs[0]["a"]["type"], "image")
        self.assertIn("media_id", pairs[0]["a"])
        self.assertEqual(pairs[1]["a"]["type"], "audio")
        self.assertEqual(pairs[2]["a"], {"type": "image", "url": "https://example.com/a.png"})
        status, headers, body = self.raw("GET", f"/v1/jobs/{job.id}/media/{pairs[0]['a']['media_id']}", key=False)
        self.assertEqual(status, 200)
        self.assertEqual(body, PNG_A)
        self.assertEqual(headers["content-type"], "image/png")
        self.assertIn("sandbox", headers.get("content-security-policy", ""))
        self.assertEqual(headers.get("x-content-type-options"), "nosniff")
        status, headers, body = self.raw("GET", f"/v1/jobs/{job.id}/media/{pairs[1]['a']['media_id']}", key=False)
        self.assertEqual((status, headers["content-type"], body), (200, "audio/wav", wav))
        # the same bytes again: the same media id (an upload is safe to retry)
        s1, _, up1 = self.raw("POST", f"/v1/jobs/{job.id}/media", data=PNG_A, ctype="image/png")
        self.assertEqual(s1, 200)
        self.assertEqual(up1["media_id"], pairs[0]["a"]["media_id"])
        # a file that is not what it says, and a type that is never accepted
        self.assertProblem(self.raw("POST", f"/v1/jobs/{job.id}/media", data=b"<svg></svg>", ctype="image/svg+xml"),
                           415, "unsupported_media_type")
        self.assertProblem(self.raw("POST", f"/v1/jobs/{job.id}/media", data=b"GIF89a....", ctype="image/png"),
                           415, "unsupported_media_type")
        # the next pair for a rater carries an absolute URL for uploaded files
        ballot = job.next_pair("test-rater-media")
        assert ballot is not None
        for item in (ballot.a, ballot.b):
            if "media_id" in item:
                self.assertTrue(item["url"].startswith(("http://", "https://")))

    def test_rater_rules_skip_duplicates_and_idempotency(self) -> None:
        job = self.judge([("one", "two"), ("three", "four")], votes_per_pair=2)
        b = job.next_pair("test-rater-1")
        assert b is not None
        v = job.vote(b.pair_id, "skip", "test-rater-1")
        self.assertEqual(v.choice, "skip")
        with self.assertRaises(unroll.ConflictError) as cm:
            job.vote(b.pair_id, "a", "test-rater-1")
        self.assertEqual(cm.exception.code, "already_voted")
        # a retried request (same Idempotency-Key) returns the stored vote instead of a conflict
        other = "p2" if b.pair_id == "p1" else "p1"
        body = {"pair_id": other, "choice": "b", "rater": "test-rater-1"}
        key = {"Idempotency-Key": uuid.uuid4().hex}
        s1, _, first = self.raw("POST", f"/v1/jobs/{job.id}/votes", body, headers=key, key=False)
        s2, _, again = self.raw("POST", f"/v1/jobs/{job.id}/votes", body, headers=key, key=False)
        self.assertEqual((s1, s2), (201, 200))
        self.assertEqual(first["vote"]["seq"], again["vote"]["seq"])
        # the same key with a different vote is refused, not taken as a repeat of the first
        self.assertProblem(self.raw("POST", f"/v1/jobs/{job.id}/votes", {**body, "choice": "a"}, headers=key, key=False),
                           422, "idempotency_key_reused")
        self.assertProblem(self.raw("POST", f"/v1/jobs/{job.id}/votes", {**body, "pair_id": b.pair_id}, headers=key,
                                    key=False), 422, "idempotency_key_reused")
        self.assertIsNone(job.next_pair("test-rater-1"))         # voted or skipped everything
        _, _, nxt = self.raw("GET", f"/v1/jobs/{job.id}/next?rater=test-rater-1", key=False)
        self.assertEqual(nxt["reason"], "rater_done")
        self.assertEqual(nxt["rater_votes"], 2)
        res = job.results()
        self.assertEqual((res.votes, res.skips), (1, 1))
        self.assertEqual(res[b.pair_id].skips, 1)
        self.assertEqual(res[b.pair_id].votes, 0)
        self.assertIsNone(res[b.pair_id].winner)
        self.assertEqual(res[b.pair_id].confidence, 0.5)
        self.assertEqual(res[other].winner, "b")
        # bad votes
        self.assertProblem(self.raw("POST", f"/v1/jobs/{job.id}/votes", {"pair_id": "nope", "choice": "a", "rater": "t"},
                                    key=False), 404, "pair_not_found")
        self.assertProblem(self.raw("POST", f"/v1/jobs/{job.id}/votes", {"pair_id": "p1", "choice": "c", "rater": "t"},
                                    key=False), 400, "invalid_request")
        self.assertProblem(self.raw("POST", f"/v1/jobs/{job.id}/votes", {"pair_id": "p1", "choice": "a", "rater": "has space"},
                                    key=False), 400, "invalid_request")
        self.assertProblem(self.raw("POST", f"/v1/jobs/{job.id}/votes", {"pair_id": "p1", "choice": "a", "rater": "t", "x": 1},
                                    key=False), 400, "invalid_request")
        self.assertProblem(self.raw("GET", f"/v1/jobs/{job.id}/next?rater=", key=False), 400, "invalid_request")

    def test_an_idempotency_key_is_bound_to_its_body(self) -> None:
        key = {"Idempotency-Key": "test-" + uuid.uuid4().hex}
        body = {"ask": "Bound?", "votes_per_pair": 1, "pairs": [{"id": "p1", "a": {"type": "text", "text": "a"},
                                                                 "b": {"type": "text", "text": "b"}}]}
        s1, _, made = self.raw("POST", "/v1/jobs", body, headers=key)
        self.assertEqual(s1, 201, made)
        try:
            s2, _, again = self.raw("POST", "/v1/jobs", body, headers=key)                     # a retry
            self.assertEqual((s2, again["id"]), (200, made["id"]))
            same_meaning = {"pairs": body["pairs"], "votes_per_pair": 1, "ask": "Bound?"}      # keys in another order
            s3, _, again = self.raw("POST", "/v1/jobs", same_meaning, headers=key)
            self.assertEqual((s3, again["id"]), (200, made["id"]))
            self.assertProblem(self.raw("POST", "/v1/jobs", {**body, "ask": "Another job?"}, headers=key),
                               422, "idempotency_key_reused")
        finally:
            self.raw("DELETE", f"/v1/jobs/{made['id']}")
        # once its job is gone, the key makes a new job
        s4, _, fresh = self.raw("POST", "/v1/jobs", {**body, "ask": "After the delete?"}, headers=key)
        self.assertEqual(s4, 201, fresh)
        self.assertNotEqual(fresh["id"], made["id"])
        self.raw("DELETE", f"/v1/jobs/{fresh['id']}")

    def test_long_poll_wakes_on_a_vote_and_sse_streams(self) -> None:
        job = self.judge([("left", "right")], votes_per_pair=2)
        got: dict[str, Any] = {}

        def waiter() -> None:
            t0 = time.monotonic()
            got["votes"], got["next"], got["state"] = job.votes(after=0, wait=15)
            got["seconds"] = time.monotonic() - t0
        th = threading.Thread(target=waiter)
        th.start()
        time.sleep(1.0)
        job.vote("p1", "a", "test-rater-1", ms=1200)
        th.join(timeout=20)
        self.assertFalse(th.is_alive())
        self.assertEqual([v.rater for v in got["votes"]], ["test-rater-1"])
        self.assertEqual(got["next"], 1)
        self.assertLess(got["seconds"], 10)                      # woke on the vote, not at the 15 s timeout

        # server-sent events: the backlog, a live vote, then "complete" once the pair has its 2 votes
        req = urllib.request.Request(f"{self.base_url}/v1/jobs/{job.id}/stream",
                                     headers={"User-Agent": UA, **({"Authorization": "Bearer " + self.api_key} if self.api_key else {})})
        events: list[tuple[str, str]] = []
        with urllib.request.urlopen(req, timeout=30) as r:
            self.assertTrue(r.headers["Content-Type"].startswith("text/event-stream"))
            threading.Timer(1.0, lambda: job.vote("p1", "b", "test-rater-2")).start()
            event, data = "message", ""
            for raw_line in r:
                line = raw_line.decode().rstrip("\r\n")
                if line.startswith("event:"):
                    event = line[6:].strip()
                elif line.startswith("data:"):
                    data = line[5:].strip()
                elif line == "" and data:
                    events.append((event, data))
                    if event == "complete":
                        break
                    event, data = "message", ""
        kinds = [e for e, _ in events]
        self.assertEqual(kinds, ["vote", "vote", "complete"])
        self.assertEqual([json.loads(d)["rater"] for e, d in events if e == "vote"], ["test-rater-1", "test-rater-2"])

    def test_head_on_the_vote_stream_sends_headers_only(self) -> None:
        job = self.judge([("up", "down")], votes_per_pair=1)
        t0 = time.monotonic()
        status, headers, body = self.raw("HEAD", f"/v1/jobs/{job.id}/stream")
        self.assertEqual((status, body), (200, b""))
        self.assertTrue(headers["content-type"].startswith("text/event-stream"))
        self.assertLess(time.monotonic() - t0, 10)

    def test_wait_timeout_and_min_votes(self) -> None:
        job = self.judge([("x", "y")], votes_per_pair=2)
        with self.assertRaises(unroll.WaitTimeout) as cm:
            job.wait(timeout=1.5)
        self.assertIsInstance(cm.exception, TimeoutError)
        self.assertEqual(cm.exception.results.votes, 0)
        t0 = time.monotonic()                      # stream() does not raise at its timeout: the loop just ends
        self.assertEqual(list(job.stream(timeout=1.5)), [])
        self.assertLess(time.monotonic() - t0, 15)
        with self.assertRaises(ValueError):
            job.wait(min_votes=3)
        job.vote("p1", "a", "test-rater-1")
        self.assertEqual(job.wait(min_votes=1, timeout=10)["p1"].votes, 1)

    def test_add_pairs_and_retries(self) -> None:
        job = self.judge([("a1", "b1")], votes_per_pair=1)
        self.assertEqual(job.add_pairs([("a2", "b2"), {"id": "named", "a": "a3", "b": "b3"}]), 2)
        self.assertEqual([p["id"] for p in job.pairs()], ["p1", "p2", "named"])
        # the same pair again is "unchanged"; the same id with other content is a conflict
        s, _, out = self.raw("POST", f"/v1/jobs/{job.id}/pairs",
                             {"pairs": [{"id": "named", "a": {"type": "text", "text": "a3"}, "b": {"type": "text", "text": "b3"}}]})
        self.assertEqual((s, out["added"], out["unchanged"], out["pairs_total"]), (201, 0, 1, 3))
        self.assertProblem(self.raw("POST", f"/v1/jobs/{job.id}/pairs",
                                    {"pairs": [{"id": "named", "a": {"type": "text", "text": "changed"},
                                                "b": {"type": "text", "text": "b3"}}]}), 409, "duplicate_pair_id")
        # an idempotent create: the same key gives the same job
        key = {"Idempotency-Key": uuid.uuid4().hex}
        s1, _, j1 = self.raw("POST", "/v1/jobs", {"ask": "Same?", "pairs": []}, headers=key)
        s2, _, j2 = self.raw("POST", "/v1/jobs", {"ask": "Same?", "pairs": []}, headers=key)
        self.jobs.append(self.client.get_job(j1["id"]))
        self.assertEqual((s1, s2), (201, 200))
        self.assertEqual(j1["id"], j2["id"])
        s, _, nxt = self.raw("GET", f"/v1/jobs/{j1['id']}/next?rater=test-rater-1", key=False)
        self.assertEqual((s, nxt["reason"], nxt["pair"]), (200, "no_pairs", None))

    def test_validation_errors(self) -> None:
        bad_item = {"ask": "Q?", "pairs": [{"a": {"type": "image", "url": "http://insecure.example/a.png"},
                                            "b": {"type": "text", "text": "b"}}]}
        self.assertProblem(self.raw("POST", "/v1/jobs", bad_item), 400, "invalid_request")
        self.assertProblem(self.raw("POST", "/v1/jobs", {"ask": "x" * (LIMITS["ask_chars"] + 1)}), 400, "invalid_request")
        self.assertProblem(self.raw("POST", "/v1/jobs", {"ask": "Q?", "votes_per_pair": 0}), 400, "invalid_request")
        self.assertProblem(self.raw("POST", "/v1/jobs", {"ask": "Q?", "colour": "red"}), 400, "invalid_request")
        self.assertProblem(self.raw("POST", "/v1/jobs", {"pairs": [{"a": {"type": "text", "text": "x"}}]}), 400, "invalid_request")
        self.assertProblem(self.raw("POST", "/v1/jobs", {"pairs": [{"a": {"type": "image", "media_id": "m_x"},
                                                                    "b": {"type": "text", "text": "x"}}]}), 400, "invalid_request")
        many = {"pairs": [{"a": {"type": "text", "text": "a"}, "b": {"type": "text", "text": "b"}}] * (LIMITS["pairs_per_request"] + 1)}
        self.assertProblem(self.raw("POST", "/v1/jobs", many), 413, "too_many_pairs")
        self.assertProblem(self.raw("POST", "/v1/jobs", data=b"{not json", ctype="application/json"), 400, "invalid_json")
        self.assertProblem(self.raw("POST", "/v1/jobs", data=b"ask=x", ctype="application/x-www-form-urlencoded"),
                           415, "unsupported_media_type")
        self.assertProblem(self.raw("GET", "/v1/jobs/j_aaaaaaaaaaaaaaaa"), 404, "not_found")
        self.assertProblem(self.raw("GET", "/v1/jobs/not-a-job"), 404, "not_found")
        self.assertProblem(self.raw("GET", "/v1/nowhere"), 404, "not_found")
        self.assertProblem(self.raw("PUT", "/v1/jobs"), 405, "method_not_allowed")
        with self.assertRaises(unroll.InvalidRequestError) as cm:
            self.client.judge([("a", "b")], votes_per_pair=1000)
        self.assertEqual(cm.exception.status, 400)
        self.assertIn("votes_per_pair", cm.exception.message)

    def test_list_delete_and_vote_page(self) -> None:
        job = self.judge([("a", "b")], ask="Listed?")
        self.assertIn(job.id, [j.id for j in self.client.list_jobs()])
        status, headers, page = self.raw("GET", f"/v/{job.id}", key=False)
        self.assertEqual(status, 200)
        self.assertTrue(headers["content-type"].startswith("text/html"))
        self.assertIn(b"noindex", page)
        self.assertIn("noindex", headers.get("x-robots-tag", ""))
        csp = headers.get("content-security-policy", "")
        self.assertIn("script-src 'sha256-", csp)
        self.assertNotIn("unsafe-inline", csp)
        # every inline script and style must be allowed by its hash, computed as a browser does: after the HTML
        # parser has turned CRLF into LF (a mismatch leaves the page blank, with no error a test would see)
        html = page.decode("utf-8").replace("\r\n", "\n").replace("\r", "\n")
        for tag, directive in (("script", "script-src"), ("style", "style-src")):
            allowed = csp.split(directive, 1)[1].split(";", 1)[0]
            blocks = re.findall(rf"<{tag}>(.*?)</{tag}>", html, re.S)
            self.assertTrue(blocks)
            for block in blocks:
                digest = base64.b64encode(hashlib.sha256(block.encode()).digest()).decode()
                self.assertIn(f"'sha256-{digest}'", allowed, f"an inline {tag} is not allowed by the CSP")
        status, _, robots = self.raw("GET", "/robots.txt", key=False)
        self.assertEqual((status, robots), (200, b"User-agent: *\nDisallow: /\n"))
        job.delete()
        self.assertProblem(self.raw("GET", f"/v1/jobs/{job.id}"), 404, "not_found")
        self.assertProblem(self.raw("GET", f"/v1/jobs/{job.id}/next?rater=test-rater-1", key=False), 404, "not_found")
        self.assertProblem(self.raw("POST", f"/v1/jobs/{job.id}/votes", {"pair_id": "p1", "choice": "a", "rater": "t"},
                                    key=False), 404, "not_found")
        self.assertNotIn(job.id, [j.id for j in self.client.list_jobs()])
        with self.assertRaises(unroll.NotFoundError):          # a second, fresh DELETE finds nothing
            job.delete()
