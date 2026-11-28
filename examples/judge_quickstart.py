"""Ask people which of two tries is better, watch their votes arrive, print the results.

    python -m unroll serve                    (in another terminal: the local server, port 8800)
    python examples/judge_quickstart.py       then open the printed link on a phone on the same Wi-Fi, and tap

    UNROLL_API_KEY=... python examples/judge_quickstart.py      the same through the hosted API

Every vote comes from a person who opened the link; nothing here votes. With nobody voting, it waits up to
--timeout seconds and prints whatever came in. The job is deleted at the end (pass --keep to keep it).
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO))         # run from a clone without installing; an installed unroll works the same
import unroll  # noqa: E402

parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
parser.add_argument("--url", default=None, help="server (default: $UNROLL_BASE_URL, the hosted API if "
                                                "$UNROLL_API_KEY is set, else http://127.0.0.1:8800)")
parser.add_argument("--votes", type=int, default=3, help="votes per pair (default 3)")
parser.add_argument("--timeout", type=float, default=600, help="seconds to wait for votes (default 600)")
parser.add_argument("--keep", action="store_true", help="keep the job instead of deleting it at the end")
args = parser.parse_args()

if args.url:
    unroll.configure(args.url)

# Two replies a support bot could give, and two paintings from the flower model's demo round.
img = REPO / "run" / "rounds" / "demo" / "img"
pairs = [
    ("Sorry about that! I've refunded you; it shows up in 3 to 5 days.", "Refund issued. Allow 3-5 business days."),
    (img / "train12_p0.png", img / "train12_p1.png"),
]
job = unroll.judge(pairs, ask="Which one is better?", votes_per_pair=args.votes, metadata={"example": "quickstart"})
print(f"job {job.id}: {len(pairs)} pairs, {args.votes} votes each")
print(f"vote here: {job.vote_url}", flush=True)

try:
    for vote in job.stream(timeout=args.timeout):            # ends when every pair has its votes, or at the timeout
        print(f"  vote {vote.seq}: pair {vote.pair_id} -> {vote.choice} ({vote.ms} ms)", flush=True)
    results = job.results()
    print(f"{results.votes} votes, {'complete' if results.complete else 'not complete (timed out)'}")
    for pair in results:
        lo, hi = pair.interval_a
        print(f"  {pair.id}: A {pair.votes_a} / B {pair.votes_b}  winner {pair.winner or 'none yet'}  "
              f"P(A better) {pair.p_a_better:.2f}  share of A, 95%: {lo:.2f} to {hi:.2f}")
finally:
    if not args.keep:
        job.delete()
        print(f"deleted job {job.id}")
