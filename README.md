<div align="center">

# Unroll

**Live human taste scores for AI training.**

People tap "which is better?" in about a second, inside mobile game ad slots,
while the model is still training.

[Deck](https://vision.unroll-pitch.workers.dev) · [Website](https://landing.unroll-pitch.workers.dev) · [Try the tap app](https://tap.unroll-pitch.workers.dev) · [Model on Hugging Face](https://huggingface.co/Antony-X/unroll-flower-painter)

<img src="docs/hero.jpg" alt="Watercolour flowers painted as code by a 9B model: before training and after" width="100%">

<sub>Real paintings by our model, never retouched, on flowers it never trained on. <b>Before:</b> the untrained Qwen3.5-9B. It finished 0 of its 16 first tries on the test flowers, so each tile is one of its rare finished paintings, picked by us from 16 extra tries per flower (the poppy took 28 tries). <b>After:</b> our final model, its first try, not picked.</sub>

</div>

## What is Unroll?

AI labs now train models by letting them practise: the model tries a task many times, every try gets a score, and the model learns from the best ones. Code can score maths and tests. Nothing in code can say which painting, design or answer is nicer. People can, but today their feedback is usually bought in batches that come back days or weeks later. Unroll puts a tiny "A or B?" choice where a mobile game would show an ad. Each tap scores the model's own tries **while it trains**, so taste becomes a live signal in the training loop, like a test suite is for code.

## How it works

<img src="docs/how-it-works.svg" alt="Rollout, people tap, score, RL step, then the next round" width="100%">

1. **Rollout.** The model makes several tries for each prompt.
2. **People tap.** Two tries of the same prompt appear in an ad slot. One tap picks the nicer one.
3. **Score.** Taps become a ranking of the tries for each prompt.
4. **RL step.** The model trains on the winners. A held-out check keeps a round only if it does at least as well as the last one.

When no crowd is online, AI judges stand in and rank the tries. That is how the practice rounds of the overnight run below were scored.

## What we built at HackDays 2026

We taught a small open model, **Qwen3.5-9B with a rank-32 LoRA**, to paint watercolour flowers as [p5.brush](https://github.com/acamposuribe/p5.brush) code, end to end during the hackathon:

| | |
|---|---|
| **Practice loop** | Generate, render in a headless browser, check the code, rank, train, check on held-out flowers, keep or roll back. Resumable, one GPU. ([`pipeline/`](pipeline)) |
| **Tap app** | A phone page with two paintings and one tap, live on Cloudflare (one Worker plus a Durable Object), with rate limits and hidden check pairs. ([`tap_app/`](tap_app)) |
| **People's round** | A local tap server that turns phone taps into training picks for the next round. ([`pipeline/tap_server.py`](pipeline/tap_server.py), [`pipeline/people_round.py`](pipeline/people_round.py)) |
| **Python client** *(preview)* | `from unroll import Client`: prepare a round of tries, read the taps back as scores. ([`unroll/`](unroll)) |
| **Open model** | The final adapter, with a one-file painting script. ([Hugging Face](https://huggingface.co/Antony-X/unroll-flower-painter)) |

## Results

One overnight run on a single GPU. The numbers come from the run's own records (the tables are rebuilt from [`run/`](run)); the tap speed comes from our tap demo's log. Held-out test set: 16 flower species the model never trained on.

**Paintings that came out at all.** A try counts as a painting when its code ran and the picture is not blank or tiny.

| Stage | First tries that are a painting | All test tries (2 per flower) |
|---|---|---|
| Before training | **0 of 16** | 2 of 32 |
| After 276 example paintings (made by larger AI models) | 15 of 16 | 28 of 32 |
| After 1 round of picks | 14 of 16 | 28 of 32 |
| After 2 rounds of picks | 15 of 16 | 30 of 32 |
| After 4 rounds of picks | 15 of 16 | 29 of 32 |
| After a round of people's picks (the model on Hugging Face) | **16 of 16** | **32 of 32** |

- **Before training, the model talks instead of painting.** On 14 of the 16 first tries it ran out of room while still writing about its plan.
- **The loop throws away rounds that do not help.** 5 rounds were tried and 3 were kept. Rounds 3 and 5 won 44.5% of the held-out comparisons, below the 50% they needed, so training went back to the round before.
- **What the rounds added on top of the examples.** Side by side with the examples-only model on the held-out flowers, ranked by AI judges: 8 (even), 9 and 10 wins of 16 after rounds 1, 2 and 4 (a tie counts as half). An AI judge that took no part in training counted 8, 9 and 11.
- **Scale.** About 2,000 tries across the run and its evaluations, 1,743 of them paintings.
- **Who made the picks.** In practice rounds 1 to 5, AI judges stood in for the crowd. The last round trained on 24 favourite paintings, one per flower, picked by phone taps on our tap server: 148 taps by one tester.
- **Speed.** Measured on our tap demo: median **1.0 s** to choose between two paintings (20 taps, one tester).

<img src="docs/gallery.jpg" alt="The final model's first try on all 16 held-out flowers" width="100%">

<sub>The final model's first try on all 16 held-out flowers, in order, nothing picked: sunflower, red rose, purple tulip, scarlet poppy, white daisy, pink lotus, blue iris, cherry blossom · lavender, peach hibiscus, yellow daffodil, magenta orchid, orange tiger lily, pink peony, blue hydrangea, dandelion. Known flaw: the white daisy comes out yellow.</sub>

Rebuild every table of the run from its records: `python pipeline/report.py` (writes [`run/REPORT_numbers.md`](run/REPORT_numbers.md)).

## Why now

| | |
|---|---|
| Practice is now a main stage of training | "Nearly half of all of our new data training projects involve reinforcement learning environments." [Scale AI, Feb 2026](https://scale.com/blog/rl-environments) |
| One training run needs millions of scores | DeepSeek-R1: 16 tries × 32 questions × 10,400 steps = 5.3 million scored tries. [arXiv 2501.12948](https://arxiv.org/html/2501.12948v2) |
| Human feedback is slow | "A typical preference data contract might span a 6-week delivery period", delivered in weekly batches. [RLHF Book, ch. 6](https://rlhfbook.com/c/06-preference-data.html) |
| One lab's extra spend on data and evaluation | Anthropic reported a **$757 million increase** in vendor costs for data quality and performance evaluation services (nine months to 30 Sep 2026, against the same months of 2025). [Form 424B4](https://www.sec.gov/Archives/edgar/data/2130357/000162828026074944/anthropicpbc-424b4.htm) |
| Human data firms are large | Mercor: over **$2B** gross annualised revenue (June 2026). [Dealroom, citing The Information](https://dealroom.co/news/137121-mercor-doubles-to-2b-gross-revenue-run-rate-as-ai-labs-buy-expert-data/) · Handshake: AI-training revenue run rate of nearly **$1B**. [Dealroom](https://dealroom.co/news/127345-handshakes-arr-crosses-1b-as-ai-training-revenue-surges/) |
| The crowd already exists | About **3 billion** people play mobile games (Newzoo forecast). [PocketGamer.biz](https://www.pocketgamer.biz/newzoo-global-games-market-set-to-hit-1888bn-in-2025/) |
| The slot already exists | Google's rewarded ad slot takes "video ads, playable ads, and surveys" with a 5 to 30 second countdown. [AdMob help](https://support.google.com/admob/answer/7372450?hl=en) |


## How Unroll makes money

- **Labs pay per 1,000 votes.** One ad slot gives about five votes, so a lab pays about $20 per 1,000 slots (estimate from public list prices of live rating services, about $4 per 1,000 votes).
- **No deals with game studios.** A playable ad is one small web file. We buy rewarded ad slots through ad networks, like any advertiser, and the player gets the same in-game reward.
- **We start where ad slots cost less.** In Europe a rewarded ad earns a game about $5 to $9 per 1,000 views ([Appodeal benchmarks via Playio](https://blog.playio.co/mobile-game-ecpm-benchmarks-2026)), which leaves about $11 to $15 per 1,000 slots before ad network fees (our estimate).

## What's next

- **25,000 human taps** on the flower model, then live rounds with real players.
- **The tap as a playable ad:** one small HTML file, run through ad networks.
- **Anonymous rater fingerprints** (planned): every vote carries an anonymous rater id, so we can drop bots, weight careful voters, and give a lab a reward for its own audience's taste.
- **Smarter pairs** (planned): choose which two tries to show, so each vote teaches the model more.

## Quickstart

Python 3.9+. The tap server, the client and the tests use the standard library only.

**Run the tap server locally** with a small round of our model's paintings ([`run/rounds/demo`](run/rounds/demo)):

```bash
python pipeline/tap_server.py --round demo --port 8790
# open http://127.0.0.1:8790 (or the printed Wi-Fi address on a phone) and tap
```

**Read the taps from Python** (preview):

```python
from unroll import Client

client = Client("http://127.0.0.1:8790")
pair = client.next_pair(rater="me")      # what a phone would show next
print(pair.subject, pair.a, pair.b)
print(client.count(), "taps")
results = client.results()               # per flower: wins and comparisons of every painting
print(results.leader("a purple lupin"))
```

`client.vote(pair, "a", ms=1000, rater="me")` records a tap; `prepare_round(run_dir, name, {flower: [png, ...]})` writes a new round for the server. End-to-end test (starts its own server on a free port, then stops it):

```bash
python -m unittest tests.test_client_e2e -v
```

**Run the phone tap app** (the Cloudflare Worker) on your machine, with Node.js:

```bash
cd tap_app
npx wrangler@4 dev --port 8787 --ip 127.0.0.1
# open http://127.0.0.1:8787
```

**Run the eval numbers** from the run's records:

```bash
python pipeline/report.py
```

**Paint with the model** (GPU with about 20 GB): see the [model card](https://huggingface.co/Antony-X/unroll-flower-painter). The training and evaluation stages are described in [`pipeline/README.md`](pipeline/README.md).

## Repo map

```
unroll/        Python client (preview): Client, prepare_round
pipeline/      the practice loop: generate, render, check, judge, train, evaluate, people's round, tap server
brush/         p5.brush render harness: render.html, the prompt, the sketch contract, vendored p5 + p5.brush
tap_app/       the phone tap app: Cloudflare Worker + Durable Object (worker/) and the page (public/)
run/           records of our overnight run: prompts, per-try validity, comparisons, decisions, a demo round
docs/          images for this page
tests/         end-to-end test of the client against the real tap server
examples/      a short client script
```

## Team

| | |
|---|---|
| **Antoni Ingorokva** | ML research |
| **Nikoloz Gegenava** | ML research · MLOps & infrastructure |
| **Gigi** | Partnerships & communications |
| **Davit Buki** | Partnerships & communications |

Built at HackDays 2026.

## Credits and licence

MIT, see [LICENSE](LICENSE). Third-party parts keep their own licences, listed in [NOTICE.md](NOTICE.md): [p5.js](https://p5js.org) (LGPL-2.1), [p5.brush](https://github.com/acamposuribe/p5.brush) (MIT), the Geist font (SIL OFL 1.1) and [Qwen3.5-9B](https://huggingface.co/Qwen/Qwen3.5-9B) (Apache-2.0).
