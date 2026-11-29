"""Check that the tap gallery and every image match the reviewed release before serving it."""
import hashlib
import json
from pathlib import Path


def verify(root):
    public = root / "public"
    catalog = public / "data/pairs.json"
    review = json.loads((root / "reviewed_gallery.json").read_text())
    if hashlib.sha256(catalog.read_bytes().replace(b"\r\n", b"\n")).hexdigest() != review["catalog_sha256"]:
        raise ValueError("Gallery labels, image references or assignments changed. Review the new catalog.")
    pairs = json.loads(catalog.read_text())["pairs"]
    files = {pair[side] for pair in pairs.values() for side in ("a", "b")}
    shipped = {f.relative_to(public).as_posix() for f in (public / "assets/pairs").rglob("*") if f.is_file()}
    if files != set(review["images"]) or files != shipped:
        raise ValueError("All gallery images must appear in the reviewed catalog.")
    for filename, digest in review["images"].items():
        if hashlib.sha256((public / filename).read_bytes()).hexdigest() != digest:
            raise ValueError(f"Changed image requires review: {filename}")
    return len(files)


if __name__ == "__main__":
    print(f"Verified {verify(Path(__file__).resolve().parent)} reviewed gallery images.")
