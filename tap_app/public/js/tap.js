/* Unroll tap page (hosted): show a pair, take one tap, show the next. Ten pairs make a round. */
(function () {
  "use strict";
  const U = window.Unroll;
  const $ = (id) => document.getElementById(id);
  const app = $("app"), pairEl = $("pair");
  const opts = Array.from(pairEl.querySelectorAll(".pair-opt"));
  const imgs = opts.map((b) => b.querySelector("img"));
  const ARM_MS = 220;      // a tap this soon after a pair appears is the finger still leaving the last one
  const NEXT_MS = 230;     // how long the chosen painting stays lifted before the next pair
  const SPELL = ["no", "one", "two", "three", "four", "five", "six", "seven", "eight", "nine", "ten"];
  const spell = (n) => SPELL[n] || String(n);

  let pair = null, state = "wait", shownAt = 0, liveSince = 0, raf = 0;
  let round = -1, sitMs = 0, sitN = 0;    // the round on screen; time and taps of this sitting

  if (U.config.env !== "prod") { $("testTag").hidden = false; $("testTag").textContent = String(U.config.env || "test").toUpperCase(); }

  // ---- your gallery name (the server picks the name)
  function paintMe() {
    if (!U.me.name) return;
    $("whoDot").style.background = U.hueColor(U.me.hue, false);
    $("whoName").textContent = U.me.name;
    $("who").classList.add("is-on");
  }
  let shut = false;        // the "closed" note is on screen
  U.on("hello", () => {
    paintMe();
    if (shut) { shut = false; round = -1; show(); }   // the door opened again: carry on
  });
  paintMe();
  let lateSince = 0;
  setInterval(() => {   // only said when taps have been waiting on the phone for a while
    lateSince = U.unsent() ? lateSince || Date.now() : 0;
    $("who").classList.toggle("is-late", !!lateSince && Date.now() - lateSince > 5000);
  }, 1000);

  // ---- progress: one short bar per pair of the round
  function paintSteps(p, fresh) {
    const el = $("steps");
    if (el.children.length !== p.size) el.innerHTML = new Array(p.size).fill("<i></i>").join("");
    Array.from(el.children).forEach((seg, i) => {
      seg.classList.toggle("is-on", i < p.done);
      seg.classList.toggle("is-new", !!fresh && i === p.done - 1);
    });
    $("countN").textContent = p.done;
    $("countOf").textContent = p.size;
  }
  function tick() {
    $("clock").textContent = U.fmtSec(sitMs + (liveSince ? performance.now() - liveSince : 0));
    raf = requestAnimationFrame(tick);
  }

  function screen(name) { app.dataset.state = name; }
  function note(title, text, retry) {
    cancelAnimationFrame(raf);
    $("noteTitle").textContent = title;
    $("noteText").textContent = text;
    $("retry").hidden = !retry;
    screen("note");
  }

  async function show() {
    state = "wait";
    pairEl.dataset.state = "wait";
    let next;
    try { next = await U.pairs.next(); } catch (e) { note("No connection", "The paintings did not load. Check your internet.", true); return; }
    const p = U.pairs.progress();
    if (p.all) { allDone(); return; }
    if (p.round !== round) { round = p.round; sitMs = 0; sitN = 0; }
    paintSteps(p, false);
    pair = next;
    opts.forEach((btn, i) => {
      btn.classList.remove("is-picked", "is-passed");
      imgs[i].src = (i === 0 ? next.a : next.b).src;
    });
    $("flower").textContent = next.flower;
    screen("run");
    pairEl.classList.remove("pair-enter", "pair-exit");
    void pairEl.offsetWidth;
    pairEl.classList.add("pair-enter");
    await new Promise((r) => requestAnimationFrame(() => requestAnimationFrame(r)));
    if (pair !== next) return;
    shownAt = liveSince = performance.now();
    cancelAnimationFrame(raf);
    tick();
    setTimeout(() => { if (pair === next && state === "wait") { state = "live"; pairEl.dataset.state = "live"; } }, ARM_MS);
  }

  function choose(side) {
    if (state !== "live" || !pair) return;
    state = "picked";
    pairEl.dataset.state = "picked";
    const ms = performance.now() - shownAt;
    liveSince = 0;
    sitMs += ms;
    sitN += 1;
    opts.forEach((btn) => btn.classList.add(btn.dataset.side === side ? "is-picked" : "is-passed"));
    U.sendTap({ a: pair.a.id, b: pair.b.id, winner: (side === "a" ? pair.a : pair.b).id, ms });
    U.buzz(10);
    if (!$("hint").classList.contains("is-gone")) { $("hint").classList.add("is-gone"); U.store.set("unroll.tap.hint", 1); }
    const was = round;
    const p = U.pairs.progress();
    const roundOver = p.all || p.round !== was;
    paintSteps(roundOver ? { size: $("steps").children.length, done: $("steps").children.length } : p, true);
    setTimeout(() => {
      if (roundOver) { roundDone(p); return; }
      pairEl.classList.remove("pair-enter");
      pairEl.classList.add("pair-exit");
      setTimeout(show, 150);
    }, NEXT_MS);
  }

  async function showGalleryTotal(element) {
    element.textContent = "Loading the gallery session total…";
    try {
      const snapshot = await U.api("/api/state");
      if (!Number.isSafeInteger(snapshot.total) || snapshot.total < 0) throw new Error("Missing total");
      element.textContent = "Gallery session total: " + snapshot.total.toLocaleString() +
        (snapshot.total === 1 ? " tap." : " taps.");
    } catch {
      element.textContent = "The gallery session total is temporarily unavailable.";
    }
  }

  function roundDone(p) {
    cancelAnimationFrame(raf);
    $("sumSec").textContent = U.fmtSec(sitMs);
    $("sumLine").textContent = `${spell(sitN)} ${sitN === 1 ? "pair" : "pairs"} judged, ${U.fmtSec(sitMs / Math.max(1, sitN))} s each`;
    $("sumYou").textContent = `you, ${U.fmtSec(sitMs)} s`;
    $("sumBar").style.width = "0%";
    const left = p.all ? 0 : p.size - p.done;
    $("again").hidden = p.all;
    $("again").textContent = left === 10 ? "Ten more" : `${spell(left).replace(/^./, (c) => c.toUpperCase())} more`;
    showGalleryTotal($("lookup"));
    screen("run");            // restart the ring's drawing each time
    void app.offsetWidth;
    screen("done");
    U.buzz(30);
    requestAnimationFrame(() => requestAnimationFrame(() => { $("sumBar").style.width = Math.max(2, Math.min(100, (sitMs / 30000) * 100)) + "%"; }));
  }
  function allDone() {
    note("You judged them all", "", false);
    showGalleryTotal($("noteText"));
  }

  opts.forEach((btn) => {
    btn.addEventListener("pointerdown", (ev) => { ev.preventDefault(); choose(btn.dataset.side); });
    btn.addEventListener("click", (ev) => { if (ev.detail === 0) choose(btn.dataset.side); });   // keyboard
  });
  addEventListener("keydown", (ev) => {
    if (ev.key === "ArrowLeft") choose("a");
    if (ev.key === "ArrowRight") choose("b");
  });
  $("again").addEventListener("click", () => { sitMs = 0; sitN = 0; show(); });
  $("retry").addEventListener("click", () => location.reload());
  document.addEventListener("contextmenu", (ev) => ev.preventDefault());   // a long press on a painting is a tap, not a menu

  U.on("session", () => { round = -1; sitMs = 0; sitN = 0; show(); });     // the host started a new session: begin again
  U.on("closed", (why) => {   // only a phone the server does not know gets this; one that is in keeps going
    shut = true;
    $("who").classList.remove("is-on");
    note(why === "full" ? "The room is full" : "This round is closed", "Check back when the next session opens.", false);
  });

  if (U.store.get("unroll.tap.hint", 0)) $("hint").classList.add("is-gone");
  show();
})();
