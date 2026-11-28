// The statistics behind a pair's result: the same algorithm as unroll/stats.py (read that file's docstring for
// what each number means). tests/test_stats_js.py runs this file under Node and compares it with the Python.

export const Z95 = 1.959963984540054;

/** P(X <= k) for X ~ Binomial(n, 1/2), summed in log space. */
export function binomHalfCdf(k, n) {
  if (k < 0) return 0;
  if (k >= n) return 1;
  if (2 * k >= n) return 1 - binomHalfCdf(n - k - 1, n);   // the shorter tail, by symmetry
  const logs = [0];
  for (let i = 1; i <= k; i++) logs.push(logs[i - 1] + Math.log(n - i + 1) - Math.log(i));
  const top = Math.max(...logs);
  let total = 0;
  for (const x of logs) total += Math.exp(x - top);
  return Math.exp(top + Math.log(total) - n * Math.log(2));
}

/** P(true share of A > 1/2 | a, b) under a uniform prior = P(Binomial(a + b + 1, 1/2) <= a). */
export function pABetter(a, b) {
  return binomHalfCdf(a, a + b + 1);
}

/** Wilson score interval for k successes in n (default 95%); [0, 1] when n is 0. */
export function wilsonInterval(k, n, z = Z95) {
  if (n <= 0) return [0, 1];
  const p = k / n, z2 = z * z;
  const denom = 1 + z2 / n;
  const centre = (p + z2 / (2 * n)) / denom;
  const half = (z * Math.sqrt((p * (1 - p)) / n + z2 / (4 * n * n))) / denom;
  return [Math.max(0, centre - half), Math.min(1, centre + half)];
}

/** The result fields of one pair, exactly as the API returns them. */
export function summarize(a, b) {
  const n = a + b;
  const p = pABetter(a, b);
  return {
    votes_a: a,
    votes_b: b,
    votes: n,
    share_a: n ? a / n : null,
    interval_a: wilsonInterval(a, n),
    p_a_better: p,
    winner: a > b ? "a" : b > a ? "b" : null,
    confidence: Math.max(p, 1 - p),
  };
}
