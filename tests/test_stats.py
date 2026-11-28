"""Unit tests of the result statistics (unroll/stats.py), and of the JavaScript copy the hosted API runs
(api/src/stats.js, run under Node when Node is installed)."""
from __future__ import annotations

import json
import math
import shutil
import subprocess
import unittest
from fractions import Fraction
from math import comb

from tests._support import REPO

from unroll import stats


def exact_p_a_better(a: int, b: int) -> Fraction:
    """P(Binomial(a+b+1, 1/2) <= a), exactly."""
    n = a + b + 1
    return Fraction(sum(comb(n, i) for i in range(a + 1)), 2 ** n)


class PABetter(unittest.TestCase):
    def test_known_values(self) -> None:
        for (a, b), want in {(0, 0): 0.5, (1, 0): 0.75, (0, 1): 0.25, (3, 0): 0.9375, (3, 1): 0.8125, (2, 1): 0.6875,
                             (5, 0): 0.984375, (1, 1): 0.5}.items():
            self.assertAlmostEqual(stats.p_a_better(a, b), want, places=14, msg=(a, b))

    def test_matches_exact_fractions(self) -> None:
        for a in range(0, 40):
            for b in range(0, 40):
                self.assertAlmostEqual(stats.p_a_better(a, b), float(exact_p_a_better(a, b)), places=12, msg=(a, b))

    def test_equals_beta_posterior_by_integration(self) -> None:
        # P(p > 1/2) for p ~ Beta(a+1, b+1), by the midpoint rule: an independent check of the closed form
        for a, b in [(4, 2), (7, 7), (10, 3)]:
            n = 20000
            dens = [((i + 0.5) / n) ** a * (1 - (i + 0.5) / n) ** b for i in range(n)]
            self.assertAlmostEqual(sum(dens[n // 2:]) / sum(dens), stats.p_a_better(a, b), places=6)

    def test_symmetry_and_monotonicity(self) -> None:
        for a in range(30):
            for b in range(30):
                self.assertAlmostEqual(stats.p_a_better(a, b) + stats.p_a_better(b, a), 1.0, places=12)
                self.assertLessEqual(stats.p_a_better(a, b), stats.p_a_better(a + 1, b) + 1e-15)

    def test_large_counts_are_stable(self) -> None:
        self.assertAlmostEqual(stats.p_a_better(5000, 5000), 0.5, places=9)
        self.assertGreater(stats.p_a_better(600, 400), 1 - 1e-9)
        self.assertLess(stats.p_a_better(400, 600), 1e-9)
        self.assertTrue(math.isfinite(stats.p_a_better(100000, 99000)))


class Wilson(unittest.TestCase):
    def test_textbook_value(self) -> None:
        lo, hi = stats.wilson_interval(8, 10)            # Wilson 95% for 8/10: about 0.4902 to 0.9433
        self.assertAlmostEqual(lo, 0.4902, places=4)
        self.assertAlmostEqual(hi, 0.9433, places=4)

    def test_edges(self) -> None:
        self.assertEqual(stats.wilson_interval(0, 0), (0.0, 1.0))
        lo, hi = stats.wilson_interval(3, 3)
        self.assertGreater(lo, 0.4)
        self.assertAlmostEqual(hi, 1.0, places=12)
        lo, hi = stats.wilson_interval(0, 3)
        self.assertAlmostEqual(lo, 0.0, places=12)
        for k in range(11):
            lo, hi = stats.wilson_interval(k, 10)
            self.assertLessEqual(lo, k / 10 + 1e-12)
            self.assertGreaterEqual(hi, k / 10 - 1e-12)


class Summarize(unittest.TestCase):
    def test_fields(self) -> None:
        s = stats.summarize(3, 1)
        self.assertEqual((s["votes_a"], s["votes_b"], s["votes"], s["winner"]), (3, 1, 4, "a"))
        self.assertEqual(s["share_a"], 0.75)
        self.assertEqual(s["confidence"], s["p_a_better"])
        s = stats.summarize(1, 4)
        self.assertEqual(s["winner"], "b")
        self.assertAlmostEqual(s["confidence"], 1 - s["p_a_better"], places=15)
        s = stats.summarize(0, 0)
        self.assertEqual((s["winner"], s["share_a"], s["confidence"], s["interval_a"]), (None, None, 0.5, [0.0, 1.0]))


NODE = shutil.which("node")
JS = r"""
const [stats, media] = await Promise.all([import(process.argv[1]), import(process.argv[2])]);
const out = { summarize: [], sniff: [] };
for (let a = 0; a <= 25; a++) for (let b = 0; b <= 25; b++) out.summarize.push(stats.summarize(a, b));
out.summarize.push(stats.summarize(600, 400), stats.summarize(5000, 5000));
for (const hex of JSON.parse(process.argv[3])) out.sniff.push(media.sniff(Uint8Array.from(Buffer.from(hex, "hex"))));
out.compatible = [media.compatible("audio/mp4", "video/mp4"), media.compatible("image/png", "image/gif"), media.normalizeMime("Image/JPG; x=1")];
console.log(JSON.stringify(out));
"""
SAMPLES = [b"\x89PNG\r\n\x1a\n" + b"\0" * 8, b"\xff\xd8\xff\xe0" + b"\0" * 12, b"GIF89a" + b"\0" * 10,
           b"RIFF\0\0\0\0WEBPVP8 ", b"RIFF\0\0\0\0WAVEfmt ", b"OggS" + b"\0" * 12, b"fLaC" + b"\0" * 12,
           b"ID3\x04" + b"\0" * 12, b"\xff\xfb\x90\x00" + b"\0" * 12, b"\0\0\0\x20ftypM4A " + b"\0" * 4,
           b"\0\0\0\x20ftypisom" + b"\0" * 4, b"\x1a\x45\xdf\xa3" + b"\0" * 12, b"<svg xmlns=", b""]


@unittest.skipUnless(NODE, "Node.js is not installed")
class JavaScriptCopyAgrees(unittest.TestCase):
    """The hosted API computes results in JavaScript: it must give the same numbers as the Python."""

    def test_same_numbers_and_same_media_rules(self) -> None:
        from unroll._media import compatible, normalize_mime, sniff

        stats_js = (REPO / "api" / "src" / "stats.js").as_uri()
        media_js = (REPO / "api" / "src" / "media.js").as_uri()
        done = subprocess.run([NODE, "--input-type=module", "-e", JS, stats_js, media_js,
                               json.dumps([s.hex() for s in SAMPLES])], capture_output=True, text=True, timeout=60)
        self.assertEqual(done.returncode, 0, done.stderr)
        out = json.loads(done.stdout)
        want = [stats.summarize(a, b) for a in range(26) for b in range(26)] + [stats.summarize(600, 400), stats.summarize(5000, 5000)]
        self.assertEqual(len(out["summarize"]), len(want))
        for js, py in zip(out["summarize"], want):
            self.assertEqual((js["votes_a"], js["votes_b"], js["votes"], js["winner"]), (py["votes_a"], py["votes_b"], py["votes"], py["winner"]))
            for key in ("p_a_better", "confidence"):
                self.assertAlmostEqual(js[key], py[key], places=12)
            for i in range(2):
                self.assertAlmostEqual(js["interval_a"][i], py["interval_a"][i], places=12)
            if py["share_a"] is None:
                self.assertIsNone(js["share_a"])
            else:
                self.assertAlmostEqual(js["share_a"], py["share_a"], places=15)
        self.assertEqual(out["sniff"], [sniff(s) for s in SAMPLES])
        self.assertEqual(out["compatible"], [compatible("audio/mp4", "video/mp4"), compatible("image/png", "image/gif"),
                                             normalize_mime("Image/JPG; x=1")])


if __name__ == "__main__":
    unittest.main()
