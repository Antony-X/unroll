import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

import unroll
from examples.pilot_compare import compare
from examples.pilot_report import report
from tests._support import LocalServer


def panel(job, pairs):
    return {"job": job, "pairs": {key: dict(zip(("votes_a", "votes_b", "skips"), counts))
                                 for key, counts in pairs.items()}}


class PanelComparisonTests(unittest.TestCase):
    def test_mismatch_ties_skips_coverage_and_controls(self):
        data = {"target": panel("j_one", {"match": (3, 1, 4), "flip": (1, 2, 0), "tie": (2, 2, 0),
                                         "partial": (1, 0, 8), "missing": (2, 0, 0), "check": (2, 1, 0)}),
                "player": panel("j_two", {"match": (2, 1, 0), "flip": (3, 0, 0), "tie": (0, 2, 0),
                                         "partial": (4, 0, 0), "other": (0, 0, 4), "check": (3, 0, 0)})}
        result = compare(data, "target", "player", minimum=2, aligned=True, excluded=["check"])
        self.assertEqual(result["coverage"], {
            "distinct_pairs_after_exclusions": 6, "excluded_pair_ids": ["check"],
            "pairs_missing_from_reference": ["other"], "pairs_missing_from_candidate": ["missing"],
            "reference_pairs_below_minimum_or_missing": 2, "candidate_pairs_below_minimum_or_missing": 2,
            "pairs_reaching_minimum_in_both": 3,
        })
        self.assertEqual(result["majority_agreement"], {
            "matching": 1, "decisive_in_both": 2, "tied_in_either": 1, "fraction": 0.5,
        })
        self.assertAlmostEqual(result["mean_absolute_share_difference_pp"], 100 * (1/12 + 2/3 + 1/2) / 3)
        self.assertEqual(result["pairs"]["match"]["reference_counts"]["skip"], 4)
        self.assertIsNone(result["pairs"]["other"]["candidate_share_a"])
        self.assertIsNone(result["pairs"]["missing"]["candidate_counts"])

    def test_ledger_denominator_and_missing_measurements(self):
        data = {"ref": panel("j_one", {"a": (0, 1, 0)}), "candidate": panel("j_two", {"a": (1, 1, 3)})}
        for n, rate in [(0, None), (2, 100.5)]:
            ledger = {"accepted_votes": n, "variable_cost_usd_cents": 201}
            result = compare(data, "ref", "candidate", minimum=3, aligned=True, ledger=ledger)
            self.assertIsNone(result["mean_absolute_share_difference_pp"])
            self.assertIsNone(result["majority_agreement"]["fraction"])
            observed = result["operator_reported_candidate_economics"]
            self.assertEqual(observed["variable_cost_usd_cents_per_accepted_vote"], rate)
            self.assertIsNone(observed["collected_revenue_usd_cents"])
        with self.assertRaisesRegex(ValueError, "exceeds"):
            compare(data, "ref", "candidate", minimum=1, aligned=True,
                    ledger={"accepted_votes": 3, "variable_cost_usd_cents": 0})

    def test_refuses_ambiguous_or_malformed_inputs(self):
        original = {"r": panel("j1", {"p": (1, 0, 0)}), "c": panel("j2", {"p": (0, 1, 0)})}
        for options in [{"aligned": False}, {"minimum": 0}, {"excluded": ["p_unknown"]}]:
            with self.assertRaises(ValueError):
                compare(original, "r", "c", **({"minimum": 1, "aligned": True} | options))
        with self.assertRaisesRegex(ValueError, "distinct"):
            compare(original, "r", "r", minimum=1, aligned=True)
        for value in (-1, True, "0", 1.5):
            original["r"]["pairs"]["p"]["votes_a"] = value
            with self.assertRaisesRegex(ValueError, "integer"):
                compare(original, "r", "c", minimum=1, aligned=True)

    def test_cli_on_sdk_jobs(self):
        with LocalServer() as server, tempfile.TemporaryDirectory() as tmp:
            client = unroll.Client(server.url)
            cohorts = {}
            for group, choice in [("target", "a"), ("players", "b")]:
                job = client.judge([("one", "two"), ("three", "four")], votes_per_pair=1)
                job.vote("p1", choice, rater=group + "-test-rater")
                cohorts[group] = report(job)
            file = Path(tmp) / "cohorts.json"
            file.write_text(json.dumps(cohorts), encoding="utf-8")
            script = Path(__file__).resolve().parents[1] / "examples/pilot_compare.py"
            args = [sys.executable, str(script), str(file), "--reference", "target", "--candidate", "players",
                    "--min-choices", "1"]
            missing = subprocess.run(args, capture_output=True, text=True)
            self.assertNotEqual(missing.returncode, 0)
            self.assertIn("--confirm-alignment", missing.stderr)
            result = subprocess.run([*args, "--confirm-alignment"], capture_output=True, text=True, check=True)
            actual = json.loads(result.stdout)
            self.assertEqual(actual["mean_absolute_share_difference_pp"], 100)
            self.assertEqual(actual["coverage"]["candidate_pairs_below_minimum_or_missing"], 1)
            self.assertNotIn("test-rater", result.stdout)
