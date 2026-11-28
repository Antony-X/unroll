<!-- A section for README.md, written on the sdk-api branch. README.md is edited on another branch, so this is
merged in by hand: paste everything below this comment where the README describes the Python client, and drop the
old "Read the taps from Python (preview)" block (that client still works and is described in docs/SDK.md). -->

## Python SDK and HTTP API

Send pairs of your model's tries and a question; people open a link and tap the better one; their votes stream back
while your code runs. Standard library only, Python 3.10+.

```bash
git clone https://github.com/Antony-X/unroll && cd unroll
pip install -e .
unroll serve                      # local server + phone vote page on your Wi-Fi (port 8800)
```

```python
import unroll

img = "run/rounds/demo/img/"                       # two paintings by our model, and two replies
job = unroll.judge([(img + "train12_p0.png", img + "train12_p1.png"), ("Sure! Happy to help.", "What do you want?")],
                   ask="Which one is better?", votes_per_pair=3)
print(job.vote_url)                               # open on a phone, or share
for vote in job.stream(timeout=600):              # votes as people cast them
    print(vote.pair_id, vote.choice)
for pair in job.results():                        # per pair: votes, winner, interval, confidence
    print(pair.id, pair.votes_a, pair.votes_b, pair.winner, round(pair.confidence, 2))
```

With an API key (`UNROLL_API_KEY`), the same code uses the hosted API at `https://api.unroll-pitch.workers.dev`, and
its vote links work for anyone on the internet. Keys are issued by hand by the team.

What is real today: the SDK, the local server and the hosted API work, and are tested end to end. Votes come from
whoever opens the vote link. The planned source of raters, ad slots in mobile games, is not live, and there are no
customers yet.

- [docs/SDK.md](docs/SDK.md): the Python SDK, the local server, and how results are computed
- [docs/API.md](docs/API.md): every HTTP endpoint, with curl examples
- `python -m unittest discover -s tests -t . -v` runs the tests; `examples/` has a quickstart and a toy live
  training loop that learns from real votes
