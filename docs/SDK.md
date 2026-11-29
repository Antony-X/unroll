# Unroll Python SDK

Send pairs of your model's tries and a question. People open a link, see the two tries, and tap the better one.
Their votes come back to your code while it runs, with a winner and an honest uncertainty for every pair.

```python
from pathlib import Path
import unroll

pairs = [(Path("voice_a.wav"), Path("voice_b.wav"))]   # two tries of your model: files, bytes, links or text
job = unroll.judge(pairs, ask="Which voice sounds natural?")
print(job.vote_url)                 # share this link; each person who opens it votes
results = job.wait(timeout=600)     # returns once every pair has its votes
```

The SDK, the local server and the command line tool use the Python standard library only (Python 3.10 or newer).
The HTTP API underneath is documented in [API.md](API.md).

## What is real today

- **Works now:** this SDK; the local server (`unroll serve`), which runs on your computer and serves vote pages to
  phones on the same Wi-Fi; and the hosted API at `https://api.unroll-pitch.workers.dev` (a Cloudflare Worker with
  one Durable Object per job), which serves vote pages anyone can open.
- **Who votes:** whoever opens the vote link. You share it yourself: in a chat, as the QR code on the local lab page,
  in a classroom. No pool of raters comes with it.
- **Not live:** the plan is to show pairs inside ad slots of mobile games, so that players become the raters. That
  network does not exist yet. There are no customers yet.
- **Keys:** the hosted API needs an API key. On deployments with self-service registration, sign in at `/account` to create, rotate or revoke a key. The operator can also issue keys with `api/keys.py`. [Pilot setup](PILOTS.md) The local server needs no key for programs on its own computer; see
  [Who can reach it](#who-can-reach-it).

## Install

```bash
git clone https://github.com/Antony-X/unroll
cd unroll
pip install -e .
unroll --help                 # or: python -m unroll --help
```

The package is called `unroll-sdk` and is imported as `unroll`. It is not on PyPI: `pip install unroll` installs an
unrelated project with the same name.

## Quickstart: your own computer

Terminal 1 runs the local server (port 8800; phones on the same Wi-Fi can reach it):

```bash
unroll serve
```

Terminal 2 (or a notebook):

```python
from pathlib import Path
import unroll

img = Path("run/rounds/demo/img")
pairs = [
    (img / "train12_p0.png", img / "train12_p1.png"),                        # two image files (Path: upload)
    ("Sorry about that! Your refund is on its way.", "Refund issued."),      # two texts (str: always text)
]
job = unroll.judge(pairs, ask="Which one is better?", votes_per_pair=3)
print(job.vote_url)          # open it on a phone, or the QR code at http://127.0.0.1:8800/

for vote in job.stream(timeout=600):         # votes as people cast them
    print(vote.pair_id, vote.choice, vote.ms)

for pair in job.results():
    print(pair.id, pair.votes_a, pair.votes_b, pair.winner, round(pair.confidence, 2))
```

`python examples/judge_quickstart.py` does the same with two pairs from this repository.

On Windows, the first `unroll serve` may open a firewall prompt: allow Python on private networks, or phones cannot
connect. With `--host 127.0.0.1` only this computer can reach the server.

## Quickstart: the hosted API

With a key, the same code talks to the hosted API, and the vote link works for anyone on the internet:

```bash
export UNROLL_API_KEY=...        # PowerShell: $env:UNROLL_API_KEY = "..."
```

```python
from pathlib import Path
import unroll

job = unroll.judge([(Path("voice_a.wav"), Path("voice_b.wav"))], ask="Which voice sounds natural?")   # two recordings
print(job.vote_url)              # https://api.unroll-pitch.workers.dev/v/j_...
```

Or set it in code: `unroll.configure(api_key=open("key.txt").read().strip())`, or make a client:
`client = unroll.Client(api_key=...)`, then `client.judge(...)`.

## Where requests go

| You set | Requests go to | Key sent |
|---|---|---|
| nothing | `http://127.0.0.1:8800` (a local `unroll serve`) | none |
| `UNROLL_API_KEY`, or `api_key=` | `https://api.unroll-pitch.workers.dev` | that key |
| `UNROLL_BASE_URL` | that server | `UNROLL_API_KEY`, if set |
| `unroll.Client("http://...")` | that server | only an `api_key=` you pass |

`UNROLL_API_KEY` is sent only to the hosted API or to `UNROLL_BASE_URL`, never to an address you type in code. The
client follows a redirect only within the same origin (scheme, host and port); a redirect anywhere else raises
`APIError` with code `redirect_refused` and nothing is sent there, so a server cannot pass your key on to another. `unroll.judge`, `unroll.get_job` and `unroll.list_jobs` use a
default client; `unroll.configure(base_url, api_key, timeout=..., retries=...)` replaces it.

## Pairs and items

`unroll.judge(pairs, ask=..., *, votes_per_pair=3, ids=None, metadata=None, ttl_hours=None)`

- **pairs:** each pair is `(a, b)`, `[a, b]`, or `{"a": ..., "b": ..., "id": ..., "metadata": {...}}`.
- **ask:** the question raters see, up to 300 characters. Default: "Which is better?".
- **votes_per_pair:** how many votes each pair should get, 1 to 100. A pair is not shown again once it has them.
- **ids:** one id per pair. Default: the dict's `"id"`, otherwise `p1`, `p2`, ...
- **metadata:** any JSON object kept with the job, up to 8 KB. For example `{"step": 120}`.
- **ttl_hours:** hours until the job and its votes are deleted: 1 to 168. Default 168, which is 7 days.

An item can be text, an image, a sound or a video:

| You pass | It becomes |
|---|---|
| `"any text"` | text, shown as is. A plain string never reads a file |
| `Path(...)` | the file, uploaded; its type comes from the extension or the first bytes; `FileNotFoundError` if it is missing |
| `b"..."` | uploaded bytes; the type comes from the first bytes |
| `"https://.../a.jpg"` | a link the rater's browser loads; the type comes from the extension |
| `unroll.Text(s)`, `unroll.Image(x)`, `unroll.Audio(x)`, `unroll.Video(x)` | that type, whatever the value looks like |

The supported files are PNG, JPEG, GIF and WebP images; MP3, WAV, Ogg, FLAC, M4A and WebM sounds; and MP4 and WebM
videos. SVG and HTML are refused, because they can carry scripts. One file can be up to 5 MB, and a job can hold
50 MB of files and 2000 pairs. Each distinct file is uploaded once per job. Links must be `https://`.

A plain string is text, so a model's output is shown as the model wrote it, even when it reads like a file name. One
guard rail: a one-line string that names an image, sound or video file that exists on this computer raises
`ValueError` instead of being sent, because it is much more likely a file you meant to upload. Pass `Path(...)` (or
`unroll.Image(...)`, whose string argument is a path) to upload it, or `unroll.Text(...)` to show the words. A string
that looks like a file name but names no file is sent as text.

## A job

`unroll.judge` returns at once with a `Job`:

| | |
|---|---|
| `job.id`, `job.vote_url`, `job.ask`, `job.votes_per_pair`, `job.metadata`, `job.expires_at` | its fields |
| `job.status()` | a `JobStatus`: `state` (`"open"` or `"complete"`), `pairs`, `pairs_complete`, `votes`, `skips` |
| `job.results()` | a `JobResults`: every pair's result so far (below) |
| `job.wait(min_votes=None, timeout=None)` | blocks until every pair has `min_votes` votes (default `votes_per_pair`), then returns the results. After `timeout` seconds it raises `unroll.WaitTimeout`, whose `.results` holds the latest results |
| `job.stream(after=0, *, timeout=None, until_complete=True)` | yields each `Vote` (`seq`, `pair_id`, `choice`, `rater`, `ms`, `first`, `at`) as people cast them. Long-polls; ends when the job is complete or at the timeout |
| `job.votes(after=0, wait=0)` | one page of votes: `(votes, next_after, state)` |
| `job.add_pairs(pairs, ids=None)` | adds more pairs to the job |
| `job.pairs()` | every pair as stored |
| `job.delete()` | deletes the job, its files and its votes; the vote link stops working |

`unroll.get_job(id)` returns a job by id, and `unroll.list_jobs()` lists your live jobs, newest first.

## Results

`job.results()` gives one `PairResult` per pair; index by pair id (`results["p1"]`) or loop over it.

| Field | Meaning |
|---|---|
| `votes_a`, `votes_b`, `votes` | votes for each side, and their sum. "Can't decide" (skip) is counted in `skips`, not as a vote |
| `winner` | `"a"`, `"b"`, or `None` on a tie (and before the first vote) |
| `share_a` | `votes_a / votes`, or `None` without votes |
| `interval_a` | the Wilson 95% interval for the share of raters who prefer A |
| `p_a_better` | the probability that more than half of raters prefer A, given the votes and a uniform prior on that share |
| `confidence` | `max(p_a_better, 1 - p_a_better)`: how sure the votes make us of `winner` |
| `complete` | the pair has `votes_per_pair` votes |

For example, 3 votes to 0 give `p_a_better = 0.9375` and an interval of 0.44 to 1.0; 2 to 1 gives 0.6875 and
0.21 to 0.94; one vote to none gives 0.75.
`p_a_better` equals P(Binomial(a + b + 1, 1/2) <= a), the Beta(a + 1, b + 1) posterior mass above 1/2, computed
exactly (see `unroll/stats.py`; the hosted API runs the same formulas in `api/src/stats.js`, and the tests check
that both agree).

These numbers assume that the votes are independent and come from one population of raters. Rater ids come from
the vote page (a random id kept in the browser), so one person can vote again from another browser. The page
shows the two items in a random order; each vote records which item was shown `first`, so you can check for a
position bias.

## Errors

Every error is an `unroll.UnrollError`:

| Class | When |
|---|---|
| `NetworkError` | the server cannot be reached (after retries) |
| `APIError` | the server answered with an error; has `.status`, `.code`, `.message`, `.details`, `.retry_after` |
| `InvalidRequestError` | 400, 405, 411, 413, 415, 422: the request is wrong; the message says which field and why |
| `AuthenticationError` | 401: a missing or unknown API key |
| `PermissionDeniedError` | 403: for example, this key already has the maximum number of live jobs, or a lab call reached a local server without a key from another computer |
| `NotFoundError` | 404: no such job, or it expired, or it belongs to another key |
| `ConflictError` | 409: for example, this rater already voted on this pair |
| `RateLimitError` | 429: too many requests; `.retry_after` says how long to wait |
| `ServerError` | 5xx |
| `WaitTimeout` | `job.wait()` ran out of time; `.results` has the latest results |

What the SDK can check by itself (the shape of pairs and ids, a vote's `choice`, `min_votes`, file types) raises
`ValueError` or `TypeError` before anything is sent, and a missing file raises `FileNotFoundError`. The server checks
the rest, such as `votes_per_pair` or text length, and answers with an `InvalidRequestError` that names the field.

## Timeouts and retries

`unroll.Client(base_url=None, api_key=None, *, timeout=30, retries=3, backoff=0.5)`

- `timeout` is in seconds per request. Long-polls add their wait on top.
- Requests that are safe to repeat are retried after network errors and after 429, 502, 503 and 504 answers. The
  delay is `backoff * 2**attempt` plus jitter, or the server's `Retry-After` (up to 30 s).
- Reads and deletes are always safe to repeat. Creating a job and voting send an `Idempotency-Key`, and an upload of
  the same bytes returns the same file, so those are retried too. Pair ids are fixed before the first try, so a
  retried request cannot add a pair twice.
- If `judge` fails after the job was made (for example, during an upload), it deletes the half-made job before it
  raises.

## Building your own vote screen

The vote page covers most uses. To show pairs in your own app, use the rater calls:

```python
ballot = job.next_pair(rater="user-123")      # None when nothing is left for this rater
# show ballot.a and ballot.b, in the order ballot.order, and ask ballot.ask
job.vote(ballot.pair_id, "a", rater="user-123", ms=1840, first=ballot.order[0])
```

These calls need no API key, as the vote page needs none. Votes must come from people. Tests in this repository
cast votes as raters named `test-rater-...`, and only in test code.

## The local server

```
unroll serve [--host 0.0.0.0] [--port 8800] [--data unroll-data] [--public-url URL] [--key KEY] [--quiet]
```

- Serves the same `/v1` API as the hosted one, plus the vote pages at `/v/<job id>` and a lab page at `/`. The lab
  page lists the jobs with their vote links and QR codes.
- Keeps jobs, pairs and votes in `<data>/unroll.sqlite3`, and uploaded files in `<data>/media/`. Expired jobs are
  deleted at start-up and while the server runs.
- Vote links use this computer's Wi-Fi address (or `127.0.0.1` with `--host 127.0.0.1`). Behind a tunnel, pass
  `--public-url https://...`.
- `unroll health [URL]` checks a server.

### Who can reach it

| Calls | Without a key | With `UNROLL_SERVE_KEY` (or `--key`) |
|---|---|---|
| Voter calls: the vote page `/v/<job>`, `GET .../next`, `POST .../votes`, a job's media | anyone who can reach the port | the same, no key needed |
| Lab calls: create, list, read and delete jobs, add pairs, upload, results, `GET .../votes`, the stream; the lab page's job list | programs on this computer only | anyone who sends `Authorization: Bearer <key>` |

"On this computer" means the request comes from a loopback address, names a loopback host (`127.0.0.1`,
`localhost`, `[::1]`) and carries no proxy header (`X-Forwarded-For`, `Forwarded`, `X-Real-IP`,
`CF-Connecting-IP`, ...). So a phone or laptop on the same Wi-Fi can vote but cannot list, read or delete your jobs
(403 `local_only`), and neither can anyone coming through an HTTP tunnel. A raw TCP tunnel cannot be told apart from
this computer, so the server prints a warning when you pass `--public-url` without a key: set one when the address
is public, and pass it in the client as `api_key=`. `UNROLL_SERVE_KEY` is better than `--key`, which other programs
on the computer can see.

Two more checks cover web pages open in your browser. Every request must name this server in its `Host` header:
`localhost`, a loopback address, the address the request arrived on, the `--host` name, or the `--public-url` host,
with this port. Anything else gets 421 `unknown_host`, which stops DNS rebinding (a page pointing a name it owns at
`127.0.0.1`). And an API call that carries an `Origin` header must come from this server's own pages (403
`cross_origin`). Links to uploaded files are built from the checked `Host` (or the `--public-url`), never from an
unchecked one.

## Examples

- `examples/judge_quickstart.py`: one job of two pairs (two texts, two paintings); it prints the votes as they
  arrive and then the results.
- `examples/live_training_loop.py`: **a toy.** The "model" is three softmax choices that make up a support reply. It
  proposes pairs of replies, people vote, and it updates from their votes (REINFORCE with a pairwise baseline), round
  after round. It shows the shape of a live loop, not a training recipe, and it uses real votes only: with nobody
  voting, nothing changes.
- `examples/client_quickstart.py`: `unroll.tap.TapClient` reading the flower tap server (below).

## Tests

```bash
python -m unittest discover -s tests -t . -v
```

- Unit tests: statistics (including the JavaScript copy, when Node.js is installed), items, the client against a
  scripted fake server, and the command line tool.
- End to end against the local server: the same API contract (`tests/contract.py`) that the hosted API must pass,
  plus restart, expiry and key checks. The examples run for real while the test votes as named test raters.
- The hosted API: `tests/test_hosted.py` runs the contract against `https://api.unroll-pitch.workers.dev` when
  `UNROLL_API_KEY` is set, and is skipped otherwise. With `UNROLL_BASE_URL` it runs against another server, such as
  a local `wrangler dev` of `api/`.

## The flower tap-server client

The first preview (0.1) of the client read the flower tap server of the HackDays run (`pipeline/tap_server.py`).
That client is now `unroll.tap.TapClient`, apart from the job API:

```python
from unroll.tap import TapClient, prepare_round

tap = TapClient("http://127.0.0.1:8790")       # default http://127.0.0.1:8765, the tap server's own default
pair = tap.next_pair("my-rater")              # unroll.tap.Pair: two paintings of one flower
print(tap.count(), tap.results().leader(pair.subject))
```

It has `next_pair(rater)`, `vote(pair, choice, ms, rater)`, `image(key)`, `count()` and `results()`, and
`unroll.tap.prepare_round(...)` writes a round folder the tap server can serve (`examples/client_quickstart.py`,
`tests/test_client_e2e.py`). Its `Pair` and `Results` are tap-server records; the job API's are `unroll.Ballot`,
`unroll.PairResult` and `unroll.JobResults`.

Changes from 0.1:

- The tap-server methods moved from `unroll.Client` to `unroll.tap.TapClient`, and `Pair`, `PaintingScore`,
  `Results` and `prepare_round` are no longer exported from `unroll` itself: import them from `unroll.tap`.
  `TapClient` keeps 0.1's 10 s timeout and sends no API key.
- `Client(url, timeout)` with the timeout as the second positional argument now raises `TypeError`: the second
  argument is `api_key`. Write `Client(url, timeout=10)`.
- `Client()` with no address goes to the default above (`http://127.0.0.1:8800`, or the hosted API with a key)
  instead of `http://127.0.0.1:8765`.
