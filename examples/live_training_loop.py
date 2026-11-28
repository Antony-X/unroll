"""A TOY live training loop: a tiny "model" writes support replies, people vote on pairs of its tries, and the
model updates from their votes, round after round, while it keeps proposing.

    python -m unroll serve                          (in another terminal)
    python examples/live_training_loop.py           then open each round's link on a phone and vote

THIS IS A TOY, not a training recipe. The "model" is three independent softmax choices (a greeting, a body and a
sign-off: 27 possible replies), not a neural network. It shows the shape of the loop Unroll is built for:
propose tries -> people pick the better one -> update -> propose again.

Real votes only. Each round waits for people to vote through the printed link; nothing in this file votes or
simulates a vote. If nobody votes before --timeout, the round's pairs have no votes and the model does not change.

The update is REINFORCE with a pairwise baseline: for a pair (A, B) with A's vote share s, A gets reward s - 1/2 and
B gets 1/2 - s, and each slot's logits move by lr * reward * (onehot(chosen part) - probabilities). A part that both
tries share gets no net change, so only the parts people actually compared are learned.
"""
from __future__ import annotations

import argparse
import math
import random
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))   # run from a clone without installing
import unroll  # noqa: E402

PARTS = {
    "greeting": ["Hi!", "Sorry about the wait.", "Hello, valued customer."],
    "body": ["Your refund is on its way and should reach you in 3 to 5 days.", "Refund processed.",
             "We have reviewed your request and a refund has been initiated in line with policy 4.2."],
    "sign-off": ["Anything else, just reply here.", "Regards, Support Team", "Thank you for your patience!"],
}


class ToyPolicy:
    """One softmax per slot. A reply is one part per slot; its log-probability is the sum over slots."""

    def __init__(self) -> None:
        self.logits = {slot: [0.0] * len(options) for slot, options in PARTS.items()}

    def probs(self, slot: str) -> list[float]:
        top = max(self.logits[slot])
        exps = [math.exp(x - top) for x in self.logits[slot]]
        return [e / sum(exps) for e in exps]

    def sample(self, rng: random.Random) -> tuple[int, ...]:
        return tuple(rng.choices(range(len(PARTS[slot])), weights=self.probs(slot))[0] for slot in PARTS)

    def best(self) -> tuple[int, ...]:
        return tuple(max(range(len(PARTS[slot])), key=lambda i, s=slot: self.logits[s][i]) for slot in PARTS)

    def update(self, reply: tuple[int, ...], reward: float, lr: float) -> None:
        for slot, chosen in zip(PARTS, reply):
            p = self.probs(slot)
            for i in range(len(p)):
                self.logits[slot][i] += lr * reward * ((1.0 if i == chosen else 0.0) - p[i])


def text(reply: tuple[int, ...]) -> str:
    return " ".join(PARTS[slot][i] for slot, i in zip(PARTS, reply))


def propose(policy: ToyPolicy, n: int, rng: random.Random) -> list[tuple[tuple[int, ...], tuple[int, ...]]]:
    pairs = []
    for _ in range(n):
        a = policy.sample(rng)
        b = policy.sample(rng)
        for _ in range(20):                       # two different tries, if the policy still allows it
            if b != a:
                break
            b = policy.sample(rng)
        pairs.append((a, b))
    return pairs


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--url", default=None, help="server (default: as unroll.judge; local http://127.0.0.1:8800)")
    ap.add_argument("--rounds", type=int, default=3)
    ap.add_argument("--pairs", type=int, default=4, help="pairs per round")
    ap.add_argument("--votes", type=int, default=1, help="votes per pair")
    ap.add_argument("--timeout", type=float, default=300, help="seconds each round waits for votes")
    ap.add_argument("--lr", type=float, default=1.0)
    ap.add_argument("--seed", type=int, default=0)
    ap.add_argument("--keep", action="store_true", help="keep each round's job instead of deleting it")
    args = ap.parse_args()
    if args.url:
        unroll.configure(args.url)

    print("TOY live training loop: a 27-reply softmax 'model', updated from people's votes (real votes only).")
    rng = random.Random(args.seed)
    policy = ToyPolicy()
    for rnd in range(1, args.rounds + 1):
        tries = propose(policy, args.pairs, rng)
        ids = [f"r{rnd}-{i + 1}" for i in range(len(tries))]
        job = unroll.judge([(text(a), text(b)) for a, b in tries], ask="Which reply would you rather get?", ids=ids,
                           votes_per_pair=args.votes, metadata={"example": "toy live training loop", "round": rnd})
        print(f"\nround {rnd}: {len(tries)} pairs, {args.votes} vote(s) each. Vote here: {job.vote_url}", flush=True)
        try:
            for vote in job.stream(timeout=args.timeout):      # until every pair has its votes, or the timeout
                print(f"  vote {vote.seq}: {vote.pair_id} -> {vote.choice}", flush=True)
            results = job.results()
        finally:
            if not args.keep:
                job.delete()
        used = 0
        for pid, (a, b) in zip(ids, tries):
            pair = results[pid]
            if pair.votes == 0:
                continue                                         # no votes: nothing to learn from this pair
            share_a = pair.votes_a / pair.votes
            policy.update(a, share_a - 0.5, args.lr)
            policy.update(b, 0.5 - share_a, args.lr)
            used += 1
        print(f"  {results.votes} votes on {used} of {len(tries)} pairs" + ("" if results.complete else " (timed out)"))
        for slot in PARTS:
            shown = " | ".join(f"{opt[:28]} {p:.2f}" for opt, p in zip(PARTS[slot], policy.probs(slot)))
            print(f"  {slot:<9} {shown}")
        print(f"  most likely reply now: {text(policy.best())}", flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
