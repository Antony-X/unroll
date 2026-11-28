/* Unroll tap, hosted: shared page code (window.Unroll). The same names as web/js/core.js, so the game and the
   Lab view run on it, but the data is the hand-picked pair set and taps travel over one WebSocket.

   identity   Unroll.me = {id, name, hue}     id is random and stays on the phone; the name comes from the server
   pairs      await Unroll.pairs.next()       {a, b, flower, pid}: a is shown left, b right (sides are shuffled here)
              Unroll.pairs.progress()         {round, rounds, done, size, all}
   taps       Unroll.sendTap({a, b, winner, ms})    kept on the phone until the server confirms it
   events     Unroll.on("hello" | "session" | "closed" | "sync", fn)
*/
(function () {
  "use strict";
  const U = (window.Unroll = window.Unroll || {});
  const CFG = (U.config = window.UNROLL_CONFIG || { env: "local" });
  U.params = new URLSearchParams(location.search);

  const wanted = U.params.get("theme");
  if (wanted === "dark" || wanted === "light") document.documentElement.dataset.theme = wanted;

  // ---- storage that never throws (private windows, blocked storage)
  const store = {
    get(key, fallback) { try { const v = localStorage.getItem(key); return v === null ? fallback : JSON.parse(v); } catch (e) { return fallback; } },
    set(key, value) { try { localStorage.setItem(key, JSON.stringify(value)); } catch (e) { /* fine */ } },
  };
  U.store = store;

  const listeners = {};
  U.on = (name, fn) => { (listeners[name] = listeners[name] || []).push(fn); };
  const emit = (name, data) => (listeners[name] || []).forEach((fn) => { try { fn(data); } catch (e) { /* a listener's trouble is its own */ } });

  // ---- who is tapping. The phone only makes up a random id; the server turns it into a name ("Quiet Iris").
  function randomId() {
    const bytes = new Uint8Array(12);
    try { crypto.getRandomValues(bytes); } catch (e) { for (let i = 0; i < 12; i++) bytes[i] = Math.floor(Math.random() * 256); }
    return "d" + Array.from(bytes, (b) => b.toString(16).padStart(2, "0")).join("");
  }
  const KEY = "unroll.tap." + (CFG.env || "local");   // the test site and the real one never share a phone's state
  let saved = store.get(KEY, null);
  if (!saved || !/^[A-Za-z0-9_-]{8,32}$/.test(String(saved.id || ""))) saved = { id: randomId(), name: "", hue: 232, session: null, done: [], unsent: [], count: 0 };
  const me = (U.me = { id: saved.id, name: saved.name || "", hue: saved.hue || 232 });
  let session = saved.session;
  const done = new Set(saved.done || []);
  let unsent = Array.isArray(saved.unsent) ? saved.unsent : [];
  let counter = saved.count || 0;
  const save = () => store.set(KEY, { id: me.id, name: me.name, hue: me.hue, session, done: Array.from(done), unsent, count: counter });
  /* colour for a handle, readable on both themes */
  U.hueColor = (hue, dark) => `hsl(${hue} ${dark ? "85% 72%" : "72% 46%"})`;
  const SIM_WORDS = ["Amber", "Azure", "Bold", "Calm", "Coral", "Fair", "Gentle", "Gold", "Jade", "Kind", "Lucky", "Mild", "Misty", "Opal", "Pale", "Proud", "Quiet", "Rosy", "Shy", "Soft", "Sunny", "Velvet", "Warm", "Wild"];
  const SIM_NAMES = ["Poppy", "Iris", "Tulip", "Peony", "Rose", "Daisy", "Lily", "Aster", "Lotus", "Dahlia", "Violet", "Orchid", "Clover", "Camellia"];
  const SIM_HUES = [232, 262, 292, 328, 8, 28, 46, 96, 150, 176, 200];
  const rnd = (n) => Math.floor(Math.random() * n);
  U.randomHandle = () => ({ name: SIM_WORDS[rnd(SIM_WORDS.length)] + " " + SIM_NAMES[rnd(SIM_NAMES.length)], hue: SIM_HUES[rnd(SIM_HUES.length)] });

  // ---- server calls (same origin only)
  U.backend = null;
  U.api = async function (path, options) {
    const ctl = new AbortController();
    const timer = setTimeout(() => ctl.abort(), (options && options.timeout) || 4000);
    try {
      const res = await fetch(path, Object.assign({ signal: ctl.signal, cache: "no-store" }, options));
      if (!res.ok) throw new Error("HTTP " + res.status);
      return await res.json();
    } finally { clearTimeout(timer); }
  };

  // ---- the pair set (a static file, so it costs the server nothing)
  let set = null, loading = null;
  U.loadPool = function () {
    if (set) return Promise.resolve(set);
    if (loading) return loading;
    loading = (async () => {
      let data = null;
      for (let tries = 0; tries < 4 && !data; tries++) {
        try {
          const res = await fetch("data/pairs.json");   // the page preloads this file; the server makes browsers re-check it
          if (res.ok) data = await res.json();
        } catch (e) { /* try again */ }
        if (!data) await new Promise((r) => setTimeout(r, 400 * (tries + 1)));
      }
      if (!data) { loading = null; throw new Error("no pairs"); }
      const items = [];
      Object.keys(data.pairs).forEach((pid) => {
        const p = data.pairs[pid];
        items.push({ id: pid + "a", src: p.a, flower: p.flower, pair: pid, side: 0, stage: "final" });
        items.push({ id: pid + "b", src: p.b, flower: p.flower, pair: pid, side: 1, stage: "final" });
      });
      // the fields the Lab view and the game expect from a "pool"
      set = Object.assign(data, { items, stages: [], flowers: [], run: { present: false }, mix: {} });
      U.pool = set;
      return set;
    })();
    return loading;
  };
  U.item = (id) => (set ? set.items.find((it) => it.id === id) : null);

  // ---- the order of pairs on this phone: round by round; inside a round the first pair is fixed, the rest are
  // shuffled with the phone's id as the seed (so a reload continues the same order)
  function seeded(seed) {
    let a = 0;
    for (let i = 0; i < seed.length; i++) a = (Math.imul(a, 31) + seed.charCodeAt(i)) >>> 0;
    return () => {
      a = (a + 0x6D2B79F5) >>> 0;
      let t = a;
      t = Math.imul(t ^ (t >>> 15), t | 1);
      t ^= t + Math.imul(t ^ (t >>> 7), t | 61);
      return ((t ^ (t >>> 14)) >>> 0) / 4294967296;
    };
  }
  let plan = null;
  function buildPlan() {
    plan = set.rounds.map((round, r) => {
      const rest = round.ids.filter((id) => id !== round.first);
      const rand = seeded(me.id + ":" + r);
      for (let i = rest.length - 1; i > 0; i--) { const j = Math.floor(rand() * (i + 1)); [rest[i], rest[j]] = [rest[j], rest[i]]; }
      return (round.first ? [round.first] : []).concat(rest);
    });
  }
  function nextId(skip) {
    for (const round of plan) for (const id of round) if (!done.has(id) && id !== skip) return id;
    return null;
  }
  function makePair(pid) {
    const p = set.pairs[pid];
    const sides = seeded(me.id + ":" + pid)() < 0.5 ? ["a", "b"] : ["b", "a"];   // which painting is on the left
    const item = (s) => ({ id: pid + s, src: p[s], flower: p.flower });
    const pair = { pid, flower: p.flower, kind: "pair", a: item(sides[0]), b: item(sides[1]) };
    pair.ready = Promise.all([pair.a, pair.b].map((it) => new Promise((ok) => {
      const img = new Image();
      img.onload = img.onerror = () => ok();
      img.src = it.src;
      if (img.decode) img.decode().then(ok, ok);
    })));
    return pair;
  }
  const warm = new Map();
  let again = 0;   // when every pair is judged the game still gets pairs to show; those taps are not sent
  U.pairs = {
    async next() {
      await U.loadPool();
      if (!plan) buildPlan();
      let pid = nextId(null);
      if (!pid) { const all = plan.flat(); pid = all[again++ % all.length]; }
      const pair = warm.get(pid) || makePair(pid);
      warm.delete(pid);
      const after = nextId(pid);
      if (after && !warm.has(after)) warm.set(after, makePair(after));   // the pictures of the pair after this one
      await Promise.race([pair.ready, new Promise((r) => setTimeout(r, 2500))]);
      return pair;
    },
    async prime() { await U.loadPool(); if (!plan) buildPlan(); const pid = nextId(null); if (pid && !warm.has(pid)) warm.set(pid, makePair(pid)); },
    /* where this phone is: round (0-based), how many of the round are done, the size of the round, all = nothing left */
    progress() {
      if (!set) return { round: 0, rounds: 0, done: 0, size: 10, all: false, total: done.size };
      if (!plan) buildPlan();
      for (let r = 0; r < plan.length; r++) {
        const n = plan[r].filter((id) => done.has(id)).length;
        if (n < plan[r].length) return { round: r, rounds: plan.length, done: n, size: plan[r].length, all: false, total: done.size };
      }
      const last = plan.length - 1;
      return { round: last, rounds: plan.length, done: plan[last].length, size: plan[last].length, all: true, total: done.size };
    },
  };

  // ---- taps: one WebSocket; a POST every two seconds when a socket cannot be had
  let ws = null, fails = 0, httpMode = false, posting = false, retryTimer = null, helloSeen = false, closedAt = 0;
  U.closed = null;      // "locked" | "full" when the server takes no new phones
  U.inRoom = false;
  U.unsent = () => unsent.length;
  const sentAt = new Map();   // tap number -> when it was last sent

  function transmit(tap) {
    if (ws && ws.readyState === 1) {
      try { ws.send(JSON.stringify({ t: "tap", p: tap.p, w: tap.w, ms: tap.ms, c: tap.c })); sentAt.set(tap.c, Date.now()); } catch (e) { /* the retry gets it */ }
    }
  }
  function handle(m) {
    if (!m || typeof m !== "object") return;
    if (m.t === "hi") {
      helloSeen = true;
      U.inRoom = true;      // the server knows this phone in the current session
      U.backend = true;
      U.closed = null;
      me.name = String(m.name || "");
      me.hue = Number(m.hue) || 232;
      U.total = m.total;
      const changed = session !== null && session !== m.session;   // the host started a new session since this phone was last here
      session = m.session;
      if (changed) { done.clear(); unsent = []; sentAt.clear(); warm.clear(); }
      (m.done || []).forEach((id) => done.add(id));
      save();
      emit("hello", me);
      if (changed) emit("session", { session });
      unsent.forEach(transmit);
    } else if (m.t === "ok") {
      const before = unsent.length;
      unsent = unsent.filter((t) => t.c !== m.c);
      sentAt.delete(m.c);
      if (unsent.length !== before) { save(); emit("sync", { unsent: unsent.length }); }
    } else if (m.t === "reset") {
      done.clear(); unsent = []; sentAt.clear(); warm.clear();
      session = m.session;
      save();
      emit("session", { session });
    } else if (m.t === "no") {
      if (m.why === "locked" || m.why === "full") { U.inRoom = false; U.closed = m.why; closedAt = Date.now(); emit("closed", m.why); }
    }
  }
  function connect() {
    if (ws && ws.readyState <= 1) return;
    if (!("WebSocket" in window)) { httpMode = true; return; }
    let sock;
    try { sock = new WebSocket((location.protocol === "https:" ? "wss://" : "ws://") + location.host + "/api/ws?d=" + me.id); } catch (e) { httpMode = true; return; }
    ws = sock;
    let opened = false;
    const giveUp = setTimeout(() => { if (!opened) { try { sock.close(); } catch (e) { /* closed */ } } }, 5000);
    sock.onopen = () => { opened = true; clearTimeout(giveUp); fails = 0; httpMode = false; };
    sock.onmessage = (ev) => { if (ev.data === "pong") return; try { handle(JSON.parse(ev.data)); } catch (e) { /* not for us */ } };
    sock.onclose = (ev) => {
      clearTimeout(giveUp);
      if (ws === sock) ws = null;
      if (ev.code === 4000) return;                      // this phone opened the page again in another tab
      fails += 1;
      if (fails >= 2 || !opened) httpMode = true;         // no socket on this network: post instead
      const wait = U.closed ? 20000 : Math.min(15000, 700 * 2 ** Math.min(fails, 5)) * (0.6 + 0.8 * Math.random());
      clearTimeout(retryTimer);
      retryTimer = setTimeout(connect, wait);
    };
  }
  async function post() {
    if (posting || (ws && ws.readyState === 1)) return;
    if (!unsent.length && helloSeen) return;
    if (U.closed && Date.now() - closedAt < 20000) return;   // the server takes no new phones: ask again later, not every time
    posting = true;
    try {
      const res = await fetch("api/taps", { method: "POST", headers: { "Content-Type": "application/json" }, cache: "no-store", keepalive: true,
        body: JSON.stringify({ d: me.id, taps: unsent.slice(0, 30).map((t) => ({ p: t.p, w: t.w, ms: t.ms, c: t.c })) }) });
      if (res.ok) {
        const data = await res.json();
        if (data.ok) { handle(data.hi); (data.acks || []).forEach(handle); }
        else handle({ t: "no", why: data.why });
      }
    } catch (e) { /* offline: the taps wait on the phone */ }
    posting = false;
  }
  setInterval(() => {
    const now = Date.now();
    if (ws && ws.readyState === 1) {
      unsent.forEach((t) => { if (now - (sentAt.get(t.c) || 0) > 3000) transmit(t); });   // "slow" answers and lost sends
    } else if (httpMode || !helloSeen) {
      post();
    }
  }, 2000);
  setInterval(() => { if (ws && ws.readyState === 1 && !document.hidden) { try { ws.send("ping"); } catch (e) { /* closed */ } } }, 25000);
  document.addEventListener("visibilitychange", () => { if (!document.hidden) { clearTimeout(retryTimer); connect(); } });
  addEventListener("online", () => { clearTimeout(retryTimer); connect(); });
  addEventListener("pagehide", () => { if (unsent.length && !(ws && ws.readyState === 1)) post(); });

  /* result = {a, b, winner} as picture ids (pair id + "a" or "b"), ms = time from pictures shown to the tap */
  U.sendTap = function (result) {
    const winner = String(result.winner || "");
    const pid = winner.slice(0, -1);
    if (!set || !set.pairs[pid]) return null;
    if (done.has(pid)) return null;            // judged before (the game shows pairs again when all are done)
    counter += 1;
    const tap = { p: pid, w: winner.endsWith("b") ? 1 : 0, ms: Math.max(0, Math.round(result.ms || 0)), c: counter };
    done.add(pid);
    unsent.push(tap);
    if (unsent.length > 60) unsent = unsent.slice(-60);
    save();
    transmit(tap);
    return tap;
  };
  U.myTaps = () => done.size;
  U.connect = connect;
  if (document.body && document.body.dataset.role !== "lab") connect();   // the Lab view opens its own socket

  // ---- sound: small synthesised notes for the game (the tap page is silent: a room of phones should not chirp)
  let ctx = null;
  const sound = (U.sound = {
    muted: store.get("unroll.muted", false),
    setMuted(v) { sound.muted = !!v; store.set("unroll.muted", sound.muted); },
    unlock() {
      if (sound.muted) return;
      try {
        ctx = ctx || new (window.AudioContext || window.webkitAudioContext)();
        if (ctx.state === "suspended") ctx.resume();
      } catch (e) { ctx = null; }
    },
    tone(freq, dur, type, gain, delay) {
      if (sound.muted) return;
      sound.unlock();
      if (!ctx) return;
      const t = ctx.currentTime + (delay || 0);
      const osc = ctx.createOscillator(), g = ctx.createGain();
      osc.type = type || "sine";
      osc.frequency.setValueAtTime(freq, t);
      g.gain.setValueAtTime(0, t);
      g.gain.linearRampToValueAtTime(gain || 0.12, t + 0.012);
      g.gain.exponentialRampToValueAtTime(0.0001, t + (dur || 0.18));
      osc.connect(g).connect(ctx.destination);
      osc.start(t);
      osc.stop(t + (dur || 0.18) + 0.03);
    },
    play(name) {
      if (name === "pick") { sound.tone(660, 0.16, "triangle", 0.11); sound.tone(990, 0.22, "sine", 0.07, 0.05); }
      else if (name === "reward") { [523, 659, 784, 1047].forEach((f, i) => sound.tone(f, 0.24, "triangle", 0.09, i * 0.06)); }
      else if (name === "open") { sound.tone(392, 0.2, "sine", 0.06); }
      else if (name === "done") { [523, 784, 1047, 1319].forEach((f, i) => sound.tone(f, 0.4, "triangle", 0.08, i * 0.09)); }
    },
  });
  U.buzz = (ms) => {
    try {
      const act = navigator.userActivation;
      if (navigator.vibrate && (!act || act.hasBeenActive)) navigator.vibrate(ms || 12);
    } catch (e) { /* no haptics */ }
  };

  // ---- brand marks: the wordmark as drawn on the landing page (strokes), and the open o alone
  U.logo = () => '<svg viewBox="-8.2 -35.2 234 83.5" role="img" aria-label="Unroll">' +
    '<path d="M0 0V25A15 15 0 0 0 30 25M30 0V40M53.5 40V0M53.5 15A15 15 0 0 1 83.5 15V40M107 0V40M107 13A13 13 0 0 1 124.5 .8M195.5 -27V40M217.5 -27V40" fill="none" stroke="currentColor" stroke-width="8.5" stroke-linecap="round" stroke-linejoin="round"/>' +
    '<path d="M173.9 18.7A20 20 0 1 1 155.3 .1" fill="none" stroke="currentColor" stroke-width="8.5" stroke-linecap="round"/>' +
    '<circle cx="168.14" cy="5.86" r="6.04" fill="var(--accent)"/></svg>';
  U.mark = () => '<svg viewBox="0 0 100 100" role="img" aria-label="Unroll"><path d="M82.9 47.8A33 33 0 1 1 52.2 17.1" fill="none" stroke="currentColor" stroke-width="14" stroke-linecap="round"/><circle cx="73.3" cy="26.7" r="10" fill="var(--accent)"/></svg>';
  document.querySelectorAll("[data-logo]").forEach((el) => { el.classList.add("logo"); el.innerHTML = U.logo(); });
  document.querySelectorAll("[data-mark]").forEach((el) => { el.innerHTML = U.mark(); });

  U.fmtSec = (ms) => (ms / 1000).toFixed(1);
})();
