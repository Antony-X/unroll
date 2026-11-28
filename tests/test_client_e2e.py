"""End to end: start the real tap server on a free local port, drive it with unroll.Client, stop it.

    python -m unittest tests.test_client_e2e -v        (from the repo root; standard library only)

The server runs on 127.0.0.1 with a temporary run folder, so nothing in run/ is touched.
"""
import json
import os
import socket
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO))
from unroll import Client, UnrollError, prepare_round  # noqa: E402

DEMO = REPO / "run" / "rounds" / "demo"


def free_port(preferred=8800):
    for port in [preferred] + list(range(preferred + 1, preferred + 50)):
        with socket.socket() as s:
            try:
                s.bind(("127.0.0.1", port))
                return port
            except OSError:
                continue
    raise RuntimeError("no free port")


class ClientEndToEnd(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        rows = [json.loads(l) for l in (DEMO / "gen.jsonl").read_text(encoding="utf-8").splitlines() if l.strip()]
        paintings = {}
        for r in rows:
            paintings.setdefault(r["subject"], []).append(DEMO / "img" / f"{r['key']}.png")
        cls.paintings = paintings
        prepare_round(cls.tmp.name, "e2e", paintings)
        cls.port = free_port()
        env = dict(os.environ, UNROLL_RUN_DIR=cls.tmp.name)
        cls.server = subprocess.Popen([sys.executable, str(REPO / "pipeline" / "tap_server.py"), "--round", "e2e",
                                       "--host", "127.0.0.1", "--port", str(cls.port)],
                                      env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
        cls.client = Client(f"http://127.0.0.1:{cls.port}", timeout=5)
        for _ in range(100):
            try:
                cls.client.count()
                break
            except UnrollError:
                time.sleep(0.1)
        else:
            cls.server.kill()
            raise RuntimeError("tap server did not start: " + (cls.server.stdout.read() if cls.server.stdout else ""))

    @classmethod
    def tearDownClass(cls):
        cls.server.terminate()
        cls.server.wait(timeout=10)
        if cls.server.stdout:
            cls.server.stdout.close()
        cls.tmp.cleanup()

    def test_round_trip(self):
        c = self.client
        self.assertEqual(c.count(), 0)
        n_flowers = len(self.paintings)

        # one rater: the calibration block shows one pair per flower first
        seen, votes = [], []
        for i in range(n_flowers + 4):
            pair = c.next_pair("rater-1")
            self.assertIsNotNone(pair)
            self.assertIn(pair.subject, self.paintings)
            self.assertNotEqual(pair.a, pair.b)
            self.assertEqual(pair.block, "calib" if i < n_flowers else "train")
            png = c.image(pair.a)
            self.assertTrue(png.startswith(b"\x89PNG"))
            c.vote(pair, "a", ms=1000, rater="rater-1")
            seen.append(pair)
            votes.append(pair.a)

        # a tap faster than the floor and a skip are stored, but do not count as comparisons
        fast = c.next_pair("rater-2")
        c.vote(fast, "b", ms=100, rater="rater-2")
        skip = c.next_pair("rater-2")
        c.vote(skip, "skip", ms=1500, rater="rater-2")

        self.assertEqual(c.count(), len(votes) + 2)
        res = c.results()
        self.assertEqual(res.round, "e2e")
        self.assertEqual(res.taps, len(votes) + 2)
        total_wins = sum(p.wins for ps in res.flowers.values() for p in ps)
        total_cmp = sum(p.comparisons for ps in res.flowers.values() for p in ps)
        self.assertEqual(total_wins, len(votes))
        self.assertEqual(total_cmp, 2 * len(votes))
        for key in set(votes):
            subject = next(p.subject for p in seen if p.a == key)
            score = next(p for p in res.flowers[subject] if p.key == key)
            self.assertEqual(score.wins, votes.count(key))
        for subject in self.paintings:
            leader = res.leader(subject)
            self.assertIsNotNone(leader)
            self.assertGreaterEqual(leader.wins, 1)

    def test_bad_choice_is_refused(self):
        pair = self.client.next_pair("rater-3")
        with self.assertRaises(ValueError):
            self.client.vote(pair, "c", ms=900, rater="rater-3")


if __name__ == "__main__":
    unittest.main()
