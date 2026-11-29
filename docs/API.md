# Unroll HTTP API, v1

A lab sends pairs of its model's tries and a question. People open the job's vote link and pick the better try in
each pair. The lab reads the votes back while they arrive, and per pair gets a winner and how sure the votes make it.
The Python SDK ([SDK.md](SDK.md)) wraps every call below; this page is for other languages and for curl.

Two servers implement the same API:

| | Base URL | Auth | Code |
|---|---|---|---|
| Hosted | `https://api.unroll-pitch.workers.dev` | an API key, for lab-side calls | [`api/`](../api): a Cloudflare Worker, one Durable Object (SQLite) per job |
| Local | `http://<your computer>:8800` (`unroll serve`) | without a key, lab-side calls only from that computer; with a key, the key | [`unroll/server.py`](../unroll/server.py): Python standard library, SQLite |

What is real today: both servers work, and the vote pages work on phones. Votes come from whoever opens a vote link.
The planned source of raters, ad slots in mobile games, is not live, and there are no customers yet.

## Contents

- [Conventions](#conventions): auth, JSON, errors, idempotency, limits
- [Items](#items): text, image, audio, video
- Endpoints: [health](#get-v1health), [create a job](#post-v1jobs), [list jobs](#get-v1jobs),
  [get a job](#get-v1jobsid), [add pairs](#post-v1jobsidpairs), [upload a file](#post-v1jobsidmedia),
  [get a file](#get-v1jobsidmediamedia_id), [next pair for a rater](#get-v1jobsidnext),
  [cast a vote](#post-v1jobsidvotes), [read votes (long-poll)](#get-v1jobsidvotes),
  [live stream](#get-v1jobsidstream), [results](#get-v1jobsidresults), [delete](#delete-v1jobsid),
  [vote page](#get-vid)
- [How results are computed](#how-results-are-computed)
- [Hosted limits](#hosted-limits)

Every example below was run with curl against the hosted API on 2026-11-28, in one session on one job, and its output
is pasted unedited (`python -m json.tool` only indents it). The votes were cast by a test rater named
`test-rater-docs`, and the job was deleted at the end. The same commands work against a local server, which needs no key
when you run them on its computer. The examples use bash syntax and two variables:

```bash
BASE=https://api.unroll-pitch.workers.dev       # or http://127.0.0.1:8800 for `unroll serve`
UNROLL_API_KEY=...                              # your key (the local server ignores it unless started with one)
```

## Conventions

**Auth.** Lab-side calls send `Authorization: Bearer <key>`. On the hosted API, creating, listing, reading, changing
and deleting jobs need a key, and a job is visible only to the key that made it (another key gets 404). Rater-side
calls (the vote page, `next`, casting a vote, and fetching a job's files) need no key: anyone with the job id can
vote. The local server started without a key accepts lab-side calls only from programs on its own computer
(`http://127.0.0.1:<port>`, not through a proxy or tunnel) and answers 403 `local_only` to the rest; started with
`UNROLL_SERVE_KEY` (or `--key`) it accepts them from anywhere with that key. The local server also refuses a `Host`
header that does not name it (421) and API calls from other web pages (403 `cross_origin`); see
[SDK.md, "Who can reach it"](SDK.md#who-can-reach-it). Operator-issued key hashes live in the Wrangler `API_KEYS` secret. Self-service key hashes live in
Durable Object storage. On configured deployments, `GET /account` opens the authenticated key management form.
Private-panel deployments require a verified voter for the vote page, next pair, vote submission and job media.
[Registration and private voting](PILOTS.md)

**JSON.** Request bodies are JSON with `Content-Type: application/json` and a `Content-Length` (curl sets both).
Unknown fields are refused, so typos fail loudly. Times are ISO 8601 in UTC. Ids are strings: jobs `j_` plus 16
characters, files `m_` plus 16, pairs whatever you chose (1 to 64 characters from `A-Z a-z 0-9 _ . : -`) or `p1`,
`p2`, ... Rater ids have the same alphabet.

**Errors.** Every error has the same shape and an HTTP status that matches `error.status`:

```json
{"error": {"code": "invalid_request", "message": "votes_per_pair: must be a whole number from 1 to 100", "status": 400}}
```

| Status | `code` | When |
|---|---|---|
| 400 | `invalid_request` | a field is missing, of the wrong type or out of range; the message names it |
| 400 | `invalid_json` | the body is not JSON |
| 401 | `unauthorized` | no key, or an unknown key, where one is needed |
| 403 | `job_limit_reached` | hosted: this key already has 20 live jobs |
| 403 | `local_only` | local, without a key: a lab-side call from another computer or through a proxy |
| 403 | `cross_origin` | local: an API call from a web page the server did not serve |
| 404 | `not_found` | no such job (never existed, expired, deleted, or another key's), file or route |
| 404 | `pair_not_found` | a vote names a pair the job does not have |
| 405 | `method_not_allowed` | the message lists the methods the route takes |
| 409 | `already_voted` | this rater already voted on this pair |
| 409 | `duplicate_pair_id` | a pair id used twice, or reused with different content |
| 409 | `vote_limit_reached` | the job has 100,000 votes |
| 411 | `length_required` | a body without `Content-Length` |
| 413 | `payload_too_large`, `too_many_pairs`, `job_media_full` | over one of the [limits](#limits) |
| 415 | `unsupported_media_type` | the wrong `Content-Type`, or a file that is not what its type says |
| 421 | `unknown_host` | local: the `Host` header names some other server |
| 422 | `idempotency_key_reused` | an `Idempotency-Key` sent again with a different body or vote |
| 429 | `rate_limited` | hosted: too many requests; wait `Retry-After` seconds |
| 500 | `internal` | a bug; the request may be retried |
| 503 | `busy` | hosted: a request with the same `Idempotency-Key` is still running; retry after `Retry-After` |

Clients without a User-Agent of their own may be stopped by Cloudflare in front of the hosted API with a plain-text
`403` ("error code: 1010"). Python's `urllib` default User-Agent is one of them: set any `User-Agent` header. curl
and the SDK are not affected.

**Idempotency.** Creating a job and casting a vote take an `Idempotency-Key` header (1 to 128 characters). Repeating
the request with the same key returns the first answer (200 instead of 201) and does not make a second job or vote.
A key is bound to its request: for a job, the body (compared as JSON, so key order and spacing do not matter); for a
vote, its pair, choice, rater, `ms` and `first`. The same key with a different request gets 422
`idempotency_key_reused`, never the first answer. A job's key lasts as long as the job: once it expires or is
deleted, the key makes a new job. A vote's key is checked within its job.
Uploading the same bytes to a job again returns the same file. Sending a pair again with the same id and the same
content is counted as `unchanged`. So every write can be retried safely after a network error.

**Limits.** The same on both servers (`GET /v1/health` lists them):

| | |
|---|---|
| JSON body | 1,000,000 bytes |
| one file | 5,000,000 bytes; 50,000,000 per job |
| pairs | 500 per request, 2000 per job |
| `ask` | 300 characters; text items 5000; links 2048 |
| `metadata` | 8192 bytes of JSON per job, 2048 per pair |
| `votes_per_pair` | 1 to 100, default 3 |
| `ttl_hours` | 1 to 168 (7 days), default 168; then the job and everything in it are deleted |
| votes | 100,000 per job |
| long-poll `wait` | up to 25 s |

## Items

Each pair has two items, `a` and `b`:

```json
{"type": "text", "text": "Hi! How can I help?"}
{"type": "image", "url": "https://example.com/try_a.png"}
{"type": "image", "media_id": "m_ejfy4bsid3x3suev"}
```

`type` is `text`, `image`, `audio` or `video`. A media item has either an `https://` `url`, which the rater's browser
loads from there, or the `media_id` of a file uploaded to the job. Accepted files: PNG, JPEG, GIF and WebP images;
MP3, WAV, Ogg, FLAC, M4A (`audio/mp4`) and WebM sounds; MP4 and WebM videos. SVG, HTML and anything else are refused,
and the first bytes of every upload must match its `Content-Type`.

## `GET /v1/health`

Is the server up, which one is it, and what are its limits. No key.

```
$ curl -s $BASE/v1/health | python -m json.tool
{
    "ok": true,
    "service": "unroll",
    "backend": "hosted",
    "api_version": "v1",
    "version": "0.2.0",
    "auth": "api_key",
    "limits": {
        "json_body_bytes": 1000000,
        "media_bytes": 5000000,
        "media_bytes_per_job": 50000000,
        "pairs_per_job": 2000,
        "pairs_per_request": 500,
        "ask_chars": 300,
        "text_chars": 5000,
        "url_chars": 2048,
        "id_chars": 64,
        "job_metadata_bytes": 8192,
        "pair_metadata_bytes": 2048,
        "votes_per_pair_max": 100,
        "votes_per_pair_default": 3,
        "ttl_hours_max": 168,
        "ttl_hours_default": 168,
        "votes_per_job": 100000,
        "long_poll_seconds": 25,
        "list_limit_max": 100
    },
    "hosted_limits": {
        "jobs_per_key": 20,
        "jobs_created_per_hour_per_key": 60,
        "requests_per_minute_per_ip": 1500,
        "requests_per_minute_per_key": 1200
    },
    "time": "2026-11-28T21:56:53.327Z"
}
```

The local server answers `"backend": "local"`, `"auth": "none"` (or `"api_key"` when started with a key) and has no
`hosted_limits`.

## `POST /v1/jobs`

Create a job. Key needed (hosted). Body:

| Field | | |
|---|---|---|
| `ask` | optional | the question raters see; default "Which is better?" |
| `pairs` | optional | up to 500 pairs `{"id"?, "a", "b", "metadata"?}`; more with [add pairs](#post-v1jobsidpairs) |
| `votes_per_pair` | optional | votes each pair should get; once it has them it is not shown again |
| `metadata` | optional | any JSON object, returned with the job |
| `ttl_hours` | optional | hours until the job is deleted |

Answers 201 with the job (200 for a repeated `Idempotency-Key`). `vote_url` is the link to share.

```
$ curl -s -X POST $BASE/v1/jobs \
  -H "Authorization: Bearer $UNROLL_API_KEY" \
  -H "Content-Type: application/json" \
  -H "Idempotency-Key: docs-example-1" \
  -d '{"ask": "Which reply is kinder?", "votes_per_pair": 1, "metadata": {"step": 120},
       "pairs": [{"id": "greeting", "a": {"type": "text", "text": "Hi! How can I help?"},
                                    "b": {"type": "text", "text": "State your problem."}}]}' | python -m json.tool
{
    "id": "j_f652vcjnxr4bnxyx",
    "ask": "Which reply is kinder?",
    "status": "open",
    "votes_per_pair": 1,
    "pairs_total": 1,
    "pairs_complete": 0,
    "votes": 0,
    "skips": 0,
    "created_at": "2026-11-28T21:56:53.839Z",
    "expires_at": "2026-12-05T21:56:53.839Z",
    "vote_url": "https://api.unroll-pitch.workers.dev/v/j_f652vcjnxr4bnxyx",
    "metadata": {
        "step": 120
    }
}
```

`status` is `open` while some pair still needs votes and `complete` once every pair has `votes_per_pair` votes (a job
with no pairs is `open`). `votes` counts votes for A or B; "can't decide" answers are counted in `skips`.

The rest of the examples use the job's id:

```bash
JOB=j_f652vcjnxr4bnxyx
```

Without a key, the hosted API refuses:

```
$ curl -s -X POST $BASE/v1/jobs -H "Content-Type: application/json" -d '{"ask": "No key?"}'
{"error":{"code":"unauthorized","message":"creating a job needs an API key: send Authorization: Bearer <key>","status":401}}
```

A field out of range:

```
$ curl -s -X POST $BASE/v1/jobs \
  -H "Authorization: Bearer $UNROLL_API_KEY" \
  -H "Content-Type: application/json" \
  -d '{"ask": "Q?", "votes_per_pair": 0}'
{"error":{"code":"invalid_request","message":"votes_per_pair: must be a whole number from 1 to 100","status":400}}
```

## `POST /v1/jobs/{id}/media`

Upload one file to a job, to use in pairs by its `media_id`. Key needed (hosted). The body is the file's bytes; the
`Content-Type` is its type. Answers 201, or 200 with the existing `media_id` when the job already has these bytes.

```
$ curl -s -X POST $BASE/v1/jobs/$JOB/media \
  -H "Authorization: Bearer $UNROLL_API_KEY" \
  -H "Content-Type: image/png" \
  --data-binary @run/rounds/demo/img/train12_p0.png | python -m json.tool
{
    "media_id": "m_ejfy4bsid3x3suev",
    "type": "image",
    "mime": "image/png",
    "bytes": 55935,
    "sha256": "2ce1cb357cc0cd7bbf158c9c13aa9231a48e8da5b02f89ab3ec6c02616c56428"
}
```

The second painting, `train12_p1.png`, was uploaded the same way and got `m_vjkckzxih3y2bbj5`:

```bash
M1=m_ejfy4bsid3x3suev
M2=m_vjkckzxih3y2bbj5
```

## `POST /v1/jobs/{id}/pairs`

Add up to 500 pairs to a job. Key needed (hosted). Body: `{"pairs": [...]}`. Pairs without an id get the next free
`p<n>`. Answers 201 with how many were added, how many were already there with the same id and content
(`unchanged`), and the job's new total.

```
$ curl -s -X POST $BASE/v1/jobs/$JOB/pairs \
  -H "Authorization: Bearer $UNROLL_API_KEY" \
  -H "Content-Type: application/json" \
  -d "{\"pairs\": [{\"id\": \"painting\", \"a\": {\"type\": \"image\", \"media_id\": \"$M1\"},
                                     \"b\": {\"type\": \"image\", \"media_id\": \"$M2\"}}]}"
{"added":1,"unchanged":0,"pairs_total":2}
```

## `GET /v1/jobs/{id}`

A job's state and counts (the same object `POST /v1/jobs` returns). Key needed (hosted). With `?include=pairs` it
also lists every pair; an uploaded file then also has the `url` it is served from.

```
$ curl -s "$BASE/v1/jobs/$JOB?include=pairs" -H "Authorization: Bearer $UNROLL_API_KEY" | python -m json.tool
{
    "id": "j_f652vcjnxr4bnxyx",
    "ask": "Which reply is kinder?",
    "status": "open",
    "votes_per_pair": 1,
    "pairs_total": 2,
    "pairs_complete": 0,
    "votes": 0,
    "skips": 0,
    "created_at": "2026-11-28T21:56:53.839Z",
    "expires_at": "2026-12-05T21:56:53.839Z",
    "vote_url": "https://api.unroll-pitch.workers.dev/v/j_f652vcjnxr4bnxyx",
    "metadata": {
        "step": 120
    },
    "pairs": [
        {
            "id": "greeting",
            "a": {
                "type": "text",
                "text": "Hi! How can I help?"
            },
            "b": {
                "type": "text",
                "text": "State your problem."
            },
            "metadata": {}
        },
        {
            "id": "painting",
            "a": {
                "type": "image",
                "media_id": "m_ejfy4bsid3x3suev",
                "url": "https://api.unroll-pitch.workers.dev/v1/jobs/j_f652vcjnxr4bnxyx/media/m_ejfy4bsid3x3suev"
            },
            "b": {
                "type": "image",
                "media_id": "m_vjkckzxih3y2bbj5",
                "url": "https://api.unroll-pitch.workers.dev/v1/jobs/j_f652vcjnxr4bnxyx/media/m_vjkckzxih3y2bbj5"
            },
            "metadata": {}
        }
    ]
}
```

## `GET /v1/jobs/{id}/media/{media_id}`

The bytes of an uploaded file, with its type. No key: the vote page loads files from here. Files are served with
`Content-Security-Policy: default-src 'none'; sandbox` and `X-Content-Type-Options: nosniff`.

```
$ curl -s -o painting.png -w "%{http_code} %{content_type} %{size_download} bytes\n" $BASE/v1/jobs/$JOB/media/$M1
200 image/png 55935 bytes
```

## `GET /v1/jobs`

Your live jobs, newest first. Key needed (hosted); the local server lists all of its jobs. Query: `limit` (1 to 100,
default 20) and `cursor` (the `next_cursor` of the previous page).

```
$ curl -s "$BASE/v1/jobs?limit=10" -H "Authorization: Bearer $UNROLL_API_KEY" | python -m json.tool
{
    "jobs": [
        {
            "id": "j_f652vcjnxr4bnxyx",
            "ask": "Which reply is kinder?",
            "status": "open",
            "votes_per_pair": 1,
            "pairs_total": 2,
            "pairs_complete": 0,
            "votes": 0,
            "skips": 0,
            "created_at": "2026-11-28T21:56:53.839Z",
            "expires_at": "2026-12-05T21:56:53.839Z",
            "vote_url": "https://api.unroll-pitch.workers.dev/v/j_f652vcjnxr4bnxyx",
            "metadata": {
                "step": 120
            }
        }
    ],
    "next_cursor": null
}
```

## `GET /v1/jobs/{id}/next`

The pair a rater should judge next. No key. Query: `rater`, the rater's id (the vote page makes a random one and
keeps it in the browser). The server picks a pair this rater has not answered and that still needs votes, preferring
pairs with the fewest votes. For 60 s it counts the pair as taken by this rater, so that raters arriving at the same
time are spread over different pairs. `order` is the order to show the two
items in (`order[0]` first, at the top or on the left), random for every call.

```
$ curl -s "$BASE/v1/jobs/$JOB/next?rater=test-rater-docs" | python -m json.tool
{
    "job": {
        "id": "j_f652vcjnxr4bnxyx",
        "ask": "Which reply is kinder?",
        "votes_per_pair": 1,
        "pairs_total": 2
    },
    "pair": {
        "id": "greeting",
        "a": {
            "type": "text",
            "text": "Hi! How can I help?"
        },
        "b": {
            "type": "text",
            "text": "State your problem."
        },
        "order": [
            "b",
            "a"
        ]
    },
    "reason": null,
    "rater_votes": 0
}
```

When there is nothing to show, `pair` is `null` and `reason` says why: `no_pairs` (the job has none yet),
`job_complete` (every pair has its votes) or `rater_done` (this rater has answered every pair that still needs
votes). After the votes below:

```
$ curl -s "$BASE/v1/jobs/$JOB/next?rater=test-rater-docs-2"
{"job":{"id":"j_f652vcjnxr4bnxyx","ask":"Which reply is kinder?","votes_per_pair":1,"pairs_total":2},"pair":null,"reason":"job_complete","rater_votes":0}
```

## `POST /v1/jobs/{id}/votes`

Record one person's answer. No key. Body:

| Field | | |
|---|---|---|
| `pair_id` | required | the pair |
| `choice` | required | `"a"`, `"b"`, or `"skip"` for "can't decide" |
| `rater` | required | the rater's id, as sent to `next` |
| `ms` | optional | how long the rater looked before answering, in milliseconds |
| `first` | optional | the item shown first (`order[0]` from `next`), to check for a position bias |

A rater answers each pair once. Answers 201 with the stored vote; `seq` numbers a job's votes 1, 2, 3, ...

```
$ curl -s -X POST $BASE/v1/jobs/$JOB/votes \
  -H "Content-Type: application/json" \
  -H "Idempotency-Key: docs-vote-1" \
  -d '{"pair_id": "greeting", "choice": "a", "rater": "test-rater-docs", "ms": 1840, "first": "b"}'
{"vote":{"seq":1,"pair_id":"greeting","choice":"a","rater":"test-rater-docs","ms":1840,"first":"b","at":"2026-11-28T21:56:56.703Z"}}
```

A second answer from the same rater on the same pair:

```
$ curl -s -X POST $BASE/v1/jobs/$JOB/votes \
  -H "Content-Type: application/json" \
  -d '{"pair_id": "greeting", "choice": "b", "rater": "test-rater-docs"}'
{"error":{"code":"already_voted","message":"rater 'test-rater-docs' already voted on pair 'greeting'","status":409}}
```

Votes must come from people. The tests in this repository vote only as raters named `test-rater-...`.

## `GET /v1/jobs/{id}/votes`

The votes with `seq` greater than `after`, oldest first. Key needed (hosted). Query: `after` (default 0), `limit`
(1 to 1000, default 500) and `wait` (0 to 25 seconds). With `wait`, when there is no newer vote yet, the server holds
the request until one arrives or `wait` runs out: a long-poll. Pass `next_after` as the next `after`. The SDK's
`job.stream()` and `job.wait()` are built on this call.

```
$ curl -s "$BASE/v1/jobs/$JOB/votes?after=0&wait=10" -H "Authorization: Bearer $UNROLL_API_KEY"
{"votes":[{"seq":1,"pair_id":"greeting","choice":"a","rater":"test-rater-docs","ms":1840,"first":"b","at":"2026-11-28T21:56:56.703Z"}],"next_after":1,"has_more":false,"status":"open","votes_total":1}
```

## `GET /v1/jobs/{id}/stream`

The same votes as [server-sent events](https://html.spec.whatwg.org/multipage/server-sent-events.html): first every
vote so far, then each new vote as it is cast. Key needed (hosted). Each vote is an event `vote` whose `id` is its
`seq`; a reconnecting client sends `Last-Event-ID` (or `?after=`) and gets only newer votes. A comment line (`:`) is
sent every 15 s to keep the connection open. The stream ends with an event `complete` once every pair has its votes,
or `gone` if the job is deleted or expires.

Before this example, a second vote was cast on the other pair:

```bash
curl -s -X POST "$BASE/v1/jobs/$JOB/votes" -H "Content-Type: application/json" \
  -d '{"pair_id": "painting", "choice": "b", "rater": "test-rater-docs", "first": "a"}' > /dev/null
```

```
$ curl -sN $BASE/v1/jobs/$JOB/stream -H "Authorization: Bearer $UNROLL_API_KEY"
retry: 3000

id: 1
event: vote
data: {"seq":1,"pair_id":"greeting","choice":"a","rater":"test-rater-docs","ms":1840,"first":"b","at":"2026-11-28T21:56:56.703Z"}

id: 2
event: vote
data: {"seq":2,"pair_id":"painting","choice":"b","rater":"test-rater-docs","ms":null,"first":"a","at":"2026-11-28T21:56:57.135Z"}

event: complete
data: {"votes_total":2}
```

## `GET /v1/jobs/{id}/results`

Every pair's votes and what they support, as of now. Key needed (hosted). See
[how results are computed](#how-results-are-computed); `method` repeats it in one line.

```
$ curl -s $BASE/v1/jobs/$JOB/results -H "Authorization: Bearer $UNROLL_API_KEY" | python -m json.tool
{
    "job_id": "j_f652vcjnxr4bnxyx",
    "ask": "Which reply is kinder?",
    "status": "complete",
    "votes_per_pair": 1,
    "votes": 2,
    "skips": 0,
    "last_seq": 2,
    "method": "Per pair: votes for A and B (skips are not votes); winner by majority; interval_a = Wilson 95% interval for the share of raters preferring A; p_a_better = P(share > 1/2) under a uniform Beta(1,1) prior; confidence = max(p_a_better, 1 - p_a_better). Assumes independent votes from one rater population.",
    "pairs": [
        {
            "id": "greeting",
            "votes_a": 1,
            "votes_b": 0,
            "votes": 1,
            "share_a": 1,
            "interval_a": [
                0.20654931437723745,
                1
            ],
            "p_a_better": 0.75,
            "winner": "a",
            "confidence": 0.75,
            "skips": 0,
            "complete": true,
            "metadata": {}
        },
        {
            "id": "painting",
            "votes_a": 0,
            "votes_b": 1,
            "votes": 1,
            "share_a": 0,
            "interval_a": [
                0,
                0.7934506856227626
            ],
            "p_a_better": 0.25,
            "winner": "b",
            "confidence": 0.75,
            "skips": 0,
            "complete": true,
            "metadata": {}
        }
    ]
}
```

## `DELETE /v1/jobs/{id}`

Delete a job with its pairs, files and votes. Key needed (hosted). The vote link stops working, and open streams get
`gone`.

```
$ curl -s -X DELETE $BASE/v1/jobs/$JOB -H "Authorization: Bearer $UNROLL_API_KEY"
{"deleted":true,"id":"j_f652vcjnxr4bnxyx"}

$ curl -s $BASE/v1/jobs/$JOB -H "Authorization: Bearer $UNROLL_API_KEY"
{"error":{"code":"not_found","message":"No job 'j_f652vcjnxr4bnxyx': it never existed, expired, or was deleted.","status":404}}
```

## `GET /v/{id}`

The vote page: one question, two items, one tap. It works on phones and laptops, shows images, text, sound (with a
play button) and video (muted, looping), and has a "Can't decide" button. It calls `next` and `votes` above. Vote
pages are public, but `noindex`: every response carries `X-Robots-Tag: noindex, nofollow`, and `/robots.txt`
disallows everything. Inline scripts are allowed by hash in a `Content-Security-Policy`, without `unsafe-inline`.

```
$ curl -s -D - -o /dev/null $BASE/v/$JOB | grep -i -E "^(HTTP|content-type|x-robots-tag)"
HTTP/1.1 200 OK
Content-Type: text/html; charset=utf-8
X-Robots-Tag: noindex, nofollow
```

(This ran before the job was deleted, right after the file download above.)

The local server also serves a lab page at `/` with every job's vote link and QR code (hosted: a short page about
the API).

## How results are computed

For each pair, with `a` votes for A and `b` for B (skips are not counted):

- `share_a = a / (a + b)`, or `null` without votes.
- `winner` is the side with more votes, or `null` on a tie.
- `interval_a` is the Wilson score interval at 95% (z = 1.959964) for the share of raters who prefer A.
- `p_a_better` is the probability that more than half of raters prefer A, given the votes and a uniform prior on
  that share: the mass above 1/2 of a Beta(a + 1, b + 1) distribution, which equals
  P(Binomial(a + b + 1, 1/2) <= a). It is computed exactly, in log space for large counts.
- `confidence = max(p_a_better, 1 - p_a_better)`.

For example, 1 to 0 gives 0.75, 2 to 1 gives 0.6875, 3 to 0 gives 0.9375 and 5 to 0 gives 0.984375. The local
server computes this in `unroll/stats.py` and the hosted API in `api/src/stats.js`; `tests/test_stats.py` checks that
the two agree to 12 decimal places on every count up to 25 to 25.

The numbers assume independent votes from one population of raters. Rater ids are not accounts: one person can vote
again from another browser.

## Hosted limits

On top of the [limits](#limits) above, the hosted API has:

- 20 live jobs per key, and 60 new jobs per hour per key;
- 1500 requests a minute per network address (an IPv6 address counts by its /64), and 1200 a minute per key.
  Cloudflare counts these per location, so they are approximate;
- jobs are deleted when `ttl_hours` runs out, by an alarm in the job's Durable Object.

Deploying your own copy: [`api/wrangler.jsonc`](../api/wrangler.jsonc) and [`api/keys.py`](../api/keys.py).
