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
- **Training prototype.** A local vote server fed our team’s preferences into a model update for watercolour painting. AI judges stood in for people during the overnight practice rounds. A check on new examples rolled back two of the five AI-judged updates. [Training code](pipeline/) · [Run report](run/REPORT_numbers.md) · [Published model adapter](https://huggingface.co/Antony-X/unroll-flower-painter)

## What's next

Pilot short voting prompts in rewarded ad slots in mobile games. Our goal is 25,000 votes from real players, with vote quality measured. We also plan to pilot the training integration with an AI lab.

## Quickstart

From the repo root, start the local voting demo. It runs on Python’s standard library.

```bash
python pipeline/tap_server.py --round demo --host 127.0.0.1 --port 8790
```

Open [the local demo](http://127.0.0.1:8790) and pick a painting. In a second terminal at the repo root, read the vote count and the current leader for each prompt.

```bash
python examples/client_quickstart.py http://127.0.0.1:8790
```

Run the client’s end-to-end tests with `python -m unittest tests.test_client_e2e -v`. See the [training notes](pipeline/README.md) for the original run’s setup and inputs.

## Team

| Name | Role | Highlights |
| --- | --- | --- |
| **Antoni Ingorokva** | Founder, ML research | IOAI 2026 silver · 8+ hackathon wins |
| **Nikoloz Gegenava** | MLOps and infrastructure | IOAI 2026 gold · EUCYS 2025 Special Jury Award · YC Startup School · 3 hackathon wins |
| **Gigi Molashkia** | Partnerships and communications | 9 hackathon and bootcamp wins · Hack Days Georgia 2023 Social Impact Award |
| **Davit Buki** | Partnerships and communications | 3 hackathon wins · 4 GITA startup grants |

[MIT License](LICENSE) · [Third-party credits](NOTICE.md)
