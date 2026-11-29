"""Report actual vote arrival and participation for each recruited cohort.

    python examples/pilot_report.py target=j_... players=j_...

Use one job per cohort with the same pairs and A/B coding. Each job's results are reported separately.
"""
import argparse
from collections import Counter
import json
from statistics import median

import unroll


def report(job):
    # Bound pagination to a single result snapshot, even while more votes arrive.
    results = job.results()
    target = results.votes_per_pair
    counts = Counter()
    raters = set()
    sessions = Counter()
    first_at = complete_at = None
    filled = after = 0
    while after < results.last_seq:
        page, cursor, _ = job.votes(after=after, limit=1000)
        if cursor <= after:
            raise RuntimeError("Vote history ended before the recorded snapshot.")
        after = cursor
        for vote in page:
            if vote.seq > results.last_seq:
                break
            raters.add(vote.rater)
            if vote.choice == "skip":
                continue
            sessions[vote.rater] += 1
            if first_at is None:
                first_at = vote.at
            counts[vote.pair_id] += 1
            if counts[vote.pair_id] == target:
                filled += 1
                if filled == len(results):
                    complete_at = vote.at

    def since_creation(at):
        return None if at is None else (at - job.created_at).total_seconds()

    return {
        "job": job.id, "as_of_vote_seq": results.last_seq, "votes": results.votes, "skips": results.skips,
        "rater_ids": len(raters), "rater_ids_with_choices": len(sessions),
        "median_choices_per_participant": median(sessions[r] for r in raters) if raters else None,
        "seconds_from_job_creation_to_first_choice": since_creation(first_at),
        "seconds_from_job_creation_to_all_pair_targets": since_creation(complete_at),
        "pairs_at_target": filled, "pairs_total": len(results),
        "pairs": {p.id: {"votes_a": p.votes_a, "votes_b": p.votes_b, "skips": p.skips} for p in results},
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("cohorts", nargs="+", metavar="COHORT=JOB_ID")
    args = parser.parse_args()
    jobs = {}
    for entry in args.cohorts:
        name, sep, job_id = entry.partition("=")
        if not sep or not job_id or not name or name in jobs or job_id in jobs.values():
            parser.error("Supply a unique cohort name and a distinct job ID for each cohort.")
        jobs[name] = job_id
    print(json.dumps({name: report(unroll.get_job(job_id)) for name, job_id in jobs.items()}, indent=2))


if __name__ == "__main__":
    main()
