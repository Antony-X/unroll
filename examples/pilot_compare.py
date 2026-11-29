"""Compare two independently recruited cohorts from an Unroll pilot report."""
import argparse
import json
from pathlib import Path


def count(value, name):
    if type(value) is not int or value < 0:
        raise ValueError(f"{name} must be a nonnegative integer")
    return value


def choices(panel, name):
    if not isinstance(panel, dict) or not isinstance(panel.get("pairs"), dict):
        raise ValueError(f"{name} needs a pilot_report cohort with per-pair counts")
    if not isinstance(panel.get("job"), str) or not panel["job"]:
        raise ValueError(f"{name} needs a job ID")
    result = {}
    for pair, row in panel["pairs"].items():
        if not isinstance(row, dict):
            raise ValueError(f"{name}/{pair} needs votes_a, votes_b and skips")
        result[pair] = tuple(count(row.get(k), f"{name}/{pair}/{k}") for k in ("votes_a", "votes_b", "skips"))
    return result


def share(row):
    if row is None:
        return None
    a, b, _ = row
    return a / (a + b) if a + b else None


def economics(ledger, total_choices):
    if not isinstance(ledger, dict):
        raise ValueError("candidate ledger must be a JSON object")
    fields = {"accepted_votes", "variable_cost_usd_cents", "collected_revenue_usd_cents"}
    if set(ledger) - fields:
        raise ValueError("unknown candidate ledger field")
    accepted = count(ledger.get("accepted_votes"), "accepted_votes")
    if accepted > total_choices:
        raise ValueError("accepted_votes exceeds the candidate job's recorded A/B choices")
    if all(ledger.get(field) is None for field in fields - {"accepted_votes"}):
        raise ValueError("supply actual variable cost or collected revenue in USD cents")
    out = {"accepted_votes": accepted}
    for field in ("variable_cost_usd_cents", "collected_revenue_usd_cents"):
        value = ledger.get(field)
        out[field] = None if value is None else count(value, field)
        out[field + "_per_accepted_vote"] = value / accepted if value is not None and accepted else None
    return out


def compare(report, reference, candidate, *, minimum, aligned, excluded=(), ledger=None):
    if not aligned:
        raise ValueError("confirm the two jobs used the same prompt, pairs and A/B assignments")
    if count(minimum, "minimum") == 0:
        raise ValueError("minimum must be at least one A/B choice per cohort")
    if not isinstance(report, dict) or reference not in report or candidate not in report:
        raise ValueError("both cohort names must exist in the pilot report")
    ref = choices(report[reference], reference)
    cand = choices(report[candidate], candidate)
    if report[reference]["job"] == report[candidate]["job"]:
        raise ValueError("comparison needs two distinct jobs")
    all_pairs = ref.keys() | cand.keys()
    excluded = set(excluded)
    if excluded - all_pairs:
        raise ValueError("excluded pair not found: " + ", ".join(sorted(excluded - all_pairs)))

    pairs = {}
    errors = []
    matches = decisive = ref_filled = cand_filled = 0
    for pair in sorted(all_pairs - excluded):
        r, c = ref.get(pair), cand.get(pair)
        nr = r[0] + r[1] if r else 0
        nc = c[0] + c[1] if c else 0
        ref_filled += nr >= minimum
        cand_filled += nc >= minimum
        ref_share, cand_share = share(r), share(c)
        eligible = nr >= minimum and nc >= minimum
        pairs[pair] = {
            "reference_counts": None if r is None else dict(zip(("a", "b", "skip"), r)),
            "candidate_counts": None if c is None else dict(zip(("a", "b", "skip"), c)),
            "reference_share_a": ref_share, "candidate_share_a": cand_share, "eligible": eligible,
        }
        if eligible:
            errors.append(abs(ref_share - cand_share))
            if r[0] != r[1] and c[0] != c[1]:
                decisive += 1
                matches += (r[0] > r[1]) == (c[0] > c[1])

    total = len(pairs)
    observed = {
        "reference": reference, "candidate": candidate, "minimum_choices_per_cohort": minimum,
        "coverage": {
            "distinct_pairs_after_exclusions": total, "excluded_pair_ids": sorted(excluded),
            "pairs_missing_from_reference": sorted(cand.keys() - ref.keys() - excluded),
            "pairs_missing_from_candidate": sorted(ref.keys() - cand.keys() - excluded),
            "reference_pairs_below_minimum_or_missing": total - ref_filled,
            "candidate_pairs_below_minimum_or_missing": total - cand_filled,
            "pairs_reaching_minimum_in_both": len(errors),
        },
        "mean_absolute_share_difference_pp": 100 * sum(errors) / len(errors) if errors else None,
        "majority_agreement": {
            "matching": matches, "decisive_in_both": decisive, "tied_in_either": len(errors) - decisive,
            "fraction": matches / decisive if decisive else None,
        },
        "pairs": pairs,
    }
    if ledger is not None:
        observed["operator_reported_candidate_economics"] = economics(ledger, sum(a + b for a, b, _ in cand.values()))
    return observed


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("report", type=Path, help="JSON produced by examples/pilot_report.py")
    parser.add_argument("--reference", required=True, help="name of the independently recruited target cohort")
    parser.add_argument("--candidate", required=True, help="name of the panel being evaluated")
    parser.add_argument("--min-choices", required=True, type=int, help="predeclared A/B vote minimum for each pair and cohort")
    parser.add_argument("--confirm-alignment", required=True, action="store_true",
                        help="confirm that matching IDs have the same prompt, content and A/B assignments")
    parser.add_argument("--exclude-pair", action="append", default=[], help="omit a predeclared control pair (repeatable)")
    parser.add_argument("--candidate-ledger", type=Path, help="optional JSON with candidate job costs or receipts in USD cents")
    args = parser.parse_args()
    try:
        report = json.loads(args.report.read_bytes())
        ledger = json.loads(args.candidate_ledger.read_bytes()) if args.candidate_ledger else None
        if args.candidate_ledger and ledger is None:
            raise ValueError("candidate ledger must be a JSON object")
        result = compare(report, args.reference, args.candidate, minimum=args.min_choices,
                         aligned=args.confirm_alignment, excluded=args.exclude_pair, ledger=ledger)
    except (ValueError, OSError) as error:
        parser.error(str(error))
    print(json.dumps(result, indent=2, allow_nan=False))


if __name__ == "__main__":
    main()
