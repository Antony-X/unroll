# Records of the overnight run

These JSON records capture the overnight prototype. AI judges stood in for people during five practice rounds. Then
one team member made 148 taps in a separate round, and the model trained on them. Run `python pipeline/report.py` from
the repo root to rebuild the report, [`REPORT_numbers.md`](REPORT_numbers.md); what the people's round did and did not
show is in [`pipeline/README.md`](../pipeline/README.md#the-peoples-round).

- `prompts/`: the train, dev and test flower lists.
- `eval/<checkpoint>/assessed.json`: every evaluation try: flower, seed, length, whether the code ran, paint coverage,
  valid or not and why. Checkpoints in training order: `base`, `sft_e2`, `sft_e3`, `r1_rpo`, `r1_rft`, `r2_rft`,
  `r3_rft`, `r4_rft`, `r5_rft`, `people` (the model on Hugging Face).
- `eval/compare_*.json`, `eval/final_curve.json`: side-by-side comparisons ranked by AI judges, per judge slot.
- `eval/judge_answers.json`: for each comparison file, how many flowers each judge slot ranked. Judge B ranked none
  after round 1, so its columns in the comparison files are all ties.
- `rounds/round_0N/summary.json`: per practice round, tries, valid paintings, winners, training pairs.
- `rounds/people/summary.json`: the people's round as its gate recorded it: taps, raters, the blind picks, the safety
  check and the held-out comparison.
- `logs/night.log`: the run's decision lines (accept, roll back, contingency rules), with times.
- `state.json`: the accepted chain of checkpoints.
- `rounds/demo/`: 12 paintings of our model (3 practice flowers) for the tap server quickstart.

Judge slots are named `judge_a`, `judge_b` and `audit` here; the archive does not record which models filled them.
The [recovered run files and release assets](data/) include the starter input, de-identified vote records, intermediate adapters, rendered attempts, judge-input images and reply files.
