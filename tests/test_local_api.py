"""End to end against the local server: start `python -m unroll serve` on a free port, run the API contract
(tests/contract.py), plus what only the local server does (optional key, restart, expiry, the lab page).

    python -m unittest tests.test_local_api -v
"""
from __future__ import annotations

import json
import sqlite3
import time
import unittest
import urllib.request
from pathlib import Path

from tests._support import LocalServer
from tests.contract import ApiContract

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


if __name__ == "__main__":
    unittest.main()
