"""A small Python client for the Unroll tap server (pipeline/tap_server.py). Preview: the API may change.

    from unroll import Client, prepare_round

    prepare_round("run", "my_round", {"a sunflower": ["a.png", "b.png", "c.png"]})   # paintings to compare
    # python pipeline/tap_server.py --round my_round --port 8765        (people open the page on their phones)

    client = Client("http://127.0.0.1:8765")
    client.count()                     # taps so far
    client.results()                   # per flower: each painting's wins and comparisons, and the current leader

Standard library only.
"""
from __future__ import annotations

import json
import shutil
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass
from pathlib import Path


class UnrollError(RuntimeError):
    """The tap server answered with an error, or could not be reached."""


@dataclass(frozen=True)
class Pair:
    """Two paintings of one flower, as the tap page shows them. `a` is the top/left one."""

    subject: str
    a: str
    b: str
    block: str
    round: str
    progress: str | None = None


@dataclass(frozen=True)
class PaintingScore:
    key: str
    wins: int
    comparisons: int

    @property
    def win_rate(self) -> float | None:
        return self.wins / self.comparisons if self.comparisons else None


@dataclass(frozen=True)
class Results:
    """Per flower, every painting's record from people's taps (taps faster than `min_ms` are not counted)."""

    round: str
    taps: int
    min_ms: int
    flowers: dict[str, list[PaintingScore]]

    def leader(self, subject: str) -> PaintingScore | None:
        """The painting with the most net wins (wins minus losses) for this flower, or None before any counted tap."""
        scored = [p for p in self.flowers.get(subject, []) if p.comparisons]
        if not scored:
            return None
        return max(scored, key=lambda p: (2 * p.wins - p.comparisons, p.wins, p.key))


class Client:
    """Talks to a running tap server over HTTP."""

    def __init__(self, base_url: str = "http://127.0.0.1:8765", timeout: float = 10.0) -> None:
        self.base_url = base_url.rstrip("/")
        self.timeout = timeout

    # ------------------------------------------------------------------ low level
    def _request(self, method: str, path: str, body: dict | None = None) -> bytes:
        data = json.dumps(body).encode() if body is not None else None
        req = urllib.request.Request(self.base_url + path, data=data, method=method,
                                     headers={"Content-Type": "application/json"} if data else {})
        try:
            with urllib.request.urlopen(req, timeout=self.timeout) as resp:
                return resp.read()
        except urllib.error.HTTPError as e:
            raise UnrollError(f"{method} {path}: HTTP {e.code} {e.read()[:200]!r}") from None
        except urllib.error.URLError as e:
            raise UnrollError(f"{method} {path}: cannot reach {self.base_url} ({e.reason})") from None

    def _json(self, method: str, path: str, body: dict | None = None) -> dict:
        return json.loads(self._request(method, path, body) or b"{}")

    # ------------------------------------------------------------------ rater side (what the phone page does)
    def next_pair(self, rater: str) -> Pair | None:
        """The next pair for this rater, or None when the server has nothing left for them (blind mode)."""
        d = self._json("GET", "/api/pair?" + urllib.parse.urlencode({"client": rater}))
        if d.get("done"):
            return None
        return Pair(subject=d["subject"], a=d["a"], b=d["b"], block=d.get("block", ""), round=d.get("round", ""),
                    progress=d.get("progress"))

    def vote(self, pair: Pair, choice: str, ms: int, rater: str) -> None:
        """Record one tap: choice "a", "b" or "skip"; ms = time from both images shown to the tap."""
        if choice not in ("a", "b", "skip"):
            raise ValueError('choice must be "a", "b" or "skip"')
        self._json("POST", "/api/tap", {"client": rater, "block": pair.block, "subject": pair.subject,
                                        "a": pair.a, "b": pair.b, "choice": choice, "ms": int(ms)})

    def image(self, key: str) -> bytes:
        """The PNG bytes of one painting."""
        return self._request("GET", "/img/" + urllib.parse.quote(key))

    # ------------------------------------------------------------------ lab side
    def count(self) -> int:
        return int(self._json("GET", "/api/count")["taps"])

    def results(self) -> Results:
        d = self._json("GET", "/api/results")
        flowers = {s: [PaintingScore(k, v["wins"], v["comparisons"]) for k, v in sorted(f["paintings"].items())]
                   for s, f in d["flowers"].items()}
        return Results(round=d["round"], taps=d["taps"], min_ms=d["min_ms"], flowers=flowers)


def prepare_round(run_dir: str | Path, name: str, paintings: dict[str, list[str | Path]]) -> Path:
    """Write a round folder the tap server can serve: <run_dir>/rounds/<name>/{gen.jsonl, img/<key>.png}.

    paintings: {flower name: [PNG paths]}, at least two per flower (the server pairs paintings of the same flower).
    Returns the round folder. Start the server with  --round <name>  and UNROLL_RUN_DIR=<run_dir>.
    """
    rd = Path(run_dir) / "rounds" / name
    (rd / "img").mkdir(parents=True, exist_ok=True)
    rows = []
    for fi, (subject, pngs) in enumerate(paintings.items()):
        if len(pngs) < 2:
            raise ValueError(f"{subject!r}: needs at least two paintings")
        for pi, png in enumerate(pngs):
            key = f"f{fi:02d}_p{pi}"
            shutil.copyfile(png, rd / "img" / f"{key}.png")
            (rd / "img" / f"{key}.render.json").write_text(json.dumps({"valid": True}), encoding="utf-8")
            rows.append({"key": key, "subject": subject, "source": Path(png).name})
    (rd / "gen.jsonl").write_text("".join(json.dumps(r) + "\n" for r in rows), encoding="utf-8")
    return rd
