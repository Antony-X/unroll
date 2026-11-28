"""The API contract (tests/contract.py) against the hosted API. Skipped unless UNROLL_API_KEY is set.

    UNROLL_API_KEY=... python -m unittest tests.test_hosted -v           # https://api.unroll-pitch.workers.dev
    UNROLL_BASE_URL=http://127.0.0.1:8801 UNROLL_API_KEY=unroll-dev-key-not-a-secret \\
        python -m unittest tests.test_hosted -v                          # a local `wrangler dev` of api/

Every job it makes is deleted at the end of its test. Votes are cast by test raters named "test-rater-...".
On the real hosted API one run makes about ten jobs, well inside the per-key limits.
"""
from __future__ import annotations

import os
import unittest

from tests.contract import ApiContract

import unroll

KEY = os.environ.get("UNROLL_API_KEY") or None
BASE = (os.environ.get("UNROLL_BASE_URL") or unroll.HOSTED_URL).rstrip("/")


@unittest.skipUnless(KEY, "set UNROLL_API_KEY to run the hosted API tests")
class HostedApiContract(ApiContract, unittest.TestCase):
    backend = "hosted"
    base_url = BASE
    api_key = KEY

    def test_auth_is_required_for_lab_calls(self) -> None:
        self.assertProblem(self.raw("POST", "/v1/jobs", {"ask": "Q?"}, key=False), 401, "unauthorized")
        self.assertProblem(self.raw("GET", "/v1/jobs", key=False), 401, "unauthorized")
        self.assertProblem(self.raw("GET", "/v1/jobs", key=False, headers={"Authorization": "Bearer not-a-real-key"}),
                           401, "unauthorized")
        job = self.judge([("a", "b")], votes_per_pair=1)
        self.assertProblem(self.raw("GET", f"/v1/jobs/{job.id}/results", key=False), 401, "unauthorized")
        # raters need no key
        status, _, nxt = self.raw("GET", f"/v1/jobs/{job.id}/next?rater=test-rater-1", key=False)
        self.assertEqual((status, nxt["pair"]["id"]), (200, "p1"))

    def test_health_reports_hosted_limits(self) -> None:
        h = self.client.health()
        self.assertEqual(h["auth"], "api_key")
        self.assertEqual(set(h["hosted_limits"]), {"jobs_per_key", "jobs_created_per_hour_per_key",
                                                   "requests_per_minute_per_ip", "requests_per_minute_per_key"})


if __name__ == "__main__":
    unittest.main()
