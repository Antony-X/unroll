"""End to end against the local server: start `python -m unroll serve` on a free port, run the API contract
(tests/contract.py), plus what only the local server does (optional key, restart, expiry, the lab page).

    python -m unittest tests.test_local_api -v
"""
from __future__ import annotations

import json
import sqlite3
import time
import unittest
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any

from tests._support import LocalServer
from tests.contract import PNG_A, ApiContract

import unroll


class LocalApiContract(ApiContract, unittest.TestCase):
    backend = "local"

    @classmethod
    def setUpClass(cls) -> None:
        cls.server = LocalServer().start()
        cls.base_url = cls.server.url

    @classmethod
    def tearDownClass(cls) -> None:
        cls.server.stop()


class LocalServerOnly(unittest.TestCase):
    def test_optional_key(self) -> None:
        with LocalServer(key="local-test-key") as srv:
            no_key = unroll.Client(srv.url, retries=0)
            self.assertEqual(no_key.health()["auth"], "api_key")
            with self.assertRaises(unroll.AuthenticationError):
                no_key.judge([("a", "b")])
            with self.assertRaises(unroll.AuthenticationError):
                unroll.Client(srv.url, "wrong-key", retries=0).list_jobs()
            lab = unroll.Client(srv.url, "local-test-key")
            job = lab.judge([("a", "b")], votes_per_pair=1)
            # a rater's view of the same job, without the key: voting works, reading results does not
            as_rater = unroll.Job(no_key, {"id": job.id, "ask": job.ask, "vote_url": job.vote_url, "votes_per_pair": 1})
            self.assertIsNotNone(as_rater.next_pair("test-rater-1"))
            as_rater.vote("p1", "b", "test-rater-1")
            with self.assertRaises(unroll.AuthenticationError):
                as_rater.results()
            self.assertEqual(job.results()["p1"].winner, "b")

    def test_jobs_survive_a_restart_and_expire(self) -> None:
        srv = LocalServer().start()
        try:
            job = unroll.Client(srv.url).judge([("kept", "too")], votes_per_pair=1)
            job.vote("p1", "a", "test-rater-1")
            srv.stop(cleanup=False)
            srv.start()
            again = unroll.Client(srv.url).get_job(job.id)
            self.assertEqual(again.results()["p1"].votes_a, 1)
            # make the job expire (as if its time to live had passed) and restart: it is gone, files and all
            srv.stop(cleanup=False)
            db = sqlite3.connect(str(Path(srv.data_dir) / "unroll.sqlite3"))
            db.execute("UPDATE jobs SET expires = ? WHERE id = ?", (time.time() - 1, job.id))
            db.commit()
            db.close()
            srv.start()
            with self.assertRaises(unroll.NotFoundError):
                unroll.Client(srv.url).get_job(job.id)
            self.assertFalse((Path(srv.data_dir) / "media" / job.id).exists())
        finally:
            srv.stop()

    def test_a_key_whose_job_expired_makes_a_new_job(self) -> None:
        with LocalServer() as srv:
            key = {"Idempotency-Key": "test-expiring-key"}
            s1, _, old = request(srv.url + "/v1/jobs", "POST", {"ask": "Expires?"}, key)
            self.assertEqual(s1, 201)
            db = sqlite3.connect(str(Path(srv.data_dir) / "unroll.sqlite3"))    # as if its time to live had passed
            db.execute("UPDATE jobs SET expires = ? WHERE id = ?", (time.time() - 1, old["id"]))
            db.commit()
            db.close()
            s2, _, new = request(srv.url + "/v1/jobs", "POST", {"ask": "Expires?"}, key)    # was a 500 (UNIQUE idem)
            self.assertEqual(s2, 201, new)
            self.assertNotEqual(new["id"], old["id"])
            self.assertEqual(request(f"{srv.url}/v1/jobs/{old['id']}")[0], 404)

    def test_lab_page_lists_jobs_with_a_qr_code_script(self) -> None:
        with LocalServer() as srv:
            job = unroll.Client(srv.url).judge([("a", "b")], ask="On the lab page?")
            with urllib.request.urlopen(srv.url + "/", timeout=10) as r:
                html = r.read().decode()
                csp = r.headers["Content-Security-Policy"]
            self.assertIn("Unroll.qr", html)            # the QR maker is inlined, allowed by its hash
            self.assertIn("script-src 'sha256-", csp)
            with urllib.request.urlopen(srv.url + "/v1/jobs", timeout=10) as r:
                listed = json.loads(r.read())
            self.assertEqual([j["id"] for j in listed["jobs"]], [job.id])
            self.assertTrue(listed["jobs"][0]["vote_url"].startswith("http://127.0.0.1:"))


def request(url: str, method: str = "GET", body: Any = None, headers: dict[str, str] | None = None,
            timeout: float = 10) -> tuple[int, dict[str, str], Any]:
    """A raw request (status, headers, JSON or bytes) with full control over Host and the other headers."""
    hdrs = dict(headers or {})
    data = None
    if body is not None:
        data, hdrs["Content-Type"] = json.dumps(body).encode(), "application/json"
    req = urllib.request.Request(url, data=data, method=method, headers=hdrs)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            status, h, raw = r.status, {k.lower(): v for k, v in r.headers.items()}, r.read()
    except urllib.error.HTTPError as e:
        status, h, raw = e.code, {k.lower(): v for k, v in e.headers.items()}, e.read()
    if h.get("content-type", "").startswith("application/json"):
        return status, h, json.loads(raw.decode() or "null")
    return status, h, raw


class LocalServerAccess(unittest.TestCase):
    """Who may call what on a server without a key (unroll/server.py, "Who may call what")."""

    @classmethod
    def setUpClass(cls) -> None:
        cls.server = LocalServer().start()
        cls.url = cls.server.url
        cls.host = cls.url.split("//", 1)[1]
        cls.job = unroll.Client(cls.url).judge([("a", "b")], votes_per_pair=1)

    @classmethod
    def tearDownClass(cls) -> None:
        cls.server.stop()

    def code(self, result: tuple[int, dict[str, str], Any]) -> tuple[int, str | None]:
        status, _, body = result
        return status, body["error"]["code"] if isinstance(body, dict) and "error" in body else None

    def test_host_header_must_name_this_server(self) -> None:
        jid = self.job.id
        for host in ("evil.example", f"evil.example:{self.server.port}", "127.0.0.1:1", f"localhost.evil.example:{self.server.port}"):
            for path in ("/", "/v1/health", f"/v/{jid}", f"/v1/jobs/{jid}/next?rater=test-rater-1", f"/v1/jobs/{jid}"):
                self.assertEqual(self.code(request(self.url + path, headers={"Host": host})), (421, "unknown_host"),
                                 (host, path))
        for host in (self.host, f"localhost:{self.server.port}", f"[::1]:{self.server.port}"):
            self.assertEqual(request(self.url + "/v1/health", headers={"Host": host})[0], 200, host)

    def test_media_links_use_only_a_checked_host(self) -> None:
        job = unroll.Client(self.url).judge([(unroll.Image(PNG_A, "image/png"), "text")], votes_per_pair=1)
        try:
            status, _, d = request(f"{self.url}/v1/jobs/{job.id}/next?rater=test-rater-9", headers={"Host": f"localhost:{self.server.port}"})
            self.assertEqual(status, 200)
            urls = [it["url"] for it in (d["pair"]["a"], d["pair"]["b"]) if it["type"] == "image"]
            self.assertEqual(len(urls), 1)
            self.assertTrue(urls[0].startswith(f"http://localhost:{self.server.port}/v1/jobs/{job.id}/media/"), urls)
            self.assertEqual(self.code(request(f"{self.url}/v1/jobs/{job.id}/next?rater=test-rater-9",
                                               headers={"Host": "attacker.example"})), (421, "unknown_host"))
        finally:
            job.delete()

    def test_lab_calls_through_a_proxy_are_refused_votes_are_not(self) -> None:
        jid = self.job.id
        for header in ("X-Forwarded-For", "Forwarded", "X-Real-IP", "CF-Connecting-IP"):
            via = {header: "203.0.113.7"}
            for method, path, body in (("GET", "/v1/jobs", None), ("POST", "/v1/jobs", {"ask": "Q?"}),
                                       ("GET", f"/v1/jobs/{jid}", None), ("GET", f"/v1/jobs/{jid}/results", None),
                                       ("GET", f"/v1/jobs/{jid}/votes", None), ("DELETE", f"/v1/jobs/{jid}", None)):
                self.assertEqual(self.code(request(self.url + path, method, body, via)), (403, "local_only"),
                                 (header, method, path))
            self.assertEqual(request(f"{self.url}/v1/jobs/{jid}/next?rater=test-rater-2", headers=via)[0], 200)
            self.assertEqual(request(f"{self.url}/v/{jid}", headers=via)[0], 200)
        # a lab page opened through a proxy says where to open it instead of trying to list jobs
        status, _, page = request(self.url + "/", headers={"X-Forwarded-For": "203.0.113.7"})
        self.assertEqual(status, 200)
        self.assertIn(b'"local_only"', page)
        self.assertIn(f"http://127.0.0.1:{self.server.port}/".encode(), page)
        self.assertEqual(self.job.status().votes, 0)             # still there, untouched

    def test_api_calls_from_other_web_pages_are_refused(self) -> None:
        jid = self.job.id
        evil = {"Origin": "https://evil.example"}
        self.assertEqual(self.code(request(self.url + "/v1/jobs", "POST", {"ask": "Q?"}, evil)), (403, "cross_origin"))
        self.assertEqual(self.code(request(f"{self.url}/v1/jobs/{jid}/votes", "POST",
                                           {"pair_id": "p1", "choice": "a", "rater": "test-rater-3"}, evil)),
                         (403, "cross_origin"))
        own = {"Origin": self.url}                                # the server's own pages
        self.assertEqual(request(f"{self.url}/v1/jobs/{jid}/next?rater=test-rater-3", headers=own)[0], 200)
        self.assertEqual(request(f"{self.url}/v1/jobs?limit=5", headers=own)[0], 200)

    def test_the_rules_for_a_phone_on_the_wifi(self) -> None:
        """No test here binds a LAN address (that can raise a firewall prompt), so this drives the handler's checks
        directly with the addresses a phone on the Wi-Fi would have."""
        from email.message import Message
        from types import SimpleNamespace

        from unroll.server import Handler, Problem

        def handler(peer: str, host: str, key: str | None = None, **headers: str) -> Handler:
            h = object.__new__(Handler)
            h.client_address = (peer, 50000)
            h.headers = Message()
            h.headers["Host"] = host
            for k, v in headers.items():
                h.headers[k.replace("_", "-")] = v
            h.key, h.public_url, h.public_host, h.host_names = key, "http://192.168.1.5:8800", None, frozenset()
            h.server = SimpleNamespace(server_address=("0.0.0.0", 8800))
            h.connection = SimpleNamespace(getsockname=lambda: ("192.168.1.5", 8800))
            return h

        phone = handler("192.168.1.20", "192.168.1.5:8800")
        self.assertEqual(phone._check_host(), "192.168.1.5:8800")     # the address it reached: accepted
        self.assertFalse(phone._is_local())
        with self.assertRaises(Problem) as cm:
            phone._require_key()
        self.assertEqual((cm.exception.status, cm.exception.code), (403, "local_only"))
        handler("192.168.1.20", "192.168.1.5:8800", key="k", Authorization="Bearer k")._require_key()   # with the key
        with self.assertRaises(Problem) as cm:                          # another address of the LAN: not this server
            handler("192.168.1.20", "192.168.1.9:8800")._check_host()
        self.assertEqual(cm.exception.status, 421)
        mapped = handler("::ffff:127.0.0.1", "127.0.0.1:8800")          # IPv4 loopback on a dual-stack socket
        mapped.connection = SimpleNamespace(getsockname=lambda: ("::ffff:127.0.0.1", 8800, 0, 0))
        self.assertTrue(mapped._is_local())
        self.assertFalse(handler("127.0.0.1", "192.168.1.5:8800")._is_local())   # a loopback peer naming the LAN
        self.assertFalse(handler("127.0.0.1", "127.0.0.1:8800", X_Forwarded_For="203.0.113.7")._is_local())


if __name__ == "__main__":
    unittest.main()
