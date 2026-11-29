// Unroll tap, hosted on Cloudflare (free plan): static pages in ./public, and this script for /api/* only.
//
// One Durable Object ("Room", SQLite storage) holds the taps of the current session. Phones talk to it over one
// WebSocket each (a tap is a small message, not a request), with a plain POST as the fallback. The Lab view gets
// the taps pushed over its own WebSocket.
//
//   GET  /api/ws?d=<device>           phone socket.  in: {"t":"tap","p":pair,"w":0|1,"ms":n,"c":n}   out: hi, ok, slow, no, reset
//   GET  /api/ws?role=lab             live view socket. out: snap, taps
//   POST /api/taps                    fallback for phones without a socket: {"d":device,"taps":[...]}
//   GET  /api/state                   snapshot: counts per pair, phones, taps, median time to choose
//
// (The deployed version also has host-only routes behind a secret key: new session, lock, export. They are not part
// of this public copy.)
//
// What a phone can and cannot do (the audit list is in ../README.md):
//   - It never sends text that reaches a screen. Names are made here from two word lists.
//   - It can only name a pair that was shipped with this build, and judge each pair once per session.
//   - It has a speed limit; so has its network address; new phones per address are limited too.
//   - Sessions cap phones and taps. Tap events are batched; objective control answers are stored on acceptance.
//   - Hidden check pairs: a phone that picks the broken painting is marked; its taps stay in the count and leave the scores.
//   - Test taps go to a separate test Worker, never to this one.
import { DurableObject } from "cloudflare:workers";
import { Reputation } from "./reputation.js";
import { PAIRS, PAIRS_VERSION } from "./pairs.gen.js";

const LIMITS = {
  msgBytes: 512,          // one socket message
  bodyBytes: 4096,        // one POST body
  tapsPerPost: 30,
  devRate: 3, devBurst: 12,          // taps a second from one phone (a finger does one or two)
  ipRate: 400, ipBurst: 800,         // taps a second from one network address (a whole room can share one)
  joinRate: 10, joinBurst: 300,      // new phones a second from one address (a whole room can share one)
  ipDevices: 600,                    // phones from one address in a session
  devices: 3000,                     // phones in a session
  taps: 40000,                       // taps in a session
  sockets: 4000, socketsPerDevice: 2,
  labs: 30,                          // Lab view sockets without the key
  socketRate: 12, socketBurst: 40,   // messages a second on one socket before it is closed
  stateRate: 3, stateBurst: 12,      // GET /api/state a second from one address
};
const RECENT = 40;
const FLUSH_MS = 1000;      // regular tap events share a batch write
const BROADCAST_MS = 200;
const PAIR_INDEX = new Map(PAIRS.map((p, i) => [p[0], i]));

// names are made here, never typed: nothing a phone sends can put a word on the projector
const WORDS = ["Amber", "Azure", "Bold", "Bright", "Calm", "Coral", "Dewy", "Early", "Fair", "Gentle", "Gold", "Happy",
  "Ivory", "Jade", "Keen", "Kind", "Late", "Lucky", "Merry", "Mild", "Misty", "Noble", "Olive", "Opal", "Pale", "Proud",
  "Quiet", "Rosy", "Ruby", "Shy", "Silver", "Soft", "Sunny", "Swift", "Tall", "Tidy", "Velvet", "Warm", "Wild", "Young",
  "Brave", "Clear", "Cool", "Deep", "Fresh", "Glad", "Light", "Neat"];
const NAMES = ["Poppy", "Iris", "Tulip", "Peony", "Rose", "Daisy", "Lily", "Aster", "Lotus", "Dahlia", "Violet", "Orchid",
  "Clover", "Jasmine", "Zinnia", "Azalea", "Lilac", "Crocus", "Freesia", "Camellia", "Pansy", "Lupin", "Mallow", "Thistle",
  "Cosmos", "Primrose", "Mimosa", "Begonia", "Fuchsia", "Heather", "Hyacinth", "Magnolia", "Marigold", "Petunia", "Salvia",
  "Verbena", "Yarrow", "Sorrel", "Bluebell", "Snowdrop"];
const HUES = [232, 262, 292, 328, 8, 28, 46, 96, 150, 176, 200];
const COMBOS = WORDS.length * NAMES.length;

const json = (data, status = 200) =>
  new Response(JSON.stringify(data), {
    status,
    headers: { "Content-Type": "application/json; charset=utf-8", "Cache-Control": "no-store", "X-Content-Type-Options": "nosniff" },
  });
const refuse = (status, error) => json({ ok: false, error }, status);

function hash32(text) {  // FNV-1a
  let h = 0x811c9dc5;
  for (let i = 0; i < text.length; i++) { h ^= text.charCodeAt(i); h = Math.imul(h, 0x01000193); }
  return h >>> 0;
}
const cleanId = (text) => (typeof text === "string" && /^[A-Za-z0-9_-]{8,32}$/.test(text) ? text : "");

/** The address limits are counted on: IPv4 as it is, IPv6 by its /64 (one phone or one home owns a whole /64). */
function ipKey(ip) {
  if (!ip || !ip.includes(":")) return ip || "none";
  const [head, tail] = ip.split("::");
  let parts = head ? head.split(":") : [];
  if (tail !== undefined) {
    const end = tail ? tail.split(":") : [];
    while (parts.length + end.length < 8) parts.push("0");
    parts = parts.concat(end);
  }
  return parts.slice(0, 4).map((x) => x.replace(/^0+(?=.)/, "").toLowerCase()).join(":") + "::/64";
}

function take(bucket, rate, burst, now) {
  bucket.t = Math.min(burst, bucket.t + ((now - bucket.at) / 1000) * rate);
  bucket.at = now;
  if (bucket.t < 1) return false;
  bucket.t -= 1;
  return true;
}

/** Read a JSON body, giving up as soon as it is larger than `max` bytes. */
async function readJson(request, max) {
  if (Number(request.headers.get("Content-Length") || 0) > max) return { error: 413 };
  if (!request.body) return { value: {} };
  const reader = request.body.getReader();
  const chunks = [];
  let size = 0;
  for (;;) {
    const { done, value } = await reader.read();
    if (done) break;
    size += value.byteLength;
    if (size > max) {
      try { await reader.cancel(); } catch (e) { /* already closed */ }
      return { error: 413 };
    }
    chunks.push(value);
  }
  const bytes = new Uint8Array(size);
  let at = 0;
  for (const c of chunks) { bytes.set(c, at); at += c.byteLength; }
  try {
    const value = JSON.parse(new TextDecoder().decode(bytes));
    return value && typeof value === "object" && !Array.isArray(value) ? { value } : { error: 400 };
  } catch (e) {
    return { error: 400 };
  }
}

export default {
  async fetch(request, env) {
    const url = new URL(request.url);
    const path = url.pathname;
    if (!path.startsWith("/api/")) return env.ASSETS.fetch(request);

    // Same site only. A browser on another site always says where it comes from; such a request is refused, and no
    // CORS header is ever sent, so another site can neither read an answer nor post a tap in a visitor's name.
    const origin = request.headers.get("Origin");
    if (origin && origin !== url.origin) return refuse(403, "other sites may not call this");
    if (request.method === "OPTIONS") return new Response(null, { status: 204, headers: { Allow: "GET, POST" } });

    const ip = ipKey(request.headers.get("CF-Connecting-IP") || "");
    const room = env.ROOM.get(env.ROOM.idFromName("main"), { locationHint: "eeur" });
    const method = request.method;

    if (path === "/api/ws") {
      if (method !== "GET" || (request.headers.get("Upgrade") || "").toLowerCase() !== "websocket") return refuse(426, "a socket is expected here");
      if (!origin) return refuse(403, "other sites may not call this");
      const forward = new Request(request);
      forward.headers.set("X-Unroll-IP", ip);   // set here, so a caller cannot supply its own
      return room.fetch(forward);
    }

    if (path === "/api/state") {
      if (method !== "GET") return refuse(405, "GET only");
      const out = await room.state(ip);
      return out === null ? refuse(429, "too fast") : new Response(out, { headers: { "Content-Type": "application/json; charset=utf-8", "Cache-Control": "no-store" } });
    }

    if (path === "/api/taps") {
      if (method !== "POST") return refuse(405, "POST only");
      if (!(request.headers.get("Content-Type") || "").toLowerCase().startsWith("application/json")) return refuse(415, "JSON only");
      const body = await readJson(request, LIMITS.bodyBytes);
      if (body.error) return refuse(body.error, body.error === 413 ? "too large" : "bad JSON");
      return json(await room.httpTaps(ip, body.value));
    }

    return refuse(404, "not found");
  },
};

export class Room extends DurableObject {
  constructor(ctx, env) {
    super(ctx, env);
    this.sql = ctx.storage.sql;
    this.reputation = new Reputation(this.sql);
    this.sql.exec("CREATE TABLE IF NOT EXISTS meta (k TEXT PRIMARY KEY, v TEXT NOT NULL)");
    this.sql.exec("CREATE TABLE IF NOT EXISTS batches (id INTEGER PRIMARY KEY AUTOINCREMENT, session INTEGER NOT NULL, t REAL NOT NULL, body TEXT NOT NULL)");
    this.session = Number(this.meta("session") || 1);
    this.locked = this.meta("locked") === "1";
    this.started = Number(this.meta("started") || 0) || Date.now() / 1000;
    this.ips = new Map();          // address -> { devices, join, tap, state } (never stored)
    this.junk = new WeakMap();     // socket -> message bucket
    this.pending = [];             // entries not yet in storage
    this.outbox = [];              // taps not yet sent to the Lab views
    this.flushTimer = null;
    this.castTimer = null;
    this.stateCache = { at: 0, text: "" };
    this.resetMemory();
    const needsBackfill = this.meta("control_answers_v1") !== "1";
    this.replay(needsBackfill);
    if (needsBackfill) this.setMeta("control_answers_v1", "1");
    // "ping" is answered without waking this object, so idle phones cost nothing
    ctx.setWebSocketAutoResponse(new WebSocketRequestResponsePair("ping", "pong"));
  }

  meta(key) {
    const row = this.sql.exec("SELECT v FROM meta WHERE k = ?", key).toArray()[0];
    return row ? row.v : null;
  }
  setMeta(key, value) {
    this.sql.exec("INSERT INTO meta (k, v) VALUES (?, ?) ON CONFLICT (k) DO UPDATE SET v = excluded.v", key, String(value));
  }

  resetMemory() {
    this.devices = new Map();      // device id -> record
    this.byN = [];                 // public number -> record
    this.usedNames = new Set();
    this.counts = new Int32Array(PAIRS.length * 2);   // per pair: picks of a, picks of b; phones that failed a check are left out
    this.total = 0;
    this.seq = 0;
    this.people = 0;               // phones with at least one tap
    this.checked = 0;              // phones that met at least one hidden check
    this.flagged = 0;              // phones that picked the broken painting in a check
    this.recent = [];
    this.times = [];
    this.ms = [];
    this.medianCache = { at: 0, value: null };
    for (const state of this.ips.values()) state.devices = 0;
  }

  /** After a restart or a sleep: rebuild the counts from storage, in the order things happened. */
  replay(backfill) {
    for (const row of this.sql.exec("SELECT body FROM batches WHERE session = ? ORDER BY id", this.session)) {
      let entries;
      try { entries = JSON.parse(row.body); } catch (e) { continue; }
      for (const e of entries) {
        if (e[0] === "j") this.addDevice(e[1], e[2], e[3]);
        else if (e[0] === "t") {
          const dev = this.byN[e[2]], idx = PAIR_INDEX.get(e[3]);
          if (dev && idx !== undefined && !dev.done.has(idx)) this.applyTap(dev, idx, e[4] ? 1 : 0, e[5], e[1], backfill);
        }
      }
    }
  }

  // ---------------------------------------------------------------- phones
  ipState(ip, now) {
    let s = this.ips.get(ip);
    if (!s) {
      if (this.ips.size > 20000) this.ips.clear();
      s = { devices: 0, join: { t: LIMITS.joinBurst, at: now }, tap: { t: LIMITS.ipBurst, at: now }, state: { t: LIMITS.stateBurst, at: now } };
      this.ips.set(ip, s);
    }
    return s;
  }

  addDevice(d, nameIdx, hueIdx) {
    const dev = {
      profile: this.reputation.profile(d), d, n: this.byN.length, name: WORDS[nameIdx % WORDS.length] + " " + NAMES[Math.floor(nameIdx / WORDS.length) % NAMES.length],
      hue: HUES[hueIdx % HUES.length], taps: 0, done: new Map(), last: 0, checks: 0, fails: 0, flagged: false,
      bucket: { t: LIMITS.devBurst, at: 0 },
    };
    this.devices.set(d, dev);
    this.byN.push(dev);
    this.usedNames.add(nameIdx);
    return dev;
  }

  /** The record of a phone, made on its first contact. Returns {dev} or {why: "locked" | "full" | "slow"}. */
  register(d, ip, free) {
    const known = this.devices.get(d);
    if (known) return { dev: known };
    const now = Date.now();
    if (this.locked) return { why: "locked" };
    if (this.devices.size >= LIMITS.devices) return { why: "full" };
    const state = this.ipState(ip, now);
    if (!free) {
      if (state.devices >= LIMITS.ipDevices) return { why: "full" };
      if (!take(state.join, LIMITS.joinRate, LIMITS.joinBurst, now)) return { why: "slow" };
    }
    state.devices++;
    const h = hash32(d);
    let nameIdx = h % COMBOS;
    for (let k = 0; k < 64 && this.usedNames.has(nameIdx); k++) nameIdx = (nameIdx + 7919) % COMBOS;   // two phones, two names
    const hueIdx = (h >>> 11) % HUES.length;
    const dev = this.addDevice(d, nameIdx, hueIdx);
    this.pending.push(["j", d, nameIdx, hueIdx]);
    this.flushSoon();
    return { dev };
  }

  hello(dev) {
    return {
      t: "hi", name: dev.name, hue: dev.hue, session: this.session, v: PAIRS_VERSION, total: this.total,
      done: Array.from(dev.done.keys(), (i) => PAIRS[i][0]),
    };
  }

  /** Count one accepted tap (live or replayed). */
  applyTap(dev, idx, w, ms, t, recordControl = true) {
    const good = PAIRS[idx][1];
    if (recordControl && good !== null) {
      this.reputation.record(dev.d, PAIRS[idx][0], w === good);
      dev.profile = this.reputation.profile(dev.d);
    }
    dev.done.set(idx, w);
    if (dev.taps === 0) this.people++;
    dev.taps++;
    dev.last = t;
    if (good !== null) {
      if (dev.checks === 0) this.checked++;
      dev.checks++;
      if (w !== good) {
        dev.fails++;
        if (!dev.flagged) {            // from here on this phone's taps leave the scores, the earlier ones too
          dev.flagged = true;
          this.flagged++;
          for (const [i, side] of dev.done) if (i !== idx) this.counts[i * 2 + side]--;
        }
      }
    }
    if (!dev.flagged) this.counts[idx * 2 + w]++;
    this.total++;
    this.seq++;
    this.times.push(t);
    if (this.times.length > 20000) this.times.splice(0, 5000);
    this.ms.push(ms);
    if (this.ms.length > 5000) this.ms.splice(0, 1000);
    const rec = { seq: this.seq, t, device: "n" + dev.n, name: dev.name, hue: dev.hue, p: PAIRS[idx][0], w, ms, k: dev.taps };
    this.recent.push(rec);
    if (this.recent.length > RECENT) this.recent.shift();
    return rec;
  }

  /** One tap from a phone. The answer is {t:"ok", c, r}: r 0 counted, 1 already had it, 2 refused for good; or {t:"slow", c}. */
  tap(dev, ip, m) {
    const c = Number.isFinite(m.c) ? Math.trunc(m.c) : 0;
    const idx = typeof m.p === "string" ? PAIR_INDEX.get(m.p) : undefined;
    if (idx === undefined || (m.w !== 0 && m.w !== 1)) return { t: "ok", c, r: 2 };
    if (dev.done.has(idx)) return { t: "ok", c, r: 1 };
    if (this.total >= LIMITS.taps) return { t: "ok", c, r: 2 };
    const now = Date.now();
    if (!take(dev.bucket, LIMITS.devRate, LIMITS.devBurst, now)) return { t: "slow", c };
    if (!take(this.ipState(ip, now).tap, LIMITS.ipRate, LIMITS.ipBurst, now)) return { t: "slow", c };
    const ms = Math.max(0, Math.min(Number.isFinite(m.ms) ? Math.round(m.ms) : 0, 600000));
    const rec = this.applyTap(dev, idx, m.w, ms, now / 1000);
    this.pending.push(["t", rec.t, dev.n, rec.p, m.w, ms]);
    this.flushSoon();
    this.outbox.push(rec);
    this.castSoon();
    return { t: "ok", c, r: 0 };
  }

  async httpTaps(ip, body) {
    const d = cleanId(body.d);
    if (!d) return { ok: false, why: "bad" };
    const reg = this.register(d, ip, false);
    if (!reg.dev) return { ok: false, why: reg.why };
    const taps = Array.isArray(body.taps) ? body.taps.slice(0, LIMITS.tapsPerPost) : [];
    const acks = taps.map((m) => (m && typeof m === "object" ? this.tap(reg.dev, ip, m) : { t: "ok", c: 0, r: 2 }));
    return { ok: true, hi: this.hello(reg.dev), acks };
  }

  // ---------------------------------------------------------------- storage and the Lab views
  flushSoon() {
    if (this.flushTimer === null) this.flushTimer = setTimeout(() => { this.flushTimer = null; this.flush(); }, FLUSH_MS);
  }
  flush() {
    if (!this.pending.length) return;
    const batch = this.pending;
    this.pending = [];
    try {
      this.sql.exec("INSERT INTO batches (session, t, body) VALUES (?, ?, ?)", this.session, Date.now() / 1000, JSON.stringify(batch));
    } catch (e) {
      // storage refused (for example the free plan's daily quota): the counts in memory stay right and the Lab view
      // keeps working; the entries wait here and go out with the next write
      this.pending = batch.concat(this.pending).slice(-50000);
      this.storageError = String(e && e.message ? e.message : e).slice(0, 200);
    }
  }

  castSoon() {
    if (this.castTimer === null) this.castTimer = setTimeout(() => { this.castTimer = null; this.cast(); }, BROADCAST_MS);
  }
  countsObject() {
    const out = {};
    PAIRS.forEach((p, i) => { out[p[0]] = [this.counts[i * 2], this.counts[i * 2 + 1]]; });
    return out;
  }
  numbers() {
    return { total: this.total, people: this.people, joined: this.ctx.getWebSockets("tap").length, checked: this.checked, flagged: this.flagged, locked: this.locked };
  }
  cast() {
    const labs = this.ctx.getWebSockets("lab");
    const taps = this.outbox.length > 80 ? this.outbox.slice(-80) : this.outbox;   // a burst: the newest are drawn, all are counted
    this.outbox = [];
    if (!labs.length) return;
    const text = JSON.stringify({ t: "taps", taps, seq: this.seq, now: Date.now() / 1000, median_ms: this.median(), counts: this.countsObject(), ...this.numbers() });
    for (const ws of labs) { try { ws.send(text); } catch (e) { /* a viewer that left */ } }
  }

  median() {
    const now = Date.now();
    if (now - this.medianCache.at > 1000) {
      const s = this.ms.slice().sort((a, b) => a - b), mid = s.length >> 1;
      this.medianCache = { at: now, value: s.length ? Math.round(s.length % 2 ? s[mid] : (s[mid - 1] + s[mid]) / 2) : null };
    }
    return this.medianCache.value;
  }

  snapshot() {
    const now = Date.now() / 1000;
    const bins = new Array(60).fill(0);
    for (let i = this.times.length - 1; i >= 0; i--) {
      const age = Math.floor(now - this.times[i]);
      if (age >= 60) break;
      if (age >= 0) bins[59 - age]++;
    }
    const devices = this.byN.filter((d) => d.taps > 0).sort((a, b) => b.last - a.last).slice(0, 200)
      .map((d) => ({ id: "n" + d.n, name: d.name, hue: d.hue, taps: d.taps, last: d.last, sim: false }));
    const snap = {
      t: "snap", seq: this.seq, session: this.session, started: this.started, now, v: PAIRS_VERSION,
      real: this.total, sim: 0, per_sec: bins, median_ms: this.median(), devices, recent: this.recent,
      counts: this.countsObject(), ...this.numbers(),
      calibration: {
        observed_devices: this.byN.filter(d => d.profile.checks > 0).length,
        review_devices: this.byN.filter(d => d.profile.review).length,
      },
    };
    return snap;
  }

  async state(ip) {
    const now = Date.now();
    if (!take(this.ipState(ip, now).state, LIMITS.stateRate, LIMITS.stateBurst, now)) return null;
    if (now - this.stateCache.at > 400) this.stateCache = { at: now, text: JSON.stringify(this.snapshot()) };
    return this.stateCache.text;
  }

  // ---------------------------------------------------------------- sockets
  async fetch(request) {
    if ((request.headers.get("Upgrade") || "").toLowerCase() !== "websocket") return refuse(426, "a socket is expected here");
    const url = new URL(request.url);
    const ip = request.headers.get("X-Unroll-IP") || "none";
    if (this.ctx.getWebSockets().length >= LIMITS.sockets) return refuse(503, "full");
    const lab = url.searchParams.get("role") === "lab";
    const d = lab ? "" : cleanId(url.searchParams.get("d"));
    if (!lab && !d) return refuse(400, "no device");
    const [client, server] = Object.values(new WebSocketPair());

    if (lab) {
      this.ctx.acceptWebSocket(server, ["lab"]);
      server.serializeAttachment({ role: "lab", at: Date.now() });
      const open = this.ctx.getWebSockets("lab").map((ws) => ({ ws, a: ws.deserializeAttachment() || {} }));
      open.sort((x, y) => (x.a.at || 0) - (y.a.at || 0));
      while (open.length > LIMITS.labs) { try { open.shift().ws.close(4001, "too many viewers"); } catch (e) { /* gone */ } }
      server.send(JSON.stringify(this.snapshot()));
      return new Response(null, { status: 101, webSocket: client });
    }

    const reg = this.register(d, ip, false);
    if (!reg.dev) {   // say why over the socket, then close: the page shows "closed" or tries again later
      this.ctx.acceptWebSocket(server, ["no"]);
      server.serializeAttachment({ role: "no" });
      server.send(JSON.stringify({ t: "no", why: reg.why }));
      server.close(4003, reg.why);
      return new Response(null, { status: 101, webSocket: client });
    }
    const old = this.ctx.getWebSockets("d:" + d);
    while (old.length >= LIMITS.socketsPerDevice) { try { old.shift().close(4000, "replaced"); } catch (e) { /* gone */ } }
    this.ctx.acceptWebSocket(server, ["tap", "d:" + d]);
    server.serializeAttachment({ role: "tap", d, ip });
    server.send(JSON.stringify(this.hello(reg.dev)));
    this.castSoon();   // the Lab views see the number of phones change
    return new Response(null, { status: 101, webSocket: client });
  }

  async webSocketMessage(ws, message) {
    if (typeof message !== "string" || message.length > LIMITS.msgBytes) { ws.close(1009, "too large"); return; }
    const now = Date.now();
    const bucket = this.junk.get(ws) || { t: LIMITS.socketBurst, at: now };
    this.junk.set(ws, bucket);
    if (!take(bucket, LIMITS.socketRate, LIMITS.socketBurst, now)) { ws.close(1008, "too fast"); return; }
    let m;
    try { m = JSON.parse(message); } catch (e) { ws.close(1007, "bad message"); return; }
    if (!m || typeof m !== "object") { ws.close(1007, "bad message"); return; }
    const who = ws.deserializeAttachment() || {};

    if (who.role === "tap" && m.t === "tap") {
      let reg = this.register(who.d, who.ip, true);   // known already; after a new session it is made again
      if (!reg.dev) { ws.send(JSON.stringify({ t: "no", why: reg.why })); return; }
      ws.send(JSON.stringify(this.tap(reg.dev, who.ip, m)));
      return;
    }
  }

  async webSocketClose(ws, code, reason) {
    try { ws.close(code === 1005 || code === 1006 ? 1000 : code, reason); } catch (e) { /* already closed */ }
    if (this.ctx.getWebSockets("lab").length) this.castSoon();
  }
  async webSocketError(ws) {
    try { ws.close(1011, "error"); } catch (e) { /* already closed */ }
  }


}
