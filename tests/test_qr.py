"""The lab page's QR codes (unroll/static/qr.js) decode to the text they were made from.

    python -m unittest tests.test_qr -v

Node.js draws each code with qr.js; OpenCV reads it back from an image of it. Skipped unless Node.js and OpenCV
(opencv-python, with numpy) are installed: neither is needed to run Unroll.
"""
from __future__ import annotations

import json
import shutil
import subprocess
import unittest

from tests._support import REPO

try:
    import cv2
    import numpy as np
except ImportError:          # optional: only this test uses them
    cv2 = np = None

NODE = shutil.which("node")
QR_JS = REPO / "unroll" / "static" / "qr.js"
TEXTS = [
    "A",
    "http://192.168.1.20:8800/v/j_abcdefghijkmnpqr",            # a local vote link
    "https://api.unroll-pitch.workers.dev/v/j_abcdefghijkmnpqr",  # a hosted one
    "https://example.com/" + "x" * 140,                           # near the 180-byte limit (version 9)
    "Vote: სილამაზე?",                                            # UTF-8 bytes
]


def matrices(texts: list[str]) -> list[list[list[bool]]]:
    script = ("global.window = {};\n" + QR_JS.read_text(encoding="utf-8") +
              "\nprocess.stdout.write(JSON.stringify(JSON.parse(process.argv[1]).map((t) => window.Unroll.qr.matrix(t))));")
    out = subprocess.run([NODE, "-e", script, json.dumps(texts)], capture_output=True, text=True, encoding="utf-8",
                         check=True, timeout=60)
    return json.loads(out.stdout)


def decode(matrix: list[list[bool]], scale: int = 8, margin: int = 4) -> str:
    dark = np.array(matrix, dtype=bool)
    img = np.where(dark, 0, 255).astype(np.uint8)
    img = np.pad(img, margin, constant_values=255)                 # the quiet zone
    img = np.kron(img, np.ones((scale, scale), dtype=np.uint8))
    text, _, _ = cv2.QRCodeDetector().detectAndDecode(img)
    return text


@unittest.skipUnless(NODE and cv2 is not None, "needs Node.js and OpenCV (opencv-python)")
class QrCodes(unittest.TestCase):
    def test_every_code_decodes_to_its_text(self) -> None:
        for text, m in zip(TEXTS, matrices(TEXTS)):
            with self.subTest(text=text[:40]):
                self.assertEqual(len(m), len(m[0]))
                self.assertEqual((len(m) - 17) % 4, 0)                  # a QR size: 21, 25, ... modules
                self.assertEqual(decode(m), text)

    def test_text_over_the_limit_is_refused(self) -> None:
        with self.assertRaises(subprocess.CalledProcessError):
            matrices(["x" * 400])


if __name__ == "__main__":
    unittest.main()
