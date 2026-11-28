"""Fairness check for the "before training" stage: does the base model paint if it gets far more room?

In the run, the base model (no adapter) had 3,600 new tokens, like every checkpoint, and 58 of 64 tries ran out of
room while still writing a plan in prose. A judge may ask whether it would paint if it were not cut off. Here the
SAME base model, prompt, sampling and seeds as the run's eval get 8,192 new tokens on the 16 held-out TEST flowers
(seeds 0 and 1 = 32 tries). Nothing here feeds the training run or the manifest; the result goes to
eval/base_long8k/summary.json and logs/decisions.md.

    python base_long.py            (one GPU job; run only when the GPU is free)
"""
import json, statistics

import night as N

MAX_NEW, BATCH = 8192, 16


def main():
    jobs = [j for j in N.eval_jobs() if j["key"].startswith("test")]
    d = N.WORK / "eval" / "base_long8k"
    d.mkdir(parents=True, exist_ok=True)
    jf = d / "gen.jobs.json"
    jf.write_text(json.dumps(jobs), encoding="utf-8")
    for batch in (BATCH, BATCH // 2, BATCH // 4):        # 8k tokens x 16 may not fit under the 29 GiB cap; resumes
        try:
            N.sh(["gen.py", "--jobs", jf, "--out", d / "gen.jsonl", "--model", N.MODEL, "--batch", str(batch),
                  "--max_new", str(MAX_NEW)], N.WORK / "logs" / "gen_base_long8k.log")
            break
        except RuntimeError as e:
            N.log(f"base_long: batch {batch} failed ({e}); retrying smaller")
    else:
        raise SystemExit("base_long: generation failed at every batch size")
    rows = {r["key"]: r for r in N.read_jsonl(d / "gen.jsonl")}
    rows = N.assess(rows, d / "img")
    short = json.loads((N.WORK / "eval" / "base" / "assessed.json").read_text(encoding="utf-8"))
    def summ(rs):
        rs = list(rs)
        return {"valid": sum(bool(r.get("valid")) for r in rs), "n": len(rs),
                "finished": sum(bool(r.get("finished")) for r in rs),
                "median_tokens": statistics.median(r["n_tokens"] for r in rs),
                "why": dict(sorted({w: sum(1 for r in rs if (r.get("why") or "ok") == w)
                                    for w in {(r.get("why") or "ok") for r in rs}}.items()))}
    out = {"max_new_tokens": MAX_NEW, "long": summ(rows.values()),
           "run_3600": summ(r for k, r in short.items() if k.startswith("test")),
           "note": "same base model, prompt, sampling and seeds as the run's eval; test flowers, seeds 0 and 1"}
    (d / "summary.json").write_text(json.dumps(out, indent=1), encoding="utf-8")
    N.decide(f"base-model fairness check (not part of the run): with {MAX_NEW} new tokens instead of 3600, the base "
             f"model made {out['long']['valid']} of {out['long']['n']} valid paintings on test (finished "
             f"{out['long']['finished']}, median {out['long']['median_tokens']} tokens; reasons {out['long']['why']}); "
             f"at 3600: {out['run_3600']['valid']} of {out['run_3600']['n']}.")
    print(json.dumps(out, indent=1))


if __name__ == "__main__":
    main()
