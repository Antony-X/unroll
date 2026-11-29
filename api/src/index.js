// Unroll hosted API: https://api.unroll-pitch.workers.dev
//
// The same /v1 job API as the local server (unroll/server.py), on Cloudflare: one Worker, one Durable Object (SQLite)
// per job, and one Durable Object per API key that keeps the key's list of jobs. docs/API.md documents every route.
//
//   lab side (API key)      POST /v1/jobs, GET /v1/jobs, GET|DELETE /v1/jobs/{id}, POST /v1/jobs/{id}/pairs,
//                           POST /v1/jobs/{id}/media, GET /v1/jobs/{id}/results, GET /v1/jobs/{id}/votes (long-poll),
//                           GET /v1/jobs/{id}/stream (server-sent events)
//   rater side (public)     GET /v/{id} (the vote page), GET /v1/jobs/{id}/next, POST /v1/jobs/{id}/votes,
//                           GET /v1/jobs/{id}/media/{media id}
//   GET /v1/health
//
// Keys: API_KEYS is a Wrangler secret holding [{"name", "sha256"}]: only SHA-256 hashes of the keys, never the keys.
// A job belongs to the key that made it; another key gets 404 for it. Limits: request rate per network address
// and per key (Workers rate limiting), body and file sizes, pairs per job, live jobs per key, and jobs expire
// (7 days unless set shorter): an alarm deletes everything of the job then.
import { person } from "./access.js";
import { directory, keyPattern, manageKey } from "./registration.js";
export { KeyDirectory } from "./registration.js";
import { DurableObject } from "cloudflare:workers";
import VOTE_PAGE_RAW from "../../unroll/static/vote.html";
import { summarize } from "./stats.js";
import { KIND_OF_MIME, MEDIA_KINDS, compatible, normalizeMime, sniff } from "./media.js";

const VERSION = "0.2.0";               // the same as unroll/_version.py
// The same numbers as LIMITS in unroll/server.py (tests compare them through /v1/health).
const LIMITS = {
  json_body_bytes: 1000000,
  media_bytes: 5000000,
  media_bytes_per_job: 50000000,
  pairs_per_job: 2000,
  pairs_per_request: 500,
  ask_chars: 300,
  text_chars: 5000,
  url_chars: 2048,
  id_chars: 64,
  job_metadata_bytes: 8192,
  pair_metadata_bytes: 2048,
  votes_per_pair_max: 100,
  votes_per_pair_default: 3,
  ttl_hours_max: 168,
  ttl_hours_default: 168,
  votes_per_job: 100000,
  long_poll_seconds: 25,
  list_limit_max: 100,
};
// Hosted only. The two rate limits are the IP_LIMIT and KEY_LIMIT bindings in wrangler.jsonc (counted per
// Cloudflare location, so approximate).
const HOSTED_LIMITS = { jobs_per_key: 20, jobs_created_per_hour_per_key: 60, requests_per_minute_per_ip: 1500,
  requests_per_minute_per_key: 1200 };

const LEASE_MS = 60000;
const ID_RE = /^[A-Za-z0-9][A-Za-z0-9_.:-]{0,63}$/;
const RATER_RE = /^[A-Za-z0-9_.:-]{1,64}$/;
const JOB_ID_RE = /^j_[a-z0-9]{16}$/;
const MEDIA_ID_RE = /^m_[a-z0-9]{16}$/;
const ALPHABET = "abcdefghijkmnpqrstuvwxyz23456789";
const DEFAULT_ASK = "Which is better?";
const METHOD = "Per pair: votes for A and B (skips are not votes); winner by majority; interval_a = Wilson 95% interval " +
  "for the share of raters preferring A; p_a_better = P(share > 1/2) under a uniform Beta(1,1) prior; " +
  "confidence = max(p_a_better, 1 - p_a_better). Assumes independent votes from one rater population.";
const SECURITY = { "X-Content-Type-Options": "nosniff", "X-Robots-Tag": "noindex, nofollow", "Referrer-Policy": "no-referrer" };
const DOCS = "https://github.com/Antony-X/unroll/blob/main/docs/API.md";

// ------------------------------------------------------------------------------------------------ small helpers
class Problem extends Error {
  constructor(status, code, message, details = {}, headers = {}) {
    super(message);
    Object.assign(this, { status, code, details, headers });
  }
  response() {
    return json({ error: { code: this.code, message: this.message, status: this.status, ...this.details } }, this.status, this.headers);
  }
}

function json(data, status = 200, headers = {}) {
  return new Response(JSON.stringify(data), {
    status, headers: { "Content-Type": "application/json; charset=utf-8", "Cache-Control": "no-store", ...headers },
  });
}

const iso = (ms) => new Date(ms).toISOString();
const utf8 = new TextEncoder();
const jsonSize = (v) => utf8.encode(JSON.stringify(v)).length;
const isObject = (v) => v !== null && typeof v === "object" && !Array.isArray(v);
const isInt = (v) => typeof v === "number" && Number.isInteger(v);

function newId(prefix) {
  const bytes = new Uint8Array(16);
  crypto.getRandomValues(bytes);
  let out = prefix;
  for (const b of bytes) out += ALPHABET[b % 32];
  return out;
}

async function sha256(data) {
  return new Uint8Array(await crypto.subtle.digest("SHA-256", typeof data === "string" ? utf8.encode(data) : data));
}
const hex = (bytes) => Array.from(bytes, (b) => b.toString(16).padStart(2, "0")).join("");

/** JSON with object keys sorted, so two bodies that mean the same get the same fingerprint. */
function canonical(v) {
  if (Array.isArray(v)) return "[" + v.map(canonical).join(",") + "]";
  if (isObject(v)) return "{" + Object.keys(v).sort().map((k) => JSON.stringify(k) + ":" + canonical(v[k])).join(",") + "}";
  return JSON.stringify(v);
}

/** The fingerprint an Idempotency-Key is bound to: SHA-256 of the canonical JSON body (of the raw text if not JSON). */
async function fingerprint(text) {
  let basis = text;
  try { basis = canonical(JSON.parse(text)); } catch (e) { /* not JSON: the request fails later; hash the text */ }
  return hex(await sha256(basis));
}
const b64 = (bytes) => btoa(String.fromCharCode(...bytes));

function sameText(a, b) {          // constant time for equal lengths
  if (typeof a !== "string" || typeof b !== "string" || a.length !== b.length) return false;
  let diff = 0;
  for (let i = 0; i < a.length; i++) diff |= a.charCodeAt(i) ^ b.charCodeAt(i);
  return diff === 0;
}

/** Network address for rate limits: IPv4 as is, IPv6 by its /64 (one home or phone owns a whole /64). */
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

/** The body as bytes, refusing more than `max` bytes (checked before and while reading). */
async function readCapped(request, max) {
  const declared = request.headers.get("Content-Length");
  if (declared === null || !/^\d+$/.test(declared)) throw new Problem(411, "length_required", "send a Content-Length header with the body");
  if (Number(declared) > max) throw new Problem(413, "payload_too_large", `the body is ${declared} bytes, the limit here is ${max}`);
  if (!request.body) return new Uint8Array(0);
  const reader = request.body.getReader();
  const chunks = [];
  let size = 0;
  for (;;) {
    const { done, value } = await reader.read();
    if (done) break;
    size += value.byteLength;
    if (size > max) {
      try { await reader.cancel(); } catch (e) { /* closed */ }
      throw new Problem(413, "payload_too_large", `the body is larger than ${max} bytes`);
    }
    chunks.push(value);
  }
  const out = new Uint8Array(size);
  let at = 0;
  for (const c of chunks) { out.set(c, at); at += c.byteLength; }
  return out;
}

async function readJson(request) {
  if (normalizeMime(request.headers.get("Content-Type")) !== "application/json") {
    throw new Problem(415, "unsupported_media_type", "send JSON with Content-Type: application/json");
  }
  const bytes = await readCapped(request, LIMITS.json_body_bytes);
  try {
    const text = new TextDecoder("utf-8", { fatal: true }).decode(bytes);
    return text ? JSON.parse(text) : null;
  } catch (e) {
    throw new Problem(400, "invalid_json", `the body is not valid JSON (${String(e.message || e).slice(0, 120)})`);
  }
}

// ------------------------------------------------------------------------------------------------ validation
function checkItem(value, where, media) {
  if (!isObject(value)) {
    throw new Problem(400, "invalid_request", `${where}: must be an object like {"type": "text", "text": "..."} or {"type": "image", "url": "https://..."}`);
  }
  const kind = value.type;
  const extra = (allowed) => Object.keys(value).filter((k) => !allowed.includes(k)).sort()[0];
  if (kind === "text") {
    const bad = extra(["type", "text"]);
    if (bad !== undefined) throw new Problem(400, "invalid_request", `${where}: unknown field '${bad}' for a text item`);
    const text = value.text;
    if (typeof text !== "string" || !text.trim()) throw new Problem(400, "invalid_request", `${where}.text: must be a non-empty string`);
    if ([...text].length > LIMITS.text_chars) throw new Problem(400, "invalid_request", `${where}.text: ${[...text].length} characters, the limit is ${LIMITS.text_chars}`);
    return { type: "text", text };
  }
  if (MEDIA_KINDS.includes(kind)) {
    const bad = extra(["type", "url", "media_id"]);
    if (bad !== undefined) throw new Problem(400, "invalid_request", `${where}: unknown field '${bad}' for a ${kind} item`);
    const hasUrl = "url" in value, hasMedia = "media_id" in value;
    if (hasUrl === hasMedia) {
      throw new Problem(400, "invalid_request", `${where}: give exactly one of 'url' (an https link) or 'media_id' (from POST /v1/jobs/{id}/media)`);
    }
    if (hasUrl) {
      const url = value.url;
      if (typeof url !== "string" || !url.startsWith("https://") || url.length > LIMITS.url_chars || url.length < 12 || /[\s\x00-\x1f]/.test(url)) {
        throw new Problem(400, "invalid_request", `${where}.url: must be an https:// link of at most ${LIMITS.url_chars} characters, without spaces`);
      }
      return { type: kind, url };
    }
    const mid = value.media_id;
    if (typeof mid !== "string" || !media.has(mid)) throw new Problem(400, "invalid_request", `${where}.media_id: ${JSON.stringify(mid)} is not a file uploaded to this job`);
    if (media.get(mid) !== kind) throw new Problem(400, "invalid_request", `${where}: media ${mid} is a ${media.get(mid)}, not a ${kind}`);
    return { type: kind, media_id: mid };
  }
  throw new Problem(400, "invalid_request", `${where}.type: must be one of text, image, audio, video`);
}

function checkPair(value, where, media) {
  if (!isObject(value)) throw new Problem(400, "invalid_request", `${where}: must be an object with 'a' and 'b'`);
  const bad = Object.keys(value).filter((k) => !["id", "a", "b", "metadata"].includes(k)).sort()[0];
  if (bad !== undefined) throw new Problem(400, "invalid_request", `${where}: unknown field '${bad}' (allowed: id, a, b, metadata)`);
  const id = value.id === undefined || value.id === null ? null : value.id;
  if (id !== null && (typeof id !== "string" || !ID_RE.test(id))) {
    throw new Problem(400, "invalid_request", `${where}.id: 1 to 64 characters from A-Z a-z 0-9 _ . : -, starting with a letter or digit`);
  }
  if (!("a" in value) || !("b" in value)) throw new Problem(400, "invalid_request", `${where}: needs both 'a' and 'b'`);
  const meta = value.metadata === undefined ? {} : value.metadata;
  if (!isObject(meta)) throw new Problem(400, "invalid_request", `${where}.metadata: must be an object`);
  if (jsonSize(meta) > LIMITS.pair_metadata_bytes) throw new Problem(400, "invalid_request", `${where}.metadata: larger than ${LIMITS.pair_metadata_bytes} bytes of JSON`);
  return { id, a: checkItem(value.a, `${where}.a`, media), b: checkItem(value.b, `${where}.b`, media), meta };
}

function intField(body, name, dflt, lo, hi) {
  const v = body[name];
  if (v === undefined || v === null) return dflt;
  if (!isInt(v) || v < lo || v > hi) throw new Problem(400, "invalid_request", `${name}: must be a whole number from ${lo} to ${hi}`);
  return v;
}

function queryInt(url, name, dflt, lo, hi) {
  const v = url.searchParams.get(name);
  if (v === null) return dflt;
  if (!/^\d+$/.test(v) || Number(v) < lo || Number(v) > hi) throw new Problem(400, "invalid_request", `${name}: a whole number from ${lo} to ${hi}`);
  return Number(v);
}

function checkIdem(idem) {
  if (idem !== null && (idem.length > 128 || !idem.trim())) throw new Problem(400, "invalid_request", "Idempotency-Key: 1 to 128 characters");
  return idem;
}

// ------------------------------------------------------------------------------------------------ pages
// A Windows checkout can give the file CRLF line ends. Browsers turn CRLF into LF before they hash an inline
// script or style for the Content-Security-Policy, so the page is served, and hashed, with LF only.
const VOTE_PAGE = VOTE_PAGE_RAW.replace(/\r\n?/g, "\n");
let pageCache = null;
async function votePage() {
  if (!pageCache) {
    const hashes = async (tag) => {
      const blocks = [...VOTE_PAGE.matchAll(new RegExp(`<${tag}>([\\s\\S]*?)</${tag}>`, "g"))].map((m) => m[1]);
      return (await Promise.all(blocks.map(async (b) => `'sha256-${b64(await sha256(b))}'`))).join(" ") || "'none'";
    };
    const csp = `default-src 'none'; script-src ${await hashes("script")}; style-src ${await hashes("style")}; ` +
      "img-src 'self' https: data:; media-src 'self' https:; connect-src 'self'; base-uri 'none'; form-action 'none'; frame-ancestors 'none'";
    pageCache = { csp };
  }
  return new Response(VOTE_PAGE, { headers: { "Content-Type": "text/html; charset=utf-8", "Content-Security-Policy": pageCache.csp, "Cache-Control": "no-store" } });
}

const INFO_PAGE = `<!doctype html><html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<meta name="robots" content="noindex, nofollow"><title>Unroll API</title></head>
<body style="margin:0;background:#0B0B0E;color:#F2F2EE;font:16px/1.5 ui-sans-serif,system-ui,-apple-system,'Segoe UI',Roboto,sans-serif">
<main style="max-width:640px;margin:0 auto;padding:48px 20px">
<p style="color:#7C8BFF;font:600 12px/1 ui-sans-serif,system-ui,sans-serif;letter-spacing:.1em;text-transform:uppercase">Unroll API v1</p>
<h1 style="font-size:30px;letter-spacing:-0.03em;margin:8px 0 16px">Pairs in, people's votes out.</h1>
<p>This address serves the Unroll job API and its vote pages. A lab sends pairs of its model's tries and a question;
people who open the job's vote link pick the better one; the votes stream back. Creating and reading jobs needs an
API key. Vote pages are public.</p>
<p style="color:#9A9A94">Votes come from whoever opens a vote link. The mobile-game ad-slot network Unroll plans to
recruit raters through is not live.</p>
<p><a style="color:#F2F2EE" href="${DOCS}">API documentation</a> &middot; <a style="color:#F2F2EE" href="/v1/health">health</a></p>
</main></body></html>`;

// ------------------------------------------------------------------------------------------------ the Worker
function finish(res) {
  const out = new Response(res.body, res);
  for (const [k, v] of Object.entries(SECURITY)) out.headers.set(k, v);
  return out;
}

let keyCache = { raw: null, keys: [] };
function apiKeys(env) {
  const raw = env.API_KEYS || "";
  if (raw !== keyCache.raw) {
    let keys = [];
    try {
      keys = JSON.parse(raw || "[]").filter((k) => k && typeof k.sha256 === "string" && /^[0-9a-f]{64}$/.test(k.sha256));
    } catch (e) {
      console.error("API_KEYS is not valid JSON");      // never log the value
    }
    keyCache = { raw, keys };
  }
  return keyCache.keys;
}

/** {owner: sha256 of the key, name} for a known key, null without one; a wrong key is a 401. */
async function authenticate(request, env) {
  const header = request.headers.get("Authorization");
  if (!header) return null;
  const m = /^Bearer\s+(\S{1,200})$/i.exec(header.trim());
  if (!m) throw new Problem(401, "unauthorized", "send the key as: Authorization: Bearer <key>");
  const digest = hex(await sha256(m[1]));
  const hit = apiKeys(env).find((k) => sameText(k.sha256, digest));
  if (hit) return { owner: digest, name: String(hit.name || "") };
  const registered = keyPattern.exec(m[1]);
  if (registered) {
    const owner = await directory(env, registered[1]).lookup(digest);
    if (owner) return { owner, name: "" };
  }
  throw new Problem(401, "unauthorized", "unknown API key");
}

const digestOf = async (value) => hex(await sha256(value));

async function requirePerson(request, env, audience) {
  const sub = await person(request, env.ACCESS_ISSUER, audience);
  if (!sub) throw new Problem(403, "access_required", "sign in through the configured Cloudflare Access application");
  return sub;
}

const jobStub = (env, id) => env.JOBS.get(env.JOBS.idFromName(id));
const accountStub = (env, owner) => env.ACCOUNTS.get(env.ACCOUNTS.idFromName("acct:" + owner));

/** Forward a request to the job's Durable Object, with the caller's identity in headers only the Worker sets. */
function toJob(env, id, op, request, url, auth, extra = {}) {
  const headers = new Headers({ "X-Unroll-Op": op, "X-Unroll-Job": id, "X-Unroll-Owner": auth ? auth.owner : "", "X-Unroll-Origin": url.origin, ...extra });
  for (const h of ["Content-Type", "Content-Length", "Idempotency-Key", "Last-Event-ID"]) {
    const v = request.headers.get(h);
    if (v !== null) headers.set(h, v);
  }
  const hasBody = request.method === "POST";
  return jobStub(env, id).fetch(new Request("https://job.internal/" + op + url.search, { method: request.method, headers, body: hasBody ? request.body : null }));
}

const OWNER_ROUTES = { "GET ": "get", "DELETE ": "delete", "POST pairs": "pairs", "POST media": "upload", "GET results": "results", "GET votes": "votes", "GET stream": "stream" };
const PUBLIC_ROUTES = { "GET next": "next", "POST votes": "vote" };
const ALLOWED = { "": "GET, DELETE", pairs: "POST", media: "POST", results: "GET", votes: "GET, POST", stream: "GET", next: "GET" };

async function route(request, env) {
  const url = new URL(request.url);
  const path = url.pathname.replace(/\/+$/, "") || "/";
  const method = request.method === "HEAD" ? "GET" : request.method;

  if (method === "GET" && path === "/") return new Response(env.REGISTRATION_AUD ? INFO_PAGE.replace("</main>", '<p><a href="/account">Manage your API key</a></p></main>') : INFO_PAGE, { headers: { "Content-Type": "text/html; charset=utf-8", "Content-Security-Policy": "default-src 'none'; style-src 'unsafe-inline'; frame-ancestors 'none'" } });
  if (method === "GET" && path === "/robots.txt") return new Response("User-agent: *\nDisallow: /\n", { headers: { "Content-Type": "text/plain; charset=utf-8" } });
  if (method === "GET" && path === "/favicon.ico") return new Response(null, { status: 204 });
  const voterPage = method === "GET" && /^\/v\/[^/]+$/.test(path);
  if (!path.startsWith("/v1/") && !voterPage && path !== "/account") throw new Problem(404, "not_found", `no route ${method} ${path}. The API lives under /v1 (${DOCS}); vote pages are at /v/<job id>`);

  const ip = ipKey(request.headers.get("CF-Connecting-IP") || "");
  if (env.IP_LIMIT && !(await env.IP_LIMIT.limit({ key: ip })).success) {
    throw new Problem(429, "rate_limited", "too many requests from this network address; wait a minute", {}, { "Retry-After": "60" });
  }
  if (path === "/account") {
    if (!env.REGISTRATION_AUD) throw new Problem(404, "not_found", "self-service registration is disabled");
    const sub = await requirePerson(request, env, env.REGISTRATION_AUD);
    const owner = "user:" + await digestOf(JSON.stringify([env.ACCESS_ISSUER, sub]));
    return manageKey(request, env, owner, digestOf);
  }
  const privatePanel = env.VOTER_MODE && env.VOTER_MODE !== "public";
  const panelPerson = async () => {
    if (env.VOTER_MODE !== "private") throw new Problem(503, "configuration_error", "unknown voter mode");
    return requirePerson(request, env, env.VOTER_AUD);
  };
  if (voterPage) {
    if (privatePanel) await panelPerson();
    return votePage();
  }
  const auth = await authenticate(request, env);
  if (auth && env.KEY_LIMIT && !(await env.KEY_LIMIT.limit({ key: auth.owner })).success) {
    throw new Problem(429, "rate_limited", "too many requests with this API key; wait a minute", {}, { "Retry-After": "60" });
  }
  const parts = path.split("/").slice(2);
  const needKey = (what) => {
    if (!auth) throw new Problem(401, "unauthorized", `${what} needs an API key: send Authorization: Bearer <key>`);
  };

  if (parts.length === 1 && parts[0] === "health") {
    if (method !== "GET") throw new Problem(405, "method_not_allowed", "use GET");
    return json({ ok: true, service: "unroll", backend: "hosted", api_version: "v1", version: VERSION, auth: "api_key",
      limits: LIMITS, hosted_limits: HOSTED_LIMITS, time: iso(Date.now()) });
  }
  if (parts[0] !== "jobs") throw new Problem(404, "not_found", `no route ${method} ${path} (see ${DOCS})`);

  if (parts.length === 1) {
    if (method === "POST") {
      needKey("creating a job");
      return createJob(request, env, url, auth);
    }
    if (method === "GET") {
      needKey("listing jobs");
      return listJobs(env, url, auth);
    }
    throw new Problem(405, "method_not_allowed", "use GET or POST on /v1/jobs");
  }

  const id = parts[1];
  if (!JOB_ID_RE.test(id)) throw new Problem(404, "not_found", `No job '${id}': it never existed, expired, or was deleted.`);
  const tail = parts.slice(2);
  if (tail.length === 2 && tail[0] === "media") {
    if (method !== "GET") throw new Problem(405, "method_not_allowed", `${method} is not allowed here; use GET`);
    if (!MEDIA_ID_RE.test(tail[1])) throw new Problem(404, "not_found", `No file '${tail[1]}' in job ${id}.`);
    if (privatePanel) await panelPerson();
    return toJob(env, id, "media", request, url, auth, { "X-Unroll-Media": tail[1] });
  }
  const key = `${method} ${tail.join("/")}`;
  const op = OWNER_ROUTES[key] || PUBLIC_ROUTES[key];
  if (!op) {
    const allowed = tail.length <= 1 ? ALLOWED[tail.join("/")] : undefined;
    if (allowed) throw new Problem(405, "method_not_allowed", `${method} is not allowed here; use ${allowed}`);
    throw new Problem(404, "not_found", `no route ${method} ${path} (see ${DOCS})`);
  }
  if (OWNER_ROUTES[key]) needKey(`${method} /v1/jobs/{id}${tail.length ? "/" + tail.join("/") : ""}`);
  if (method === "POST") {
    const declared = request.headers.get("Content-Length");
    if (declared === null) throw new Problem(411, "length_required", "send a Content-Length header with the body");
  }
  if (op === "stream" && request.method === "HEAD") {
    // the headers a GET would get, without opening a stream in the job (it would never end)
    const probe = await toJob(env, id, "summary", new Request(url.toString(), { method: "GET" }), url, auth);
    if (!probe.ok) return probe;
    return new Response(null, { headers: { "Content-Type": "text/event-stream; charset=utf-8", "Cache-Control": "no-store" } });
  }
  const extra = {};
  if (privatePanel && (op === "next" || op === "vote")) {
    const sub = await panelPerson();
    extra["X-Unroll-Rater"] = await digestOf(JSON.stringify([env.ACCESS_ISSUER, id, sub]));
  }
  const res = await toJob(env, id, op, request, url, auth, extra);
  if (op === "delete" && res.ok) await accountStub(env, auth.owner).forget(id);
  return res;
}

async function createJob(request, env, url, auth) {
  const idem = checkIdem(request.headers.get("Idempotency-Key"));
  if (request.headers.get("Content-Length") === null) throw new Problem(411, "length_required", "send a Content-Length header with the body");
  // read the body here (the same cap as the job applies) so the key can be bound to it, then pass it on unchanged
  const bytes = await readCapped(request, LIMITS.json_body_bytes);
  const fp = idem ? await fingerprint(new TextDecoder().decode(bytes)) : null;
  const forward = new Request(request.url, { method: "POST", headers: request.headers, body: bytes });
  const account = accountStub(env, auth.owner);
  const id = newId("j_");
  let r = await account.reserve(id, idem, fp, Date.now());
  if (r.existing) {
    const res = await toJob(env, r.existing, "get", new Request(request.url, { method: "GET" }), url, auth);
    if (res.ok) return new Response(res.body, { status: 200, headers: res.headers });
    if (res.status !== 404) return res;
    await account.forget(r.existing);          // that job is gone (expired or deleted): the key is free again
    r = await account.reserve(id, idem, fp, Date.now());
  }
  if (r.reused) {
    throw new Problem(422, "idempotency_key_reused", "this Idempotency-Key was already used to create a job from a different request body; send a new key for a new job");
  }
  if (r.busy) throw new Problem(503, "busy", "a request with this Idempotency-Key is still being handled; try again in a second", {}, { "Retry-After": "1" });
  if (r.error === "too_many_jobs") {
    throw new Problem(403, "job_limit_reached", `this key has ${HOSTED_LIMITS.jobs_per_key} live jobs, the most allowed; delete one (DELETE /v1/jobs/{id}) or wait for one to expire`);
  }
  if (r.error === "rate") {
    throw new Problem(429, "rate_limited", `at most ${HOSTED_LIMITS.jobs_created_per_hour_per_key} jobs an hour per key`, {}, { "Retry-After": "300" });
  }
  let res;
  try {
    res = await toJob(env, id, "create", forward, url, auth);
  } catch (e) {
    await account.release(id);
    throw e;
  }
  if (!res.ok) {
    await account.release(id);
    return res;
  }
  const body = await res.text();
  await account.confirm(id, Date.parse(JSON.parse(body).expires_at));
  return new Response(body, { status: res.status, headers: res.headers });
}

async function listJobs(env, url, auth) {
  const limit = queryInt(url, "limit", 20, 1, LIMITS.list_limit_max);
  const cursor = url.searchParams.get("cursor");
  if (cursor !== null && !/^\d+$/.test(cursor)) throw new Problem(400, "invalid_request", "cursor: use the next_cursor value of the previous page");
  const offset = cursor === null ? 0 : Number(cursor);
  const account = accountStub(env, auth.owner);
  const page = await account.list(limit, offset, Date.now());
  const jobs = [];
  await Promise.all(page.ids.map(async (id, i) => {
    const res = await toJob(env, id, "summary", new Request(url.toString(), { method: "GET" }), url, auth);
    if (res.ok) jobs[i] = await res.json();
    else if (res.status === 404) await account.forget(id);
  }));
  return json({ jobs: jobs.filter(Boolean), next_cursor: page.more ? String(offset + limit) : null });
}

export default {
  async fetch(request, env) {
    let res;
    try {
      res = await route(request, env);
    } catch (e) {
      if (e instanceof Problem) res = e.response();
      else {
        console.error("unroll api: internal error", e && e.stack ? e.stack : String(e));
        res = new Problem(500, "internal", "the server failed on this request").response();
      }
    }
    if (request.method === "HEAD" && res.body) {
      res.body.cancel().catch(() => {});        // e.g. the vote stream: stop it, send its headers only
      res = new Response(null, res);
    }
    return finish(res);
  },
};

// ------------------------------------------------------------------------------------------------ one job
export class Job extends DurableObject {
  constructor(ctx, env) {
    super(ctx, env);
    this.sql = ctx.storage.sql;
    this.mem = null;
    this.waiters = [];             // long-polls waiting for the next vote
    this.streams = new Set();      // open server-sent-event streams
    this.leases = new Map();       // pair id -> Map(rater -> until): pairs handed out and not yet voted on
    this.beat = null;
  }

  load() {
    if (this.mem) return this.mem;
    this.sql.exec("CREATE TABLE IF NOT EXISTS meta (k TEXT PRIMARY KEY, v TEXT NOT NULL)");
    this.sql.exec("CREATE TABLE IF NOT EXISTS pairs (id TEXT PRIMARY KEY, n INTEGER NOT NULL, a TEXT NOT NULL, b TEXT NOT NULL, metadata TEXT NOT NULL)");
    this.sql.exec("CREATE TABLE IF NOT EXISTS media (id TEXT PRIMARY KEY, sha256 TEXT NOT NULL UNIQUE, kind TEXT NOT NULL, mime TEXT NOT NULL, bytes INTEGER NOT NULL, data BLOB NOT NULL)");
    this.sql.exec("CREATE TABLE IF NOT EXISTS votes (seq INTEGER PRIMARY KEY, pair TEXT NOT NULL, choice TEXT NOT NULL, rater TEXT NOT NULL, ms INTEGER, first TEXT, at REAL NOT NULL, idem TEXT, UNIQUE (pair, rater))");
    this.sql.exec("CREATE INDEX IF NOT EXISTS votes_rater ON votes (rater)");
    this.sql.exec("CREATE INDEX IF NOT EXISTS votes_idem ON votes (idem)");
    const row = this.sql.exec("SELECT v FROM meta WHERE k = 'job'").toArray()[0];
    const counts = new Map();
    for (const r of this.sql.exec("SELECT pair, choice, COUNT(*) AS c FROM votes GROUP BY pair, choice")) {
      if (!counts.has(r.pair)) counts.set(r.pair, [0, 0, 0]);
      counts.get(r.pair)[{ a: 0, b: 1, skip: 2 }[r.choice]] = r.c;
    }
    this.mem = {
      job: row ? JSON.parse(row.v) : null,
      pairs: this.sql.exec("SELECT id FROM pairs ORDER BY n").toArray().map((r) => r.id),
      counts,
      lastSeq: this.sql.exec("SELECT COALESCE(MAX(seq), 0) AS s FROM votes").one().s,
    };
    return this.mem;
  }

  live(id) {
    const m = this.load();
    if (!m.job || Date.now() >= m.job.expires) throw new Problem(404, "not_found", `No job '${id}': it never existed, expired, or was deleted.`);
    return m;
  }

  own(m, owner) {
    if (!owner || !sameText(owner, m.job.owner)) throw new Problem(404, "not_found", `No job '${m.job.id}': it never existed, expired, or was deleted.`);
  }

  saveJob(m) {
    this.sql.exec("INSERT INTO meta (k, v) VALUES ('job', ?) ON CONFLICT (k) DO UPDATE SET v = excluded.v", JSON.stringify(m.job));
  }

  count(m, pid) {
    return m.counts.get(pid) || [0, 0, 0];
  }

  summary(m, origin) {
    const j = m.job;
    let done = 0, votes = 0, skips = 0;
    for (const pid of m.pairs) {
      const c = this.count(m, pid);
      if (c[0] + c[1] >= j.votes_per_pair) done++;
    }
    for (const c of m.counts.values()) { votes += c[0] + c[1]; skips += c[2]; }
    return {
      id: j.id, ask: j.ask, status: m.pairs.length && done === m.pairs.length ? "complete" : "open",
      votes_per_pair: j.votes_per_pair, pairs_total: m.pairs.length, pairs_complete: done, votes, skips,
      created_at: iso(j.created), expires_at: iso(j.expires), vote_url: `${this.env.VOTER_MODE === "private" && this.env.VOTER_ORIGIN || origin}/v/${j.id}`, metadata: j.metadata,
    };
  }

  display(item, origin) {
    return item.media_id ? { ...item, url: `${origin}/v1/jobs/${this.mem.job.id}/media/${item.media_id}` } : { ...item };
  }

  mediaKinds() {
    return new Map(this.sql.exec("SELECT id, kind FROM media").toArray().map((r) => [r.id, r.kind]));
  }

  /** Check and store pairs (inside a transaction). An existing id with identical content is skipped. */
  insertPairs(m, pairs, where = "pairs") {
    if (!Array.isArray(pairs)) throw new Problem(400, "invalid_request", `${where}: must be a list`);
    if (pairs.length > LIMITS.pairs_per_request) {
      throw new Problem(413, "too_many_pairs", `${where}: ${pairs.length} pairs in one request, the limit is ${LIMITS.pairs_per_request} (send the rest with POST /v1/jobs/{id}/pairs)`);
    }
    const media = this.mediaKinds();
    const checked = pairs.map((p, i) => checkPair(p, `${where}[${i}]`, media));
    if (this.env.VOTER_MODE === "private" && checked.some(p => p.a.url || p.b.url)) {
      throw new Problem(400, "invalid_request", "private panels require text or media uploaded to this job");
    }
    const existing = new Map(this.sql.exec("SELECT id, a, b, metadata FROM pairs").toArray().map((r) => [r.id, r]));
    const seen = new Set();
    const fresh = [];
    let same = 0;
    checked.forEach((p, i) => {
      if (p.id !== null) {
        if (seen.has(p.id)) throw new Problem(409, "duplicate_pair_id", `${where}[${i}].id: '${p.id}' appears twice in this request`);
        seen.add(p.id);
        const old = existing.get(p.id);
        if (old) {
          if (old.a === JSON.stringify(p.a) && old.b === JSON.stringify(p.b) && old.metadata === JSON.stringify(p.meta)) { same++; return; }
          throw new Problem(409, "duplicate_pair_id", `${where}[${i}].id: this job already has a different pair '${p.id}'`);
        }
      }
      fresh.push(p);
    });
    if (existing.size + fresh.length > LIMITS.pairs_per_job) {
      throw new Problem(413, "too_many_pairs", `a job holds at most ${LIMITS.pairs_per_job} pairs (it has ${existing.size}, this request adds ${fresh.length})`);
    }
    const taken = new Set([...existing.keys(), ...seen]);
    let n = m.job.pair_n;
    for (const p of fresh) {
      n++;
      let id = p.id;
      if (id === null) {
        id = `p${n}`;
        while (taken.has(id)) { n++; id = `p${n}`; }
        taken.add(id);
      }
      this.sql.exec("INSERT INTO pairs (id, n, a, b, metadata) VALUES (?, ?, ?, ?, ?)", id, n, JSON.stringify(p.a), JSON.stringify(p.b), JSON.stringify(p.meta));
      m.pairs.push(id);
    }
    m.job.pair_n = n;
    this.saveJob(m);
    return { added: fresh.length, same };
  }

  async fetch(request) {
    const op = request.headers.get("X-Unroll-Op");
    const id = request.headers.get("X-Unroll-Job");
    const owner = request.headers.get("X-Unroll-Owner") || "";
    const origin = request.headers.get("X-Unroll-Origin") || "";
    const url = new URL(request.url);
    try {
      if (op === "create") return await this.create(request, id, owner, origin);
      const m = this.live(id);
      switch (op) {
        case "next": return this.next(m, url, origin, request.headers.get("X-Unroll-Rater"));
        case "vote": return await this.vote(m, request);
        case "media": return this.media(m, request.headers.get("X-Unroll-Media"));
      }
      this.own(m, owner);
      switch (op) {
        case "get": case "summary": {
          const out = this.summary(m, origin);
          if (op === "get" && url.searchParams.get("include") === "pairs") {
            out.pairs = this.sql.exec("SELECT * FROM pairs ORDER BY n").toArray().map((r) => ({
              id: r.id, a: this.display(JSON.parse(r.a), origin), b: this.display(JSON.parse(r.b), origin), metadata: JSON.parse(r.metadata),
            }));
          }
          return json(out);
        }
        case "pairs": return await this.addPairs(m, request);
        case "upload": return await this.upload(m, request);
        case "results": return json(this.results(m));
        case "votes": return await this.votes(m, url);
        case "stream": return this.stream(m, url, request.headers.get("Last-Event-ID"));
        case "delete": await this.wipe(); return json({ deleted: true, id });
      }
      throw new Problem(404, "not_found", "no such operation");
    } catch (e) {
      if (e instanceof Problem) return e.response();
      throw e;
    }
  }

  async create(request, id, owner, origin) {
    const body = await readJson(request);
    const m = this.load();
    if (m.job) throw new Problem(409, "conflict", "this job id is taken; try again");
    if (!isObject(body)) throw new Problem(400, "invalid_request", "the body must be a JSON object");
    const bad = Object.keys(body).filter((k) => !["ask", "votes_per_pair", "metadata", "pairs", "ttl_hours"].includes(k)).sort()[0];
    if (bad !== undefined) throw new Problem(400, "invalid_request", `unknown field '${bad}' (allowed: ask, votes_per_pair, metadata, pairs, ttl_hours)`);
    const ask = body.ask === undefined ? DEFAULT_ASK : body.ask;
    if (typeof ask !== "string" || !ask.trim() || [...ask].length > LIMITS.ask_chars) throw new Problem(400, "invalid_request", `ask: a question of 1 to ${LIMITS.ask_chars} characters`);
    const target = intField(body, "votes_per_pair", LIMITS.votes_per_pair_default, 1, LIMITS.votes_per_pair_max);
    const ttl = intField(body, "ttl_hours", LIMITS.ttl_hours_default, 1, LIMITS.ttl_hours_max);
    const meta = body.metadata === undefined || body.metadata === null ? {} : body.metadata;
    if (!isObject(meta) || jsonSize(meta) > LIMITS.job_metadata_bytes) throw new Problem(400, "invalid_request", `metadata: an object of at most ${LIMITS.job_metadata_bytes} bytes of JSON`);
    const now = Date.now();
    const job = { id, owner, ask: ask.trim(), votes_per_pair: target, metadata: meta, created: now, expires: now + ttl * 3600000, pair_n: 0, media_bytes: 0 };
    try {
      this.ctx.storage.transactionSync(() => {
        m.job = job;
        this.insertPairs(m, body.pairs === undefined ? [] : body.pairs);
      });
    } catch (e) {
      this.mem = null;             // the transaction rolled back: read the (empty) storage again
      throw e;
    }
    await this.ctx.storage.setAlarm(job.expires);
    return json(this.summary(m, origin), 201, { Location: `/v1/jobs/${id}` });
  }

  async addPairs(m, request) {
    const body = await readJson(request);
    if (!isObject(body) || Object.keys(body).length !== 1 || !("pairs" in body)) throw new Problem(400, "invalid_request", 'the body must be {"pairs": [...]}');
    let r;
    const before = m.pairs.length, n = m.job.pair_n;
    try {
      r = this.ctx.storage.transactionSync(() => this.insertPairs(m, body.pairs));
    } catch (e) {
      m.pairs.length = before;     // roll the memory back with the storage
      m.job.pair_n = n;
      throw e;
    }
    return json({ added: r.added, unchanged: r.same, pairs_total: m.pairs.length }, 201);
  }

  async upload(m, request) {
    const mime = normalizeMime(request.headers.get("Content-Type"));
    if (!(mime in KIND_OF_MIME)) {
      throw new Problem(415, "unsupported_media_type", `Content-Type '${mime || "(none)"}' is not accepted. Accepted: ${Object.keys(KIND_OF_MIME).join(", ")}`);
    }
    const data = await readCapped(request, LIMITS.media_bytes);
    const found = sniff(data);
    if (!compatible(mime, found)) {
      throw new Problem(415, "unsupported_media_type", `the file does not look like ${mime} (its first bytes look like ${found || "no supported type"})`);
    }
    const digest = hex(await sha256(data));
    const old = this.sql.exec("SELECT id, kind, mime, bytes FROM media WHERE sha256 = ?", digest).toArray()[0];
    if (old) return json({ media_id: old.id, type: old.kind, mime: old.mime, bytes: old.bytes, sha256: digest });
    if (m.job.media_bytes + data.byteLength > LIMITS.media_bytes_per_job) {
      throw new Problem(413, "job_media_full", `a job holds at most ${LIMITS.media_bytes_per_job} bytes of files`);
    }
    const mid = newId("m_");
    const kind = KIND_OF_MIME[mime];
    this.ctx.storage.transactionSync(() => {
      this.sql.exec("INSERT INTO media (id, sha256, kind, mime, bytes, data) VALUES (?, ?, ?, ?, ?, ?)", mid, digest, kind, mime, data.byteLength, data.buffer);
      m.job.media_bytes += data.byteLength;
      this.saveJob(m);
    });
    return json({ media_id: mid, type: kind, mime, bytes: data.byteLength, sha256: digest }, 201);
  }

  media(m, mid) {
    const row = this.sql.exec("SELECT mime, data FROM media WHERE id = ?", mid || "").toArray()[0];
    if (!row) throw new Problem(404, "not_found", `No file '${mid}' in job ${m.job.id}.`);
    return new Response(row.data, { headers: { "Content-Type": row.mime, "Cache-Control": this.env.VOTER_MODE === "private" ? "private, no-store" : "private, max-age=3600", "Content-Security-Policy": "default-src 'none'; sandbox" } });
  }

  results(m) {
    const j = m.job;
    const s = this.summary(m, "");
    const pairs = this.sql.exec("SELECT id, metadata FROM pairs ORDER BY n").toArray().map((r) => {
      const [a, b, skips] = this.count(m, r.id);
      return { id: r.id, ...summarize(a, b), skips, complete: a + b >= j.votes_per_pair, metadata: JSON.parse(r.metadata) };
    });
    return { job_id: j.id, ask: j.ask, status: s.status, votes_per_pair: j.votes_per_pair, votes: s.votes, skips: s.skips, last_seq: m.lastSeq, method: METHOD, pairs };
  }

  voteJson(r) {
    return { seq: r.seq, pair_id: r.pair, choice: r.choice, rater: r.rater, ms: r.ms, first: r.first, at: iso(r.at) };
  }

  page(after, limit) {
    const rows = this.sql.exec("SELECT * FROM votes WHERE seq > ? ORDER BY seq LIMIT ?", after, limit + 1).toArray();
    return { votes: rows.slice(0, limit).map((r) => this.voteJson(r)), more: rows.length > limit };
  }

  async votes(m, url) {
    const after = queryInt(url, "after", 0, 0, 1e9);
    const wait = queryInt(url, "wait", 0, 0, LIMITS.long_poll_seconds);
    const limit = queryInt(url, "limit", 500, 1, 1000);
    if (m.lastSeq <= after && wait > 0 && this.summary(m, "").status !== "complete") {
      await new Promise((resolve) => {
        const timer = setTimeout(resolve, wait * 1000);
        this.waiters.push(() => { clearTimeout(timer); resolve(); });
      });
    }
    const mem = this.mem;            // null if the job was deleted while we waited
    if (!mem || !mem.job) throw new Problem(404, "not_found", "the job was deleted or expired");
    const p = this.page(after, limit);
    const s = this.summary(mem, "");
    return json({ votes: p.votes, next_after: p.votes.length ? p.votes[p.votes.length - 1].seq : after, has_more: p.more, status: s.status, votes_total: s.votes });
  }

  stream(m, url, lastEventId) {
    const fromHeader = lastEventId && /^\d+$/.test(lastEventId) ? Number(lastEventId) : 0;
    let after = queryInt(url, "after", fromHeader, 0, 1e9);
    const { readable, writable } = new TransformStream();
    const client = { writer: writable.getWriter(), after: 0 };
    const send = (text) => client.writer.write(utf8.encode(text)).catch(() => this.drop(client));
    send("retry: 3000\n\n");
    for (;;) {
      const p = this.page(after, 1000);
      for (const v of p.votes) send(`id: ${v.seq}\nevent: vote\ndata: ${JSON.stringify(v)}\n\n`);
      if (p.votes.length) after = p.votes[p.votes.length - 1].seq;
      if (!p.more) break;
    }
    client.after = after;
    client.send = send;
    const s = this.summary(m, "");
    if (s.status === "complete") {
      send(`event: complete\ndata: ${JSON.stringify({ votes_total: s.votes })}\n\n`);
      client.writer.close().catch(() => {});
    } else {
      this.streams.add(client);
      if (!this.beat) this.beat = setInterval(() => { for (const c of this.streams) c.send(": ping\n\n"); }, 15000);
    }
    return new Response(readable, { headers: { "Content-Type": "text/event-stream; charset=utf-8", "Cache-Control": "no-store" } });
  }

  drop(client) {
    this.streams.delete(client);
    try { client.writer.close().catch(() => {}); } catch (e) { /* closed */ }
    if (!this.streams.size && this.beat) { clearInterval(this.beat); this.beat = null; }
  }

  wake() {
    const waiters = this.waiters;
    this.waiters = [];
    for (const w of waiters) w();
  }

  next(m, url, origin, verifiedRater) {
    const rater = verifiedRater || url.searchParams.get("rater") || "";
    if (!RATER_RE.test(rater)) throw new Problem(400, "invalid_request", "rater: 1 to 64 characters from A-Z a-z 0-9 _ . : -");
    const j = m.job, target = j.votes_per_pair;
    const mine = new Set(this.sql.exec("SELECT pair FROM votes WHERE rater = ?", rater).toArray().map((r) => r.pair));
    const out = { job: { id: j.id, ask: j.ask, votes_per_pair: target, pairs_total: m.pairs.length }, pair: null, reason: null, rater_votes: mine.size };
    if (!m.pairs.length) { out.reason = "no_pairs"; return json(out); }
    const votesOf = (pid) => { const c = this.count(m, pid); return c[0] + c[1]; };
    if (m.pairs.every((pid) => votesOf(pid) >= target)) { out.reason = "job_complete"; return json(out); }
    const open = m.pairs.filter((pid) => !mine.has(pid) && votesOf(pid) < target);
    if (!open.length) { out.reason = "rater_done"; return json(out); }
    const now = Date.now();
    let best = null, bestLoad = Infinity, bestTie = 0;
    for (const pid of open) {
      let held = 0;
      const lease = this.leases.get(pid);
      if (lease) for (const [who, until] of lease) if (until > now && who !== rater) held++;
      const load = votesOf(pid) + held, tie = Math.random();
      if (load < bestLoad || (load === bestLoad && tie < bestTie)) { best = pid; bestLoad = load; bestTie = tie; }
    }
    if (!this.leases.has(best)) this.leases.set(best, new Map());
    this.leases.get(best).set(rater, now + LEASE_MS);
    const row = this.sql.exec("SELECT a, b FROM pairs WHERE id = ?", best).one();
    out.pair = { id: best, a: this.display(JSON.parse(row.a), origin), b: this.display(JSON.parse(row.b), origin), order: Math.random() < 0.5 ? ["a", "b"] : ["b", "a"] };
    return json(out);
  }

  async vote(m, request) {
    const idem = checkIdem(request.headers.get("Idempotency-Key"));
    const body = await readJson(request);
    if (!isObject(body)) throw new Problem(400, "invalid_request", "the body must be a JSON object");
    const bad = Object.keys(body).filter((k) => !["pair_id", "choice", "rater", "ms", "first"].includes(k)).sort()[0];
    if (bad !== undefined) throw new Problem(400, "invalid_request", `unknown field '${bad}' (allowed: pair_id, choice, rater, ms, first)`);
    const { pair_id: pid, choice } = body;
    const rater = request.headers.get("X-Unroll-Rater") || body.rater;
    if (!["a", "b", "skip"].includes(choice)) throw new Problem(400, "invalid_request", 'choice: "a", "b" or "skip"');
    if (typeof rater !== "string" || !RATER_RE.test(rater)) throw new Problem(400, "invalid_request", "rater: 1 to 64 characters from A-Z a-z 0-9 _ . : -");
    const ms = body.ms === undefined || body.ms === null ? null : body.ms;
    if (ms !== null && (!isInt(ms) || ms < 0 || ms > 3600000)) throw new Problem(400, "invalid_request", "ms: whole milliseconds from 0 to 3600000, or leave it out");
    const first = body.first === undefined || body.first === null ? null : body.first;
    if (first !== null && first !== "a" && first !== "b") throw new Problem(400, "invalid_request", 'first: "a" or "b" (the item shown first), or leave it out');
    if (typeof pid !== "string" || !m.pairs.includes(pid)) throw new Problem(404, "pair_not_found", `pair_id: job ${m.job.id} has no pair ${JSON.stringify(pid)}`);
    if (idem) {
      const same = this.sql.exec("SELECT * FROM votes WHERE idem = ?", idem).toArray()[0];
      if (same) {
        if (same.pair === pid && same.choice === choice && same.rater === rater && same.ms === ms && same.first === first) {
          return json({ vote: this.voteJson(same) });
        }
        throw new Problem(422, "idempotency_key_reused", "this Idempotency-Key was already used for a different vote; send a new key for a new vote");
      }
    }
    const old = this.sql.exec("SELECT * FROM votes WHERE pair = ? AND rater = ?", pid, rater).toArray()[0];
    if (old) throw new Problem(409, "already_voted", `rater '${rater}' already voted on pair '${pid}'`);
    if (m.lastSeq >= LIMITS.votes_per_job) throw new Problem(409, "vote_limit_reached", `a job takes at most ${LIMITS.votes_per_job} votes`);
    const seq = m.lastSeq + 1;
    const at = Date.now();
    this.sql.exec("INSERT INTO votes (seq, pair, choice, rater, ms, first, at, idem) VALUES (?, ?, ?, ?, ?, ?, ?, ?)", seq, pid, choice, rater, ms, first, at, idem);
    m.lastSeq = seq;
    if (!m.counts.has(pid)) m.counts.set(pid, [0, 0, 0]);
    m.counts.get(pid)[{ a: 0, b: 1, skip: 2 }[choice]]++;
    const lease = this.leases.get(pid);
    if (lease) lease.delete(rater);
    const vote = { seq, pair_id: pid, choice, rater, ms, first, at: iso(at) };
    this.wake();
    if (this.streams.size) {
      const s = this.summary(m, "");
      for (const c of [...this.streams]) {
        c.send(`id: ${seq}\nevent: vote\ndata: ${JSON.stringify(vote)}\n\n`);
        if (s.status === "complete") {
          c.send(`event: complete\ndata: ${JSON.stringify({ votes_total: s.votes })}\n\n`);
          this.drop(c);
        }
      }
    }
    return json({ vote }, 201);
  }

  /** Delete everything of this job: storage, alarm, waiting long-polls and open streams. */
  async wipe() {
    for (const c of [...this.streams]) {
      c.send('event: gone\ndata: {"reason": "deleted or expired"}\n\n');
      this.drop(c);
    }
    await this.ctx.storage.deleteAlarm();
    await this.ctx.storage.deleteAll();
    this.mem = null;
    this.leases.clear();
    this.wake();
  }

  async alarm() {
    const m = this.load();
    if (m.job && Date.now() < m.job.expires) {
      await this.ctx.storage.setAlarm(m.job.expires);
      return;
    }
    const owner = m.job ? m.job.owner : null, id = m.job ? m.job.id : null;
    await this.wipe();
    if (owner) await accountStub(this.env, owner).forget(id);
  }
}

// ------------------------------------------------------------------------------------------------ one API key
export class Account extends DurableObject {
  constructor(ctx, env) {
    super(ctx, env);
    this.sql = ctx.storage.sql;
    this.sql.exec("CREATE TABLE IF NOT EXISTS jobs (id TEXT PRIMARY KEY, created REAL NOT NULL, expires REAL NOT NULL, idem TEXT, confirmed INTEGER NOT NULL DEFAULT 0, fp TEXT)");
    this.sql.exec("CREATE TABLE IF NOT EXISTS creates (t REAL NOT NULL)");
    try {
      this.sql.exec("SELECT fp FROM jobs LIMIT 0");
    } catch (e) {
      this.sql.exec("ALTER TABLE jobs ADD COLUMN fp TEXT");     // an account made before keys were bound to bodies
    }
  }

  prune(now) {
    this.sql.exec("DELETE FROM jobs WHERE expires <= ? OR (confirmed = 0 AND created <= ?)", now, now - 60000);
    this.sql.exec("DELETE FROM creates WHERE t <= ?", now - 3600000);
  }

  /** Make room for a new job. Expired rows go first, so a key whose job has expired is free again. A key already
   * used with a different body (fingerprint) is refused; an older row without a fingerprint counts as the same. */
  reserve(id, idem, fp, now) {
    this.prune(now);
    if (idem) {
      const row = this.sql.exec("SELECT id, confirmed, fp FROM jobs WHERE idem = ?", idem).toArray()[0];
      if (row && row.fp !== null && row.fp !== fp) return { reused: true };
      if (row) return row.confirmed ? { existing: row.id } : { busy: true };
    }
    const live = this.sql.exec("SELECT COUNT(*) AS c FROM jobs").one().c;
    if (live >= HOSTED_LIMITS.jobs_per_key) return { error: "too_many_jobs" };
    const made = this.sql.exec("SELECT COUNT(*) AS c FROM creates").one().c;
    if (made >= HOSTED_LIMITS.jobs_created_per_hour_per_key) return { error: "rate" };
    this.sql.exec("INSERT INTO jobs (id, created, expires, idem, confirmed, fp) VALUES (?, ?, ?, ?, 0, ?)", id, now, now + LIMITS.ttl_hours_max * 3600000, idem, fp);
    this.sql.exec("INSERT INTO creates (t) VALUES (?)", now);
    return { ok: true };
  }

  confirm(id, expires) {
    this.sql.exec("UPDATE jobs SET expires = ?, confirmed = 1 WHERE id = ?", expires, id);
  }

  /** The job was not made (for example, its body was invalid): free its place, and do not count it as a create. */
  release(id) {
    this.sql.exec("DELETE FROM jobs WHERE id = ?", id);
    this.sql.exec("DELETE FROM creates WHERE rowid = (SELECT MAX(rowid) FROM creates)");
  }

  forget(id) {
    this.sql.exec("DELETE FROM jobs WHERE id = ?", id);
  }

  list(limit, offset, now) {
    this.prune(now);
    const ids = this.sql.exec("SELECT id FROM jobs WHERE confirmed = 1 ORDER BY created DESC, id LIMIT ? OFFSET ?", limit + 1, offset).toArray().map((r) => r.id);
    return { ids: ids.slice(0, limit), more: ids.length > limit };
  }
}
