"""Measure sampling error of panels against independent respondents on the same 45 pairs."""
import argparse
import hashlib
import json
from pathlib import Path

import numpy as np


def benchmark(folder, seed=2026):
    order_file = folder / "sushi3a.5000.10.order"
    user_file = folder / "sushi3.udata"
    orders = np.loadtxt(order_file, dtype=int, skiprows=1)[:, 2:]
    users = np.loadtxt(user_file, dtype=int)
    if orders.shape != (5000, 10) or users.shape[0] != len(orders):
        raise ValueError("Expected the 5,000 respondents of sushi3-2016, item set A.")
    if not np.all(np.sort(orders, axis=1) == np.arange(10)):
        raise ValueError("Expected a complete ranking of the same ten items from each respondent.")
    positions = np.argsort(orders, axis=1)
    i, j = np.triu_indices(10, 1)
    votes = positions[:, i] < positions[:, j]
    rng = np.random.default_rng(seed)
    region = users[:, 9]
    pools, references, sizes = {}, {}, {}
    for group, code in [("east", 0), ("west", 1)]:
        ids = rng.permutation(np.flatnonzero(region == code))
        reference, pool = np.array_split(ids, 2)
        pools[group] = pool
        references[group] = votes[reference].mean(axis=0)
        sizes[group] = {"reference": len(reference), "pool": len(pool)}
    result = {}
    for group, pool in pools.items():
        for n in [1, 5, 25, 100]:
            # A draw samples people, keeping all 45 answers from each person together.
            panels = np.stack([votes[rng.choice(pool, n, replace=False)].mean(axis=0) for _ in range(1000)])
            for target, truth in references.items():
                errors = np.abs(panels - truth).mean(axis=1)
                result[f"{group}_panel_{target}_reference_n{n}"] = {
                    "mean_absolute_error": round(float(errors.mean()), 5),
                    "draw_p05_p95": np.quantile(errors, [0.05, 0.95]).round(5).tolist(),
                }
    return {"seed": seed, "people": len(users), "pairs": votes.shape[1], "draws_per_cell": 1000,
            "split": sizes, "numpy_version": np.__version__, "source_sha256": {
                f.name: hashlib.sha256(f.read_bytes()).hexdigest() for f in (order_file, user_file)},
            "results": result}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("data", type=Path, help="directory containing the sushi3-2016 files")
    print(json.dumps(benchmark(parser.parse_args().data), indent=2))
