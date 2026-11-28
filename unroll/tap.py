"""A client for the flower tap server of the HackDays run (pipeline/tap_server.py): the 0.1 preview's API.

    from unroll.tap import TapClient, prepare_round

    prepare_round("run", "my_round", {"a sunflower": ["a.png", "b.png", "c.png"]})   # paintings to compare
    # python pipeline/tap_server.py --round my_round --port 8790    (people open the page on their phones)

    tap = TapClient("http://127.0.0.1:8790")
    tap.count()                        # taps so far
    tap.results()                      # per flower: each painting's wins and comparisons, and the current leader

It talks to the tap server's /api/* routes. The job API (unroll.judge, unroll.Client) is separate: it talks to /v1/*
on `unroll serve` or the hosted API, and its results are unroll.JobResults and unroll.PairResult, not the Results
and Pair of this module. In 0.1 these methods were on unroll.Client; docs/SDK.md lists what changed.
"""
from __future__ import annotations

import json
import shutil
import urllib.parse
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from ._http import Transport

__all__ = ["TapClient", "Pair", "PaintingScore", "Results", "prepare_round", "TAP_URL"]

TAP_URL = "http://127.0.0.1:8765"          # pipeline/tap_server.py's default port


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
    """One painting's record in a tap-server round."""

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


class TapClient:
    """A connection to a flower tap server. It sends no API key: the tap server has none.

    base_url   the tap server (default http://127.0.0.1:8765)
    timeout    seconds per request
    retries    extra tries for reads after network errors and 429/502/503/504 (taps are never repeated)
    """

    def __init__(self, base_url: str = TAP_URL, *, timeout: float = 10.0, retries: int = 3, backoff: float = 0.5) -> None:
        self._http = Transport(base_url, None, timeout=timeout, retries=retries, backoff=backoff)

    @property
    def base_url(self) -> str:
        return self._http.base_url

    def __repr__(self) -> str:
        return f"<unroll.tap.TapClient {self.base_url}>"

    def _tap_json(self, method: str, path: str, body: dict[str, Any] | None = None) -> Any:
        return self._http.request(method, path, json_body=body, retry=False if method == "POST" else None).json() or {}

    def next_pair(self, rater: str) -> Pair | None:
        """Tap server: the next pair for this rater, or None when it has nothing left for them (blind mode)."""
        d = self._tap_json("GET", "/api/pair?" + urllib.parse.urlencode({"client": rater}))
        if d.get("done"):
            return None
        return Pair(subject=d["subject"], a=d["a"], b=d["b"], block=d.get("block", ""), round=d.get("round", ""),
                    progress=d.get("progress"))

    def vote(self, pair: Pair, choice: str, ms: int, rater: str) -> None:
        """Tap server: record one tap. choice "a", "b" or "skip"; ms = time from both images shown to the tap."""
        if choice not in ("a", "b", "skip"):
            raise ValueError('choice must be "a", "b" or "skip"')
        self._tap_json("POST", "/api/tap", {"client": rater, "block": pair.block, "subject": pair.subject,
                                            "a": pair.a, "b": pair.b, "choice": choice, "ms": int(ms)})

    def image(self, key: str) -> bytes:
        """Tap server: the PNG bytes of one painting."""
        return self._http.request("GET", "/img/" + urllib.parse.quote(key)).body

    def count(self) -> int:
        """Tap server: taps so far."""
        return int(self._tap_json("GET", "/api/count")["taps"])

    def results(self) -> Results:
        """Tap server: per flower, each painting's wins and comparisons (pool mode)."""
        d = self._tap_json("GET", "/api/results")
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
