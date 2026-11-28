# Unroll

**Live human feedback for reinforcement learning.** Unroll asks people which of two AI outputs they prefer and feeds their votes into the model’s next training update.

## [Try it →](https://tap.unroll-pitch.workers.dev)

[![Two AI paintings side by side in the Unroll voting app, with the question “Which is prettier?”](docs/tap-demo.png)](https://tap.unroll-pitch.workers.dev)

[Pitch deck](https://brief.unroll-pitch.workers.dev) · [Website](https://landing.unroll-pitch.workers.dev)

## How it works

A unit test can tell an AI agent whether its code works. People can tell it which web design or image edit they prefer. A fresh batch of human feedback can take days or weeks. Unroll collects those choices during training.

![The model makes several attempts. Voters compare two at a time. The votes rank the attempts. The model trains on the preferred attempts, then a separate check keeps or rolls back the update before the next round.](docs/how-it-works.svg)

## Built at HackDays 2026

- **Voting app.** Pick between two AI outputs and see your vote count. Hidden check pairs help flag careless taps. The hosted app counts demo votes. [App code](tap_app/)
- **Training prototype.** A 9B model learns to paint watercolour flowers in code. In five overnight practice rounds, AI judges stood in for people. After each round a small check kept the update only if the AI judges preferred it in at least half of 64 comparisons on 16 held-out flowers. It kept three updates and rolled back two, a noisy call at that size. Then one team member made 148 taps on the local vote server, and the model was fine-tuned on the 24 paintings those taps preferred. The same person preferred the new model in 9 of 14 blind picks, so the check kept it. On 16 held-out test flowers, the AI judge still preferred the previous model, 10 to 6 (a tie counts half). The loop runs end to end; its human-feedback result so far is one rater and small. [Training code](pipeline/) · [Run report](run/REPORT_numbers.md) · [Published model adapter](https://huggingface.co/Antony-X/unroll-flower-painter)
- **SDK and API.** `unroll.judge(pairs, ask=...)` sends pairs of your model's tries to people and streams their votes back while your code runs, through a local server or the hosted API. [SDK](docs/SDK.md) · [HTTP API](docs/API.md)

## Python SDK and HTTP API

Send pairs of your model's tries and a question; people open a link and tap the better one; their votes stream back
while your code runs. Standard library only, Python 3.10+.

```bash
git clone https://github.com/Antony-X/unroll && cd unroll
pip install -e .
unroll serve                      # local server + phone vote page on your Wi-Fi (port 8800)
```

```python
from pathlib import Path
import unroll

img = Path("run/rounds/demo/img")                  # two paintings by our model, and two replies
job = unroll.judge([(img / "train12_p0.png", img / "train12_p1.png"), ("Sure! Happy to help.", "What do you want?")],
                   ask="Which one is better?", votes_per_pair=3)
print(job.vote_url)                               # open on a phone, or share
for vote in job.stream(timeout=600):              # votes as people cast them
    print(vote.pair_id, vote.choice)
for pair in job.results():                        # per pair: votes, winner, interval, confidence
    print(pair.id, pair.votes_a, pair.votes_b, pair.winner, round(pair.confidence, 2))
```

A `Path` is a file to upload; a plain string is always text. Without a key, the local server takes lab calls (create,
read, delete jobs) only from this computer; phones on the Wi-Fi can vote but cannot read your jobs. Set
`UNROLL_SERVE_KEY` to allow lab calls from elsewhere ([details](docs/SDK.md#who-can-reach-it)).

With an API key (`UNROLL_API_KEY`), the same code uses the hosted API at `https://api.unroll-pitch.workers.dev`, and
its vote links work for anyone on the internet. Keys are issued by hand by the team.

What is real today: the SDK, the local server and the hosted API work, and are tested end to end. Votes come from
whoever opens the vote link. The planned source of raters, ad slots in mobile games, is not live, and there are no
customers yet.

- [docs/SDK.md](docs/SDK.md): the Python SDK, the local server, and how results are computed
- [docs/API.md](docs/API.md): every HTTP endpoint, with curl examples
- `python -m unittest discover -s tests -t . -v` runs the tests; `examples/` has a quickstart and a toy live
  training loop that learns from real votes

## The flower demo

From the repo root, start the local voting demo from the HackDays run. It runs on Python’s standard library.

```bash
python pipeline/tap_server.py --round demo --host 127.0.0.1 --port 8790
```

Open [the local demo](http://127.0.0.1:8790) and pick a painting. In a second terminal at the repo root, read the vote count and the current leader for each prompt.

```bash
python examples/client_quickstart.py http://127.0.0.1:8790
```

Run the client’s end-to-end tests with `python -m unittest tests.test_client_e2e -v`. See the [training notes](pipeline/README.md) for the original run’s setup and inputs.

## What's next

Pilot short voting prompts in rewarded ad slots in mobile games. Our goal is 25,000 votes from real players, with vote quality measured. We also plan to pilot the training integration with an AI lab.

## Team

| Name | Role | Highlights |
| --- | --- | --- |
| **Antoni Ingorokva** | Founder, ML research | IOAI 2026 silver · 8+ hackathon wins |
| **Nikoloz Gegenava** | MLOps and infrastructure | IOAI 2026 gold · EUCYS 2025 Special Jury Award · YC Startup School · 3 hackathon wins |
| **Gigi Molashkia** | Partnerships and communications | 9 hackathon and bootcamp wins · Hack Days Georgia 2023 Social Impact Award |
| **Davit Buki** | Partnerships and communications | 3 hackathon wins · 4 GITA startup grants |

[MIT License](LICENSE) · [Third-party credits](NOTICE.md)
