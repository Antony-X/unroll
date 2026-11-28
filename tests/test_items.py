"""Unit tests: how plain values become items (unroll/items.py) and how file types are recognised (unroll/_media.py)."""
from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from tests._support import DEMO_IMG, wav_tone

import unroll
from unroll._media import compatible, normalize_mime, sniff
from unroll.items import RawItem, as_item

PNG = DEMO_IMG / "train12_p0.png"


class AsItem(unittest.TestCase):
    def test_text(self) -> None:
        self.assertEqual(as_item("Thanks for writing in!"), unroll.Text("Thanks for writing in!"))
        self.assertEqual(as_item("two\nlines.png"), unroll.Text("two\nlines.png"))        # not one line: text
        self.assertIsInstance(as_item(unroll.Text("photo.png")), unroll.Text)              # wrapped: always text

    def test_files_by_extension_or_first_bytes(self) -> None:
        item = as_item(str(PNG))
        self.assertIsInstance(item, unroll.Image)
        self.assertTrue(item.is_upload)
        data, mime = item.read()
        self.assertEqual((mime, data), ("image/png", PNG.read_bytes()))
        self.assertIsInstance(as_item(PNG), unroll.Image)                                  # a Path
        with tempfile.TemporaryDirectory() as tmp:
            no_ext = Path(tmp) / "voice"
            no_ext.write_bytes(wav_tone(300))
            self.assertIsInstance(as_item(no_ext), unroll.Audio)                           # told by its first bytes
            self.assertEqual(as_item(no_ext).read()[1], "audio/wav")

    def test_missing_file_is_an_error_that_says_what_to_do(self) -> None:
        with self.assertRaises(FileNotFoundError) as cm:
            as_item("no/such/try.png")
        self.assertIn("unroll.Text", str(cm.exception))

    def test_bytes(self) -> None:
        self.assertIsInstance(as_item(PNG.read_bytes()), unroll.Image)
        self.assertIsInstance(as_item(wav_tone(200)), unroll.Audio)
        with self.assertRaises(ValueError):
            as_item(b"just some bytes")

    def test_links(self) -> None:
        item = as_item("https://example.com/tries/a.JPG?size=2")
        self.assertIsInstance(item, unroll.Image)
        self.assertFalse(item.is_upload)
        self.assertIsInstance(as_item("https://example.com/v.mp3"), unroll.Audio)
        self.assertIsInstance(as_item("https://example.com/v.webm"), unroll.Video)
        with self.assertRaises(ValueError) as cm:
            as_item("https://example.com/render?id=3")
        self.assertIn("unroll.Image(url)", str(cm.exception))
        with self.assertRaises(ValueError):
            as_item("http://example.com/a.png")                                            # only https
        with self.assertRaises(ValueError):
            unroll.Image("http://example.com/a.png")

    def test_dicts_and_other_types(self) -> None:
        raw = as_item({"type": "image", "url": "https://example.com/a.png"})
        self.assertIsInstance(raw, RawItem)
        with self.assertRaises(ValueError):
            as_item({"url": "https://example.com/a.png"})
        with self.assertRaises(TypeError):
            as_item(3.5)

    def test_explicit_wrappers_check_the_type(self) -> None:
        with self.assertRaises(ValueError):
            unroll.Audio(PNG).read()                    # a PNG is not a sound
        with self.assertRaises(ValueError):
            unroll.Image(b"x", mime="image/svg+xml")    # SVG is never accepted
        self.assertEqual(unroll.Image(PNG.read_bytes()).read()[1], "image/png")
        self.assertEqual(unroll.Image(PNG), unroll.Image(str(PNG)))
        self.assertEqual(len({unroll.Image(PNG), unroll.Image(PNG)}), 1)  # the same file is uploaded once


class Media(unittest.TestCase):
    def test_sniff(self) -> None:
        self.assertEqual(sniff(PNG.read_bytes()[:16]), "image/png")
        self.assertEqual(sniff(wav_tone(100)[:16]), "audio/wav")
        self.assertEqual(sniff(b"\xff\xd8\xff\xe0" + b"\0" * 12), "image/jpeg")
        self.assertEqual(sniff(b"<svg xmlns='http://www.w3.org/2000/svg'>"), None)
        self.assertEqual(sniff(b""), None)

    def test_mime_rules(self) -> None:
        self.assertEqual(normalize_mime("Image/JPG; charset=x"), "image/jpeg")
        self.assertTrue(compatible("audio/mp4", "video/mp4"))         # one container, sound or video
        self.assertFalse(compatible("image/png", "image/gif"))


if __name__ == "__main__":
    unittest.main()
