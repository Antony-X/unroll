# Records of the overnight run

These JSON records capture the overnight prototype. AI judges stood in for people during practice, and our team voted
in a separate training round. Run `python pipeline/report.py` from the repo root to rebuild the report.

- `prompts/`: the train, dev and test flower lists.
- `eval/<checkpoint>/assessed.json`: every evaluation try: flower, seed, length, whether the code ran, paint coverage,
  valid or not and why. Checkpoints in training order: `base`, `sft_e2`, `sft_e3`, `r1_rpo`, `r1_rft`, `r2_rft`,
  `r3_rft`, `r4_rft`, `r5_rft`, `people` (the model on Hugging Face).
- `eval/compare_*.json`, `eval/final_curve.json`: side-by-side comparisons ranked by AI judges, per judge slot.
- `rounds/round_0N/summary.json`: per practice round, tries, valid paintings, winners, training pairs.
- `logs/night.log`: the run's decision lines (accept, roll back, contingency rules), with times.
- `state.json`: the accepted chain of checkpoints.
- `rounds/demo/`: 12 paintings of our model (3 practice flowers) for the tap server quickstart.

Judge slots are named `judge_a`, `judge_b` and `audit` here. The full image sets, model sketches and raw taps are outside
this archive.
