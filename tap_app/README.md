# Tap app

This folder contains a local build of the phone voting app. Voters pick between paintings of the same flower from our
model. The [hosted demo](https://tap.unroll-pitch.workers.dev) opens with three flower comparisons, followed by illustrations and rotating 3D objects. The result screen shows how long your round took. Votes there count toward the demo.
The training round's taps went through the [Python vote server](../pipeline/tap_server.py)
instead (see [the people's round](../pipeline/README.md#the-peoples-round)).

- `worker/index.js`: one Cloudflare Worker plus one Durable Object (SQLite). Phones send taps over a WebSocket (a plain
  POST as fallback). Names are made on the server from word lists, so nothing a phone sends can reach a screen.
  Speed limits per phone and per address, a ceiling per session, and batched writes for the tap log.
- Hidden check pairs: some pairs are a painting against a broken try. A phone that picks the broken one keeps its
  taps in the count, but they leave the scores.
- Persistent calibration stores the first outcome for each browser and distinct check pair. Returning devices retain
  this evidence across sessions and restarts. On upgrade, accepted checks in the active session are backfilled.
  `GET /api/state` includes `calibration.observed_devices` and `calibration.review_devices` for devices registered
  in this session. Review is a diagnostic signal separate from the existing session score filter. [Pilot protocol](../docs/PILOTS.md)
- The build verifies the catalog and hashes of all 80 reviewed images before publishing. Run `python verify_gallery.py`
  in this folder for the same check.
- `worker/pairs.gen.js`: the pair set of this build. `public/`: the page, built for local use.

```bash
npx wrangler@4 dev --port 8787 --ip 127.0.0.1     # then open http://127.0.0.1:8787
```

API: `GET /api/ws?d=<device>` (phone socket), `POST /api/taps` `{"d": device, "taps": [{"p": pair, "w": 0|1, "ms": n}]}`,
`GET /api/state` (counts per pair, phones, taps, median time to choose). `GET /api/ws?role=lab` is a live view socket for
the Lab board we showed at the demo; that page is not in this folder. To deploy your own copy, set `origin` in
`public/js/config.js` and `connect-src` in `public/_headers` to your address, then `npx wrangler@4 deploy`.
