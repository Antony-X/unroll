"""Unit tests of the client against a scripted fake server: errors, retries, headers, defaults, pair ids, and the
clean-up of a half-made job. No real Unroll server is involved."""
from __future__ import annotations

import json
import os
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any
from unittest import mock

from tests._support import free_port

import unroll
from unroll.client import _resolve

JOB = {"id": "j_aaaaaaaaaaaaaaaa", "ask": "Q?", "status": "open", "votes_per_pair": 3, "pairs_total": 0,
       "pairs_complete": 0, "votes": 0, "skips": 0, "created_at": "2026-11-28T00:00:00.000Z",
       "expires_at": "2026-12-05T00:00:00.000Z", "vote_url": "http://x/v/j_aaaaaaaaaaaaaaaa", "metadata": {}}


class FakeServer:
    """Answers from a script: {(method, path): [(status, body, headers), ...]}; the last answer repeats."""

    def __init__(self) -> None:
        self.script: dict[tuple[str, str], list[tuple[int, Any, dict[str, str]]]] = {}
        self.seen: list[dict[str, Any]] = []
        fake = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *a: Any) -> None:
                pass

            def handle_one(self) -> None:
                path = self.path.split("?")[0]
                n = int(self.headers.get("Content-Length") or 0)
                fake.seen.append({"method": self.command, "path": self.path, "headers": dict(self.headers),
                                  "body": self.rfile.read(n) if n else b""})
                answers = fake.script.get((self.command, path)) or [(404, {"error": {"code": "not_found",
                                                                                     "message": "no route"}}, {})]
                status, body, headers = answers.pop(0) if len(answers) > 1 else answers[0]
                raw = body if isinstance(body, bytes) else json.dumps(body).encode()
                self.send_response(status)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(raw)))
                for k, v in headers.items():
                    self.send_header(k, v)
                self.end_headers()
                self.wfile.write(raw)

            do_GET = do_POST = do_DELETE = handle_one

        self.httpd = ThreadingHTTPServer(("127.0.0.1", free_port()), Handler)
        self.url = f"http://127.0.0.1:{self.httpd.server_address[1]}"
        threading.Thread(target=self.httpd.serve_forever, daemon=True).start()

    def close(self) -> None:
        self.httpd.shutdown()
        self.httpd.server_close()

    def calls(self, method: str, path: str) -> int:
        return sum(1 for s in self.seen if s["method"] == method and s["path"].split("?")[0] == path)


class ClientAgainstFakeServer(unittest.TestCase):
    def setUp(self) -> None:
        self.fake = FakeServer()
        self.client = unroll.Client(self.fake.url, "test-key", timeout=5, retries=2, backoff=0.01)

    def tearDown(self) -> None:
        self.fake.close()

    def test_errors_are_typed_and_keep_the_server_message(self) -> None:
        cases = [(400, unroll.InvalidRequestError), (401, unroll.AuthenticationError), (403, unroll.PermissionDeniedError),
                 (404, unroll.NotFoundError), (409, unroll.ConflictError), (413, unroll.InvalidRequestError),
                 (500, unroll.ServerError)]
        for status, cls in cases:
            self.fake.script[("GET", "/v1/jobs/j_aaaaaaaaaaaaaaaa")] = [
                (status, {"error": {"code": "some_code", "message": "what went wrong", "status": status, "field": "x"}}, {})]
            with self.assertRaises(cls) as cm:
                self.client.get_job("j_aaaaaaaaaaaaaaaa")
            e = cm.exception
            self.assertIsInstance(e, unroll.APIError)
            self.assertIsInstance(e, unroll.UnrollError)
            self.assertEqual((e.status, e.code, e.message, e.details), (status, "some_code", "what went wrong", {"field": "x"}))
            self.assertIn("what went wrong", str(e))
            self.assertIn("/v1/jobs/j_aaaaaaaaaaaaaaaa", str(e))

    def test_tap_server_errors_and_bodies_that_are_not_json(self) -> None:
        self.fake.script[("GET", "/v1/health")] = [(400, {"error": "bad rater"}, {})]
        with self.assertRaises(unroll.InvalidRequestError) as cm:
            self.client.health()
        self.assertEqual(cm.exception.message, "bad rater")
        self.fake.script[("GET", "/v1/health")] = [(403, b"error code: 1010", {})]
        with self.assertRaises(unroll.PermissionDeniedError) as cm:
            self.client.health()
        self.assertEqual((cm.exception.code, cm.exception.message), ("http_403", "error code: 1010"))

    def test_get_is_retried_on_503_and_429_honouring_retry_after(self) -> None:
        busy = (503, {"error": {"code": "busy", "message": "try again"}}, {"Retry-After": "0"})
        self.fake.script[("GET", "/v1/health")] = [busy, (429, {"error": {"code": "rate_limited", "message": "slow"}},
                                                           {"Retry-After": "0"}), (200, {"ok": True}, {})]
        self.assertEqual(self.client.health(), {"ok": True})
        self.assertEqual(self.fake.calls("GET", "/v1/health"), 3)

    def test_retries_run_out(self) -> None:
        self.fake.script[("GET", "/v1/health")] = [(429, {"error": {"code": "rate_limited", "message": "slow"}},
                                                    {"Retry-After": "0"})]
        with self.assertRaises(unroll.RateLimitError) as cm:
            self.client.health()
        self.assertEqual(cm.exception.retry_after, 0.0)
        self.assertEqual(self.fake.calls("GET", "/v1/health"), 3)                 # 1 + retries=2

    def test_a_plain_post_is_not_retried(self) -> None:
        job = unroll.Job(self.client, JOB)
        self.fake.script[("POST", "/v1/jobs/j_aaaaaaaaaaaaaaaa/pairs")] = [(503, {"error": {"code": "busy", "message": "x"}}, {})]
        with self.assertRaises(unroll.ServerError):
            self.client._http.request("POST", job._path + "/pairs", json_body={"pairs": []})
        self.assertEqual(self.fake.calls("POST", "/v1/jobs/j_aaaaaaaaaaaaaaaa/pairs"), 1)

    def test_votes_and_job_creation_are_retried_with_one_idempotency_key(self) -> None:
        busy = (503, {"error": {"code": "busy", "message": "x"}}, {"Retry-After": "0"})
        vote = {"vote": {"seq": 1, "pair_id": "p1", "choice": "a", "rater": "test-rater-1", "ms": None, "first": None,
                         "at": "2026-11-28T00:00:00.000Z"}}
        self.fake.script[("POST", "/v1/jobs/j_aaaaaaaaaaaaaaaa/votes")] = [busy, (201, vote, {})]
        unroll.Job(self.client, JOB).vote("p1", "a", "test-rater-1")
        keys = [s["headers"].get("Idempotency-Key") for s in self.fake.seen if s["path"].endswith("/votes")]
        self.assertEqual(len(keys), 2)
        self.assertTrue(keys[0])
        self.assertEqual(keys[0], keys[1])
        self.fake.script[("POST", "/v1/jobs")] = [busy, (201, {**JOB, "pairs_total": 1}, {})]
        self.client.judge([("a", "b")])
        keys = [s["headers"].get("Idempotency-Key") for s in self.fake.seen if s["path"] == "/v1/jobs"]
        self.assertEqual(len(keys), 2)
        self.assertEqual(keys[0], keys[1])

    def test_a_retried_delete_that_finds_nothing_is_done(self) -> None:
        self.fake.script[("DELETE", "/v1/jobs/j_aaaaaaaaaaaaaaaa")] = [
            (503, {"error": {"code": "busy", "message": "x"}}, {"Retry-After": "0"}),
            (404, {"error": {"code": "not_found", "message": "gone"}}, {})]
        self.client.delete_job("j_aaaaaaaaaaaaaaaa")                        # no error: the first try got through
        self.fake.script[("DELETE", "/v1/jobs/j_aaaaaaaaaaaaaaaa")] = [(404, {"error": {"code": "not_found", "message": "gone"}}, {})]
        with self.assertRaises(unroll.NotFoundError):
            self.client.delete_job("j_aaaaaaaaaaaaaaaa")                    # a first try that finds nothing

    def test_headers(self) -> None:
        self.fake.script[("GET", "/v1/health")] = [(200, {"ok": True}, {})]
        self.client.health()
        h = self.fake.seen[-1]["headers"]
        self.assertEqual(h["Authorization"], "Bearer test-key")
        self.assertEqual(h["User-Agent"], "unroll-python/" + unroll.__version__)
        unroll.Client(self.fake.url).health()
        self.assertNotIn("Authorization", self.fake.seen[-1]["headers"])

    def test_judge_sends_ids_metadata_and_deletes_a_half_made_job(self) -> None:
        png = (unroll.Image(b"\x89PNG\r\n\x1a\n" + b"\0" * 32), unroll.Image(b"\x89PNG\r\n\x1a\n" + b"\1" * 32))
        self.fake.script[("POST", "/v1/jobs")] = [(201, JOB, {})]
        self.fake.script[("POST", "/v1/jobs/j_aaaaaaaaaaaaaaaa/media")] = [(201, {"media_id": "m_aaaaaaaaaaaaaaaa"}, {}),
                                                                           (201, {"media_id": "m_bbbbbbbbbbbbbbbb"}, {})]
        self.fake.script[("POST", "/v1/jobs/j_aaaaaaaaaaaaaaaa/pairs")] = [(500, {"error": {"code": "internal", "message": "x"}}, {})]
        self.fake.script[("DELETE", "/v1/jobs/j_aaaaaaaaaaaaaaaa")] = [(200, {"deleted": True}, {})]
        with self.assertRaises(unroll.ServerError):
            self.client.judge([png, {"id": "mine", "a": "x", "b": "y", "metadata": {"k": 1}}], ask="Q?",
                              votes_per_pair=2, metadata={"step": 3})
        self.assertEqual(self.fake.calls("DELETE", "/v1/jobs/j_aaaaaaaaaaaaaaaa"), 1)   # cleaned up
        create = json.loads(next(s for s in self.fake.seen if s["path"] == "/v1/jobs")["body"])
        self.assertEqual((create["ask"], create["votes_per_pair"], create["metadata"], create["pairs"]), ("Q?", 2, {"step": 3}, []))
        self.assertEqual(self.fake.calls("POST", "/v1/jobs/j_aaaaaaaaaaaaaaaa/media"), 2)    # each file once
        sent = json.loads(next(s for s in self.fake.seen if s["path"].endswith("/pairs"))["body"])["pairs"]
        self.assertEqual([p["id"] for p in sent], ["p1", "mine"])
        self.assertEqual(sent[0]["a"], {"type": "image", "media_id": "m_aaaaaaaaaaaaaaaa"})
        self.assertEqual(sent[1], {"id": "mine", "a": {"type": "text", "text": "x"}, "b": {"type": "text", "text": "y"},
                                   "metadata": {"k": 1}})

    def test_the_api_key_never_follows_a_redirect_to_another_server(self) -> None:
        sink = FakeServer()                       # the other server: records whatever reaches it
        try:
            sink.script[("GET", "/v1/health")] = [(200, {"ok": True}, {})]
            sink.script[("POST", "/v1/jobs")] = [(201, JOB, {})]
            for status in (301, 302, 303, 307, 308):
                self.fake.script[("GET", "/v1/health")] = [(status, b"", {"Location": sink.url + "/v1/health"})]
                with self.assertRaises(unroll.APIError) as cm:
                    self.client.health()
                self.assertEqual((cm.exception.status, cm.exception.code), (status, "redirect_refused"))
                self.assertIn(sink.url, cm.exception.message)
            self.fake.script[("POST", "/v1/jobs")] = [(307, b"", {"Location": sink.url + "/v1/jobs"})]
            with self.assertRaises(unroll.APIError):
                self.client.judge([("a", "b")])
            # another port on the same host is another origin too
            self.assertEqual(sink.seen, [])
        finally:
            sink.close()

    def test_a_redirect_within_the_same_server_is_followed_with_the_key(self) -> None:
        self.fake.script[("GET", "/v1/old-health")] = [(302, b"", {"Location": "/v1/health"})]
        self.fake.script[("GET", "/v1/health")] = [(200, {"ok": True, "moved": True}, {})]
        self.assertEqual(self.client._http.json("GET", "/v1/old-health"), {"ok": True, "moved": True})
        self.assertEqual(self.fake.seen[-1]["path"], "/v1/health")
        self.assertEqual(self.fake.seen[-1]["headers"]["Authorization"], "Bearer test-key")

    def test_network_errors(self) -> None:
        dead = unroll.Client(f"http://127.0.0.1:{free_port()}", timeout=2, retries=1, backoff=0.01)
        with self.assertRaises(unroll.NetworkError) as cm:
            dead.health()
        self.assertIn("cannot reach", str(cm.exception))
        self.assertIn("after 2 tries", str(cm.exception))


class Defaults(unittest.TestCase):
    def test_where_requests_go_and_when_the_env_key_is_sent(self) -> None:
        with mock.patch.dict(os.environ, {}, clear=True):
            self.assertEqual(_resolve(None, None), (unroll.LOCAL_URL, None))
            self.assertEqual(_resolve(None, "k"), (unroll.HOSTED_URL, "k"))
            self.assertEqual(_resolve("http://lab:9000/", None), ("http://lab:9000", None))
        with mock.patch.dict(os.environ, {"UNROLL_API_KEY": "env-key"}, clear=True):
            self.assertEqual(_resolve(None, None), (unroll.HOSTED_URL, "env-key"))
            self.assertEqual(_resolve(unroll.HOSTED_URL, None), (unroll.HOSTED_URL, "env-key"))
            self.assertEqual(_resolve("http://elsewhere:9000", None), ("http://elsewhere:9000", None))  # not sent
        with mock.patch.dict(os.environ, {"UNROLL_API_KEY": "env-key", "UNROLL_BASE_URL": "http://mine:8800"}, clear=True):
            self.assertEqual(_resolve(None, None), ("http://mine:8800", "env-key"))

    def test_the_job_api_and_the_tap_client_are_apart(self) -> None:
        from unroll import tap
        for name in ("Pair", "Results", "PaintingScore", "prepare_round"):      # only in unroll.tap
            self.assertNotIn(name, unroll.__all__)
            self.assertFalse(hasattr(unroll, name), name)
            self.assertTrue(hasattr(tap, name), name)
        for name in ("count", "image", "results"):                              # tap-server calls left Client
            self.assertFalse(hasattr(unroll.Client, name), name)
            self.assertTrue(hasattr(tap.TapClient, name), name)
        self.assertNotIn("Authorization", repr(tap.TapClient()._http.__dict__))
        self.assertEqual(tap.TapClient().base_url, "http://127.0.0.1:8765")
        for module in (unroll, tap):                                            # __all__ names only real things
            self.assertEqual([n for n in module.__all__ if not hasattr(module, n)], [], module.__name__)
        self.assertEqual(set(tap.__all__), {"TapClient", "Pair", "PaintingScore", "Results", "prepare_round", "TAP_URL"})

    def test_bad_arguments(self) -> None:
        with self.assertRaises(TypeError):
            unroll.Client("http://127.0.0.1:8800", 5)            # 0.1 took timeout second; now it is a keyword
        with self.assertRaises(ValueError):
            unroll.Client("127.0.0.1:8800")
        with self.assertRaises(ValueError):
            unroll.Client("http://127.0.0.1:8800", timeout=0)
        c = unroll.Client("http://127.0.0.1:8800")
        with self.assertRaises(ValueError):
            c.judge([])
        with self.assertRaises(ValueError):
            c.judge([("a", "b"), ("c", "d")], ids=["same", "same"])
        with self.assertRaises(ValueError):
            c.judge([("a", "b")], ids=["x", "y"])
        with self.assertRaises(ValueError):
            c.judge([("a", "b", "c")])
        with self.assertRaises(ValueError):
            unroll.Job(c, JOB).vote("p1", "left", "test-rater-1")
        with self.assertRaises(ValueError):
            unroll.Job(c, JOB).wait(min_votes=4)

    def test_pair_ids_skip_taken_ones(self) -> None:
        rows = unroll.Client._prepare([("a", "b"), {"id": "p2", "a": "c", "b": "d"}, ("e", "f")], None, taken={"p1"})
        self.assertEqual([r[0] for r in rows], ["p3", "p2", "p4"])


if __name__ == "__main__":
    unittest.main()
