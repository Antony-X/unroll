# The practice loop

The code of our overnight run, as it ran, with three changes for this public copy: paths point at this repo
(`UNROLL_RUN_DIR`, default `run/`), the AI judges are plug-in commands instead of named services, and the tap server
gained a read-only `GET /api/results` and a `--host` flag.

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
   against the current model (and passes the other checks in `night.py`); otherwise the run rolls back (rounds 3 and 5
   of our run).

## Judges

`judge.py` calls one command per judge slot: `UNROLL_JUDGE_A` (called twice, in two random orders), `UNROLL_JUDGE_B`
(once) and `UNROLL_JUDGE_AUDIT` (an audit judge used only for reporting, never for picks). Our run used vision-language
models through their command-line tools. Each command gets the rubric on stdin and the labelled images as arguments,
and prints a JSON ranking. The consensus is 0.5 x mean(judge A ranks) + 0.5 x judge B rank. In our run judge B stopped
answering from round 2 on; from then on a judge-A-only rule picked the winners (logged in `run/logs/night.log`).

## Not included

The model weights and checkpoints (the final adapter is on
[Hugging Face](https://huggingface.co/Antony-X/unroll-flower-painter)), the 276 example sketches for the first
training stage, the rendered images of every try, the raw judge replies and the taps.

## Running it

Rebuilding the numbers needs nothing but Python: `python pipeline/report.py`.
A full run needs a large GPU (ours had 32 GB), `pip install -r requirements.txt`, `python -m playwright install msedge`,
judge commands, and example sketches in `<run>/data/sft_starter.jsonl` (rows `{"subject", "code", "teacher", "id"}`).
Then `python pipeline/night.py`. `NIGHT_DRY=1` runs a small integration test with Qwen3.5-0.8B under `<run>/dry/`.
