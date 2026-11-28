"""The statistics behind a pair's result. Both servers compute exactly this (the hosted API in JavaScript, with the
same algorithm); tests check that they agree.

For one pair with ``a`` votes for A and ``b`` votes for B (skips are not votes):

- ``share_a``      a / (a + b), the observed share of votes for A (None before the first vote).
- ``interval_a``   the Wilson score 95% interval for the true share of raters who prefer A.
- ``p_a_better``   P(true share of A > 1/2 | votes), with a uniform Beta(1, 1) prior on that share. For whole numbers
                   this has an exact form: P(Binomial(a + b + 1, 1/2) <= a). Examples: 0-0 -> 0.5, 1-0 -> 0.75,
                   3-0 -> 0.9375, 3-1 -> 0.8125, 5-0 -> 0.984375.
- ``winner``       "a" or "b" by majority, None on a tie (including no votes).
- ``confidence``   max(p_a_better, 1 - p_a_better): how sure the votes make us that the winner is the one most raters
                   prefer. 0.5 on a tie.

Both numbers assume the votes are independent draws from one population of raters. They say nothing about who those
raters are, whether some of them are careless or the same person, or whether the side an item was shown on
mattered. Read them as "what these votes support", not as ground truth.
"""
from __future__ import annotations

import math
from typing import Any

Z95 = 1.959963984540054   # the two-sided 95% normal quantile


def binom_half_cdf(k: int, n: int) -> float:
    """P(X <= k) for X ~ Binomial(n, 1/2), summed in log space (exact up to float rounding for any n)."""
    if k < 0:
        return 0.0
    if k >= n:
        return 1.0
    if 2 * k >= n:                      # use the shorter tail: P(X <= k) = 1 - P(X <= n - k - 1) by symmetry
        return 1.0 - binom_half_cdf(n - k - 1, n)
    logs = [0.0]                        # log C(n, i), i = 0..k
    for i in range(1, k + 1):
        logs.append(logs[-1] + math.log(n - i + 1) - math.log(i))
    top = max(logs)
    total = sum(math.exp(x - top) for x in logs)
    return math.exp(top + math.log(total) - n * math.log(2.0))


def p_a_better(a: int, b: int) -> float:
    """P(true share of A > 1/2 | a votes for A, b for B) under a uniform prior: P(Binomial(a+b+1, 1/2) <= a)."""
    return binom_half_cdf(a, a + b + 1)


def wilson_interval(k: int, n: int, z: float = Z95) -> tuple[float, float]:
    """Wilson score interval for a binomial share k/n (default 95%). (0.0, 1.0) when n == 0."""
    if n <= 0:
        return (0.0, 1.0)
    p = k / n
    z2 = z * z
    denom = 1.0 + z2 / n
    centre = (p + z2 / (2 * n)) / denom
    half = z * math.sqrt(p * (1 - p) / n + z2 / (4 * n * n)) / denom
    return (max(0.0, centre - half), min(1.0, centre + half))


def summarize(a: int, b: int) -> dict[str, Any]:
    """The result fields of one pair, exactly as the API returns them."""
    n = a + b
    p = p_a_better(a, b)
    lo, hi = wilson_interval(a, n)
    winner = "a" if a > b else "b" if b > a else None
    return {
        "votes_a": a,
        "votes_b": b,
        "votes": n,
        "share_a": (a / n) if n else None,
        "interval_a": [lo, hi],
        "p_a_better": p,
        "winner": winner,
        "confidence": max(p, 1.0 - p),
    }
