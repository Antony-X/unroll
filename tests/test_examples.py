"""Run the examples for real: each against its own local server, while this test votes through the API as named
test raters (the examples themselves never vote).

    python -m unittest tests.test_examples -v
"""
from __future__ import annotations

import json
import os
import re
import subprocess
import sys
import tempfile
import time
import unittest

from tests._support import REPO, LocalServer, free_port

import unroll
from unroll.tap import TapClient, prepare_round

EXAMPLES = REPO / "examples"


def run_example(name: str, *args: str) -> subprocess.Popen:
    env = {k: v for k, v in os.environ.items() if not k.startswith("UNROLL_")}
    return subprocess.Popen([sys.executable, str(EXAMPLES / name), *args], cwd=str(REPO), env=env, text=True,
                            stdout=subprocess.PIPE, stderr=subprocess.STDOUT)


def next_job(client: unroll.Client, done: set[str], proc: subprocess.Popen, timeout: float = 30) -> unroll.Job:
    """The first job on the server that this test has not voted on yet."""
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        for status in client.list_jobs():
            if status.id not in done and status.pairs:
                done.add(status.id)
                return client.get_job(status.id)
        if proc.poll() is not None:
            raise AssertionError("the example exited early:\n" + (proc.stdout.read() if proc.stdout else ""))
        time.sleep(0.2)
    raise AssertionError("the example did not create a job")


def finish(proc: subprocess.Popen, timeout: float = 60) -> str:
    out, _ = proc.communicate(timeout=timeout)
    assert proc.returncode == 0, out
    return out


class Examples(unittest.TestCase):
    def test_judge_quickstart(self) -> None:
        with LocalServer() as srv:
            client = unroll.Client(srv.url)
            proc = run_example("judge_quickstart.py", "--url", srv.url, "--votes", "1", "--timeout", "60")
            job = next_job(client, set(), proc)
            self.assertEqual(job.status().pairs, 2)
            for _ in range(2):
                ballot = job.next_pair("test-rater-example")
                assert ballot is not None
                job.vote(ballot.pair_id, "b", "test-rater-example", ms=700)
            out = finish(proc)
            self.assertIn("vote here: " + job.vote_url, out)
            self.assertIn("2 votes, complete", out)
            self.assertEqual(len(re.findall(r"winner b ", out)), 2)
            self.assertIn("deleted job " + job.id, out)
            with self.assertRaises(unroll.NotFoundError):
                job.status()

    def test_toy_live_training_loop_moves_towards_what_raters_pick(self) -> None:
        # the test raters always prefer the reply that apologises; the toy's greeting probabilities must follow
        sorry = "Sorry about the wait."
        with LocalServer() as srv:
            client = unroll.Client(srv.url)
            proc = run_example("live_training_loop.py", "--url", srv.url, "--rounds", "2", "--pairs", "4",
                               "--votes", "1", "--timeout", "60", "--seed", "3")
            done: set[str] = set()
            splits = 0
            for rnd in (1, 2):
                job = next_job(client, done, proc)
                rater = f"test-rater-loop-{rnd}"
                # vote exactly once per pair: after the last vote the example deletes the job, so asking for one
                # more pair (to see None) would race with that delete
                for _ in range(job.status().pairs):
                    ballot = job.next_pair(rater)
                    assert ballot is not None
                    a_sorry, b_sorry = ballot.a["text"].startswith(sorry), ballot.b["text"].startswith(sorry)
                    splits += a_sorry != b_sorry
                    job.vote(ballot.pair_id, "b" if b_sorry and not a_sorry else "a", rater)
            out = finish(proc)
        self.assertIn("TOY live training loop", out)
        greeting = [line for line in out.splitlines() if line.strip().startswith("greeting")]
        self.assertEqual(len(greeting), 2)
        p_sorry = [float(re.search(re.escape(sorry) + r" ([0-9.]+)", line).group(1)) for line in greeting]  # type: ignore[union-attr]
        self.assertGreater(splits, 0, "the seed gave no pair that differs in the greeting")
        self.assertGreater(p_sorry[-1], 1 / 3)
        self.assertGreaterEqual(p_sorry[1], p_sorry[0] - 1e-9)

    def test_legacy_client_quickstart_reads_the_tap_server(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            demo = REPO / "run" / "rounds" / "demo"
            rows = [json.loads(line) for line in (demo / "gen.jsonl").read_text(encoding="utf-8").splitlines() if line.strip()]
            paintings: dict[str, list] = {}
            for r in rows:
                paintings.setdefault(r["subject"], []).append(demo / "img" / f"{r['key']}.png")
            prepare_round(tmp, "demo", paintings)
            port = free_port()
            server = subprocess.Popen([sys.executable, str(REPO / "pipeline" / "tap_server.py"), "--round", "demo",
                                       "--host", "127.0.0.1", "--port", str(port)], env=dict(os.environ, UNROLL_RUN_DIR=tmp),
                                      stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            try:
                client = TapClient(f"http://127.0.0.1:{port}", timeout=2, retries=0)
                for _ in range(100):
                    try:
                        client.count()
                        break
                    except unroll.UnrollError:
                        time.sleep(0.1)
                out = finish(run_example("client_quickstart.py", f"http://127.0.0.1:{port}"))
            finally:
                server.terminate()
                server.wait(timeout=10)
        self.assertIn("next pair:", out)
        self.assertIn("taps so far: 0", out)


if __name__ == "__main__":
    unittest.main()
