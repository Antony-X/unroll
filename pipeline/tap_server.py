"""People's taps: a phone A/B page on the local Wi-Fi that collects real human preferences.

    python tap_server.py --round demo           # POOL mode: pairs from <run>/rounds/demo (two tries of one flower)
    python tap_server.py --mode dev --a r4_rft --b people   # BLIND before/after: dev flowers where both first tries are valid
    options: --round <folder under <run>/rounds> (pool mode), --port 8765, --host 127.0.0.1 (this computer only)
Open the printed http://<LAN IP>:8765 on a phone on the same Wi-Fi. Stop with Ctrl+C.
<run> is the run folder: $UNROLL_RUN_DIR, or <repo>/run by default.

API (JSON):  GET /api/pair?client=<id>   the next pair for this rater
             POST /api/tap                {client, block, subject, a, b, choice: "a" | "b" | "skip", ms}
             GET /api/count               {taps, mode}
             GET /api/results             pool mode: per flower, each painting's wins and comparisons so far
             GET /img/<key>               a painting

POOL mode scheduler, per person (anonymous id kept in the phone's browser):
  1. calibration block: the same 24 pairs (one per flower, fixed) for every person, in a personal random order and with
     random sides. Gives person-person agreement and person-AI agreement on identical pairs.
  2. training block: round-robin over the flowers, a pair this person has not seen yet, random sides.
DEV mode: each person sees every dev flower once (both checkpoints' first try, random sides), then "all done".
Every tap is appended to <run>/taps/taps.jsonl (pool) or <run>/taps/dev_taps.jsonl (dev):
  {t, client, mode, round, block, subject, a, b, choice ('a' = top/left, 'b', 'skip'), ms (from both images loaded)}
"""
import argparse, itertools, json, os, random, socket, threading, time, zlib
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, unquote, urlparse

from common import NIGHT as HOME

NIGHT = HOME / "dry" if os.environ.get("NIGHT_DRY") == "1" else HOME     # NIGHT_DRY=1: test data under <run>/dry/
TAPS = NIGHT / "taps"
PAGE = Path(__file__).resolve().parent / "tap_page" / "index.html"
LOCK = threading.Lock()


def valid_keys(rd):
    """{subject: [key]} of valid renders in a round folder (gen.jsonl + img/<key>.render.json)."""
    by = {}
    for line in (rd / "gen.jsonl").read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        row = json.loads(line)
        meta = rd / "img" / f"{row['key']}.render.json"
        if meta.exists() and json.loads(meta.read_text(encoding="utf-8")).get("valid"):
            by.setdefault(row["subject"], []).append(row["key"])
    return {s: sorted(ks) for s, ks in by.items() if len(ks) >= 2}


def read_taps(p):
    return [json.loads(l) for l in p.read_text(encoding="utf-8").splitlines() if l.strip()] if p.exists() else []


MIN_MS = 600            # taps faster than this are not counted in the Swiss records (same floor as people_round)


class Pool:
    """Pairs within one flower from rounds/<name>; calibration block (one fixed random pair per flower, shown to
    everyone), then per-person round-robin over flowers. Within a flower the next pair is Swiss-style:
    the pair whose two paintings have the best net wins so far (all people's taps), preferring pairs nobody has
    compared yet; with no taps yet that is a random pair. In a Monte Carlo check on 6 paintings per flower, this raised the share of
    flowers with a clear winner (>= 2 wins, >= 2/3) from 0.46 to 0.85 at 3 pairs per flower."""
    mode = "pool"

    def __init__(self, name):
        self.name, self.rd = name, NIGHT / "rounds" / name
        self.groups = valid_keys(self.rd)
        self.subjects = sorted(self.groups)
        rng = random.Random(1234)
        self.calib = [(s, *rng.sample(self.groups[s], 2)) for s in self.subjects]       # one fixed pair per flower
        self.all_pairs = {s: [frozenset(p) for p in itertools.combinations(self.groups[s], 2)] for s in self.subjects}
        self.seen, self.rr = {}, {}
        self.rec = {s: {k: [0, 0] for k in self.groups[s]} for s in self.subjects}     # [wins, comparisons]
        self.compared = {s: set() for s in self.subjects}
        self.out = TAPS / "taps.jsonl"
        for t in read_taps(self.out):                    # restart-safe: rebuild who saw what and the win records
            if t.get("round") == name:
                self.seen.setdefault(t["client"], set()).add(frozenset((t["a"], t["b"])))
                self.record(t)

    def record(self, t):
        s = t.get("subject")
        if t.get("choice") not in ("a", "b") or t.get("ms", 0) < MIN_MS or s not in self.rec:
            return
        a, b = t["a"], t["b"]
        if a not in self.rec[s] or b not in self.rec[s]:
            return
        w = a if t["choice"] == "a" else b
        self.rec[s][w][0] += 1
        self.rec[s][a][1] += 1
        self.rec[s][b][1] += 1
        self.compared[s].add(frozenset((a, b)))

    def img(self, key):
        return self.rd / "img" / f"{Path(key).name}.png"

    def next(self, client):
        seen = self.seen.setdefault(client, set())
        rng = random.Random(f"{client}-{len(seen)}")
        order = sorted(self.calib, key=lambda x: zlib.crc32(f"{client}|{x[1]}".encode()))
        n_calib = sum(frozenset((a, b)) in seen for _, a, b in self.calib)
        for s, a, b in order:
            if frozenset((a, b)) not in seen:
                return self._pair(s, a, b, "calib", rng, seen, f"{n_calib + 1} / {len(self.calib)}")
        start = self.rr.get(client, rng.randrange(len(self.subjects)))
        for i in range(len(self.subjects)):
            s = self.subjects[(start + i) % len(self.subjects)]
            fresh = [p for p in self.all_pairs[s] if p not in seen]
            if fresh:
                self.rr[client] = (start + i + 1) % len(self.subjects)
                cand = [p for p in fresh if p not in self.compared[s]] or fresh
                rec = self.rec[s]

                def net(k):
                    return 2 * rec[k][0] - rec[k][1]                          # wins - losses
                best = max(cand, key=lambda p: (sum(net(k) for k in p), rng.random()))
                a, b = sorted(best)
                return self._pair(s, a, b, "train", rng, seen)
        s = rng.choice(self.subjects)                    # everything seen: repeats are fine (majority vote later)
        a, b = sorted(rng.choice(self.all_pairs[s]))
        return self._pair(s, a, b, "repeat", rng, seen)

    def _pair(self, s, a, b, block, rng, seen, progress=None):
        if rng.random() < 0.5:
            a, b = b, a
        seen.add(frozenset((a, b)))
        d = {"subject": s, "a": a, "b": b, "ia": f"/img/{a}", "ib": f"/img/{b}", "block": block, "round": self.name}
        if progress:
            d["progress"] = progress
        return d


class Dev:
    """Blind before/after: checkpoint A vs B, first try (seed 0) of every dev flower where both are valid."""
    mode = "dev"

    def __init__(self, a, b):
        self.name = f"{a}_vs_{b}"
        rows = {n: json.loads((NIGHT / "eval" / n / "assessed.json").read_text(encoding="utf-8")) for n in (a, b)}
        self.items = []
        for k in sorted(rows[a]):
            if k.startswith("dev") and k.endswith("_s0") and rows[a][k].get("valid") and rows[b].get(k, {}).get("valid"):
                self.items.append((rows[a][k]["subject"], f"{a}|{k}", f"{b}|{k}"))
        self.seen = {}
        self.out = TAPS / "dev_taps.jsonl"
        for t in read_taps(self.out):
            if t.get("round") == self.name:
                self.seen.setdefault(t["client"], set()).add(t["subject"])

    def img(self, key):
        n, k = key.split("|")
        return NIGHT / "eval" / n / "img" / f"{Path(k).name}.png"

    def next(self, client):
        seen = self.seen.setdefault(client, set())
        todo = [x for x in self.items if x[0] not in seen]
        if not todo:
            return {"done": True}
        rng = random.Random(f"{client}-{len(seen)}")
        s, a, b = todo[zlib.crc32(f"{client}-{len(seen)}".encode()) % len(todo)]
        if rng.random() < 0.5:
            a, b = b, a
        seen.add(s)
        return {"subject": s, "a": a, "b": b, "ia": f"/img/{a}", "ib": f"/img/{b}", "block": "dev", "round": self.name,
                "progress": f"{len(seen)} / {len(self.items)}"}


class H(BaseHTTPRequestHandler):
    src = None

    def log_message(self, *a):
        pass

    def _send(self, code, body, ctype="application/json"):
        data = body if isinstance(body, bytes) else body.encode()
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Cache-Control", "no-store")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self):
        u = urlparse(self.path)
        if u.path in ("/", "/index.html"):
            return self._send(200, PAGE.read_bytes(), "text/html; charset=utf-8")
        if u.path == "/favicon.ico":                 # no icon; say so without a 404 in the browser console
            return self._send(204, b"")
        if u.path == "/api/pair":
            client = parse_qs(u.query).get("client", ["anon"])[0][:40]
            with LOCK:
                d = self.src.next(client)
            return self._send(200, json.dumps(d))
        if u.path == "/api/results":
            if not hasattr(self.src, "rec"):
                return self._send(400, json.dumps({"error": "results are available in pool mode"}))
            with LOCK:
                flowers = {s: {"paintings": {k: {"wins": w, "comparisons": c} for k, (w, c) in rec.items()}}
                           for s, rec in self.src.rec.items()}
            return self._send(200, json.dumps({"round": self.src.name, "taps": len(read_taps(self.src.out)),
                                               "min_ms": MIN_MS, "flowers": flowers}))
        if u.path == "/api/count":
            return self._send(200, json.dumps({"taps": len(read_taps(self.src.out)), "mode": self.src.mode}))
        if u.path.startswith("/img/"):
            p = self.src.img(unquote(u.path[5:]))   # browsers send "|" as %7C
            if p.exists():
                return self._send(200, p.read_bytes(), "image/png")
        return self._send(404, "{}")

    def do_POST(self):
        if self.path != "/api/tap":
            return self._send(404, "{}")
        n = int(self.headers.get("Content-Length", 0))
        try:
            d = json.loads(self.rfile.read(n) or b"{}")
        except json.JSONDecodeError:
            return self._send(400, "{}")
        if d.get("choice") not in ("a", "b", "skip"):
            return self._send(400, "{}")
        row = {"t": time.time(), "client": str(d.get("client", ""))[:40], "mode": self.src.mode, "round": self.src.name,
               "block": d.get("block"), "subject": d.get("subject"), "a": d.get("a"), "b": d.get("b"),
               "choice": d["choice"], "ms": int(d.get("ms", 0))}
        with LOCK, open(self.src.out, "a", encoding="utf-8") as f:
            f.write(json.dumps(row) + "\n")
            if hasattr(self.src, "record"):
                self.src.record(row)
        return self._send(200, "{}")


def lan_ip():
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        s.connect(("10.255.255.255", 1))
        return s.getsockname()[0]
    except OSError:
        return "127.0.0.1"
    finally:
        s.close()


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--mode", choices=["pool", "dev"], default="pool")
    ap.add_argument("--round", default="people", help="pool mode: folder under <run>/rounds")
    ap.add_argument("--a", help="dev mode: checkpoint name (folder under <run>/eval), e.g. the overnight policy")
    ap.add_argument("--b", default="people", help="dev mode: the other checkpoint")
    ap.add_argument("--port", type=int, default=8765)
    ap.add_argument("--host", default="0.0.0.0", help="0.0.0.0: phones on the same Wi-Fi can join; 127.0.0.1: this computer only")
    a = ap.parse_args()
    TAPS.mkdir(parents=True, exist_ok=True)
    H.src = Pool(a.round) if a.mode == "pool" else Dev(a.a, a.b)
    if a.mode == "pool":
        print(f"pool {a.round}: {sum(len(v) for v in H.src.groups.values())} paintings over {len(H.src.subjects)} flowers,"
              f" calibration block {len(H.src.calib)} pairs", flush=True)
    else:
        print(f"blind dev A/B {H.src.name}: {len(H.src.items)} flowers", flush=True)
    if a.host in ("0.0.0.0", "", "::"):
        print(f"open http://{lan_ip()}:{a.port}  (same Wi-Fi)  or http://127.0.0.1:{a.port} on this PC", flush=True)
    elif a.host in ("127.0.0.1", "localhost", "::1"):
        print(f"open http://127.0.0.1:{a.port} on this PC (--host {a.host}: phones cannot reach it)", flush=True)
    else:
        print(f"open http://{a.host}:{a.port}", flush=True)
    ThreadingHTTPServer((a.host, a.port), H).serve_forever()


if __name__ == "__main__":
    main()
