# Does a recruited panel agree with the lab's target users?

Recruit the target and candidate cohorts independently. Give both jobs the same question, held-out pairs, stable pair IDs, and A/B coding. Record the IDs of any objective quality checks before collecting votes. Choose the minimum number of A/B choices per pair in each cohort before examining outcomes.

Export the counts using the lab owner's credentials before the jobs expire. Replace the placeholders below with the two actual job IDs. The commands run from the repository root.

```bash
python examples/pilot_report.py target=j_TARGET players=j_PLAYERS > pilot.json
python examples/pilot_compare.py pilot.json --reference target --candidate players --min-choices 5 --confirm-alignment
```

Five choices illustrates the command syntax. Use the threshold from the pilot design. Confirm alignment against the job inputs because the aggregate export lacks content fingerprints. The displayed left/right positions may be randomized while the underlying A/B coding stays fixed. Use a separate quality-check job or pass `--exclude-pair ID` for each predeclared control. The tool works offline on aggregate counts.

## Read the comparison

- **Coverage** uses the union of the pair IDs observed in the exports. It reports exclusions, missing IDs and pairs below the minimum in either panel. Check this before interpreting agreement. Pairs absent from both exports require a separate manifest check.
- **Pair preference share** is A choices divided by A plus B choices. The output retains skips and vote counts for inspection. Each eligible pair contributes equally to the mean absolute share difference, expressed in percentage points. A low value indicates similar observed preference shares.
- **Majority agreement** counts eligible pairs with the same winning side, divided by pairs with a strict majority in both panels. The tie count is separate. An empty denominator yields JSON null.
- These are descriptive measurements on the observed pilot. The reference panel also has sampling error. Repeated choices by each person and shared prompts affect uncertainty. Aggregate exports cannot establish participant independence or identify overlap between cohorts.

## Optional unit economics

Pass `--candidate-ledger PATH` to include actual costs or collected revenue for this candidate job through the same snapshot. Supply `accepted_votes`, the count of candidate choices that satisfy the predeclared billable quality rules. Record `variable_cost_usd_cents` and/or `collected_revenue_usd_cents` as nonnegative integer US cents. Count payouts, separately paid rewards, variable review labor and infrastructure once each in the cost. Keep the underlying receipts privately.

The report preserves each supplied total and divides it by the accepted vote count. A missing amount yields null. A known zero amount is zero. When zero votes qualify, the per-vote amounts are null and total expenditure remains visible. The tool cannot verify invoices or independently determine billable quality from aggregate A/B counts. Share aggregate results only under the pilot's consent terms. Even a descriptive pair ID can identify unpublished content.
