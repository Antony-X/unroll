# The practice loop

This is the code behind our overnight prototype: practice rounds scored by plug-in judge commands, then a round
trained on taps from the local tap server (see [the people's round](#the-peoples-round)). The public copy uses plug-in judge
commands and adds a read-only `GET /api/results` endpoint and a `--host` flag to the tap server. Run data defaults to
`run/` and can be redirected with `UNROLL_RUN_DIR`.

```
make_prompts.py   the three prompt splits: 96 train, 16 dev, 16 test; a species never repeats across splits
student.py        Qwen3.5-9B (+ LoRA) loading and batched sampling, thinking off
gen.py            generate sketches for a job list (one subprocess per call, resumable)
render.py         render p5.brush sketches to PNG in headless Edge (brush/render.html)
common.py         the exact prompt, code extraction and the static code check
judge.py          AI judges rank a group of tries listwise; consensus of the slots
train.py          LoRA training: SFT (completion-only) and RPO (DPO + NLL)
night.py          the orchestrator: base eval, SFT, rounds (generate, check, rank, train, held-out check,
                  accept or roll back), final comparison on the test flowers
people_round.py   the people's round: pool of tries, taps to Bradley-Terry winners, RFT, safety gate
tap_server.py     the phone A/B page that collects taps for the people's round (standard library only)
report.py         every number of the run, rebuilt from its records -> run/REPORT_numbers.md
round_sheet.py, make_sheets.py   contact sheets of a round and of the test flowers
base_long.py      check: does the base model paint if it gets 8,192 new tokens instead of 3,600?
smoke9b.py, download_model.py    pre-flight speed and memory checks, model download
```

## One round

1. The current model paints 28 practice flowers, 8 tries each (temperature 0.85).
2. Each try passes the code check, renders in headless Edge, and must cover at least 4% of the page with 3+ shapes.
3. The judges rank the valid tries of each flower. In the product these ranks come from people's taps.
4. The best tries become training data (RFT; round 1 compared RFT with RPO on the same tries and kept RFT).
5. The new model paints the 16 dev flowers. It is kept only if it wins at least half of the side-by-side comparisons
   against the current model (and passes the other checks in `night.py`); otherwise the run rolls back.

That check is small. Each side paints every dev flower twice, so a decision rests on 64 comparisons
(16 flowers x 2 x 2, a tie counting half), and from round 2 on only judge A answered. Our run kept rounds 1, 2 and 4
(win rates 0.711, 0.594 and 0.516) and rolled back rounds 3 and 5 (0.445 each). One standard error at n = 64 is about
0.06, and more in practice because the four comparisons of a flower share paintings, so 0.445 and 0.516 are both
within noise of 0.5. The check guards against a clearly worse update; it cannot tell a small gain from a small loss.

## Judges

`judge.py` calls one command per judge slot: `UNROLL_JUDGE_A` (called twice, in two random orders), `UNROLL_JUDGE_B`
(once) and `UNROLL_JUDGE_AUDIT` (an audit judge used only for reporting, never for picks). Our run used vision-language
models through their command-line tools; the archive names the slots, not the models. Each command gets the rubric on
stdin and the labelled images as arguments, and prints a JSON ranking. The consensus is 0.5 x mean(judge A ranks) +
0.5 x judge B rank. In our run judge B stopped answering from round 2 on: from then on a judge-A-only rule picked the
winners (logged in `run/logs/night.log`), and the consensus in every later comparison is judge A alone
(`run/eval/judge_answers.json` counts which slot ranked which comparison).

## The people's round

`people_round.py` and `tap_server.py`, after the five practice rounds (records: `run/rounds/people/summary.json`,
`run/logs/night.log`, `run/eval/compare_*_people*.json`):

1. The accepted model (round 4) painted 24 practice flowers 6 times each; 130 of the 144 tries were valid.
2. Taps on the phone page, one per pair of paintings. The AI judges' ranking agreed with
   their pick on 103 of the 140 pairs they ranked apart.
3. Training used only those taps: for each flower, the painting the taps preferred (Bradley-Terry), 24 in all.
4. Gate 1, safety: valid paintings on dev 32 of 32 (the previous model 29 of 32); the AI judge preferred the new model
   in 41.5 of 64 dev comparisons. Passed.
5. Gate 2, blind picks: the same person picked between the previous and the new model's first try on the dev flowers,
   not knowing which was which. That was 15 of the 16 flowers: on "a pink camellia" the previous model's first try did
   not compile, so there was nothing to compare. 9 of 14 picks went to the new model (1 skip), over the 0.5 bar, so it
   was accepted.
   If the person had no preference, 9 or more of 14 for the new model would still happen about one time in five
   (one-sided binomial p = 0.21).
6. On the 16 held-out test flowers (first try, AI judge A), the previous model came out ahead of the new one 10 to 6
   (a tie counts half). The new model beat the base model 16 to 0, and the examples-only stage 11.5 to 4.5.

So the people's round shows the loop working end to end on real taps, with one rater. It does not show that people's
taps made the model better: the blind gate is one person and small, and the held-out AI comparison points the other
way. Telling those apart needs more raters and more flowers.

## Reproducing and extending the run

The starter input, de-identified taps, verifier, eight intermediate adapters, renders and individual judge records
are available in the [research archive](../run/data/). The archive describes the fields removed for privacy and
the scope of the export. Run `python pipeline/verify_evidence.py` to recompute the blind result.

New runs require a complete ranking and explicit boolean flower checks from every scheduled ballot, including
judge B and any requested audit. If retries run out, the group fails before winners are selected or a checkpoint
can be accepted. Fix the judge command and resume. Complete groups are reused and incomplete groups are retried.
Each attempt's replies are kept separately. Configure distinct models for the two regular slots.
The published overnight decisions used the historical fallback described above.

## Running it

From the repository root, `python pipeline/report.py` rebuilds the report from the archived records.

For a fresh training run, set `UNROLL_RUN_DIR` to a separate folder and copy in `run/prompts/` and `run/data/sft_starter.jsonl` at the same relative paths. The checked-in `run/`
contains archive state for checkpoints stored elsewhere. The orchestrator needs a CUDA GPU, the packages in
`requirements.txt`, Microsoft Edge for rendering, the Qwen base model in the Hugging Face cache, configured judge
commands, and example sketches in `<run>/data/sft_starter.jsonl` (rows `{"subject", "code", "teacher", "id"}`).
Once those inputs are available, the training entry point is `python pipeline/night.py`.
