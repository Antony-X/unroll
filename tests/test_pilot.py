import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

import unroll
from examples.pilot_report import report
from tests._support import LocalServer


class PilotReportTests(unittest.TestCase):
    def test_empty_partial_and_filled(self):
        with LocalServer() as server:
            job = unroll.Client(server.url).judge([("one", "two")], votes_per_pair=2)
            self.assertIsNone(report(job)["seconds_from_job_creation_to_first_choice"])
            for rater, choice in [("p1", "skip"), ("p2", "a"), ("p3", "b")]:
                job.vote("p1", choice, rater=rater)
                stats = report(job)
                self.assertEqual(stats["seconds_from_job_creation_to_all_pair_targets"] is not None, rater == "p3")
            self.assertEqual((stats["rater_ids"], stats["votes"], stats["skips"]), (3, 2, 1))


class JudgeTests(unittest.TestCase):
    def test_outage_preserves_attempt_and_resume_retries_incomplete_cache(self):
        pipeline = str(Path(__file__).resolve().parents[1] / "pipeline")
        with patch.object(sys, "path", [pipeline, *sys.path]):
            import night
            import judge
        self.assertIsNone(judge._parse('{"ranking":["P1"],"flower_ok":{"P1":"false"}}', 1))
        self.assertIsNone(judge._parse('{"ranking":["P1"]}', 1))
        judges = ("judge_a", "judge_a", "judge_b")
        good = {"judges": list(judges), "ranks": [{0: 1}] * 3, "flower_ok": [{0: True}] * 3}
        missing = {**good, "ranks": [{0: 1}, {0: 1}, None]}
        with tempfile.TemporaryDirectory() as folder:
            cache = Path(folder, "group/result.json")
            cache.parent.mkdir()
            cache.write_text(json.dumps({"raw": missing, "keys": ["one"]}), encoding="utf-8")
            painting = Path(folder, "one.png")
            painting.write_bytes(b"test input")
            groups = [("group", "flower", [("one", painting)])]
            with patch.object(night, "rank_group", side_effect=[missing, good, good]) as ask:
                with self.assertRaisesRegex(RuntimeError, "Incomplete judge panel"):
                    night.judge_groups(groups, folder)
                fixed = night.judge_groups(groups, folder)
                replay = night.judge_groups(groups, folder)
                self.assertEqual(fixed["group"]["cons"], replay["group"]["cons"])
                self.assertEqual(ask.call_count, 2)
                painting.write_bytes(b"changed input")
                night.judge_groups(groups, folder)
                self.assertEqual(ask.call_count, 3)
            self.assertEqual(len(list(cache.parent.glob("attempt-*"))), 3)
