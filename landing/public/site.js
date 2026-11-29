/* Unroll landing page, round 5. No libraries. Everything here is optional: the page reads in full without it. */

const reduced = window.matchMedia('(prefers-reduced-motion: reduce)').matches;

/* The call in the hero plays once: the judge line waits, six people each pick one side of a pair, the scores go back.
   The finished state is what the HTML already shows, so no script and reduced motion both see the end. */
(() => {
  const state = document.querySelector('[data-call-state]');
  const picks = document.querySelector('[data-call-picks]');
  if (!state || !picks || reduced) return;

  const taps = [...picks.children];
  const done = state.textContent;
  let played = false;

  function play() {
    if (played) return;
    played = true;
    state.textContent = 'waiting for people';
    state.classList.add('is-waiting');
    picks.classList.add('is-running');
    taps.forEach((t) => t.classList.remove('is-in'));
    // Picks arrive unevenly, the way people do: each person takes about a second, and they tap in parallel.
    const at = [520, 700, 860, 1060, 1210, 1400];
    at.forEach((ms, k) => setTimeout(() => taps[k].classList.add('is-in'), ms));
    setTimeout(() => {
      state.textContent = done;
      state.classList.remove('is-waiting');
    }, 1650);
  }

  const card = state.closest('.call');
  if (!('IntersectionObserver' in window)) { play(); return; }
  const io = new IntersectionObserver((entries) => {
    if (entries.some((e) => e.isIntersecting)) { io.disconnect(); play(); }
  }, { threshold: 0.6 });
  io.observe(card);
})();

/* 03 Live: one plate cut into three frames (a player, the tap, the row in the run). The same grease-pencil ring marks
   each one. The rings are drawn here in the frame's own pixels, so the line has one weight at every size; without
   script the HTML's own rings show, already drawn. When the strip comes into view the rings draw once, in order, and
   the new row lands in the run; with reduced motion everything is simply there. */
(() => {
  const fig = document.querySelector('.lve');
  if (!fig) return;
  const rings = [...fig.querySelectorAll('.lve__ring')];

  // A seeded generator, so each ring keeps its own wobble every time it is redrawn.
  const seeded = (seed) => () => { seed = (seed * 16807) % 2147483647; return (seed - 1) / 2147483646; };
  const f = (v) => v.toFixed(1);

  // A loop drawn by hand: it starts low on the left, runs past its start and opens a little (as _build/polish29/pencil.py).
  function loopPath(w, h, seed) {
    const rnd = seeded(seed * 7919 + 13);
    const phase = rnd() * 6.28;
    const rot = ((w / h > 2) ? -1.5 : -7) * Math.PI / 180;
    const k = (w / h > 2) ? 0.47 : 0.44;
    const cx = w / 2, cy = h / 2, rx = w * k, ry = h * k;
    const pts = [];
    const n = 36;
    for (let k = 0; k <= n; k++) {
      const t = (205 + 398 * k / n) * Math.PI / 180;
      const grow = 1 + 0.07 * k / n;
      const wob = 1 + 0.045 * Math.sin(3 * t + phase);
      const x = rx * grow * wob * Math.cos(t), y = ry * grow * wob * Math.sin(t);
      pts.push([cx + x * Math.cos(rot) - y * Math.sin(rot), cy + x * Math.sin(rot) + y * Math.cos(rot)]);
    }
    let d = `M${f(pts[0][0])} ${f(pts[0][1])}`;
    for (let i = 0; i < n; i++) {
      const p0 = pts[Math.max(i - 1, 0)], p1 = pts[i], p2 = pts[i + 1], p3 = pts[Math.min(i + 2, n)];
      d += ` C${f(p1[0] + (p2[0] - p0[0]) / 6)} ${f(p1[1] + (p2[1] - p0[1]) / 6)} ${f(p2[0] - (p3[0] - p1[0]) / 6)} ${f(p2[1] - (p3[1] - p1[1]) / 6)} ${f(p2[0])} ${f(p2[1])}`;
    }
    return d;
  }

  function draw() {
    rings.forEach((svg) => {
      const w = svg.clientWidth || svg.getBoundingClientRect().width;
      const h = svg.clientHeight || svg.getBoundingClientRect().height;
      if (!w || !h) return;
      svg.setAttribute('viewBox', `0 0 ${f(w)} ${f(h)}`);
      svg.removeAttribute('preserveAspectRatio');
      svg.classList.add('is-px');
      svg.querySelector('path').setAttribute('d', loopPath(w, h, Number(svg.dataset.seed) || 1));
    });
  }
  draw();
  let raf = 0;
  window.addEventListener('resize', () => { cancelAnimationFrame(raf); raf = requestAnimationFrame(draw); });
  if (document.fonts && document.fonts.ready) document.fonts.ready.then(draw);

  if (reduced || !('IntersectionObserver' in window)) return;
  const count = fig.querySelector('[data-live-count]');
  const total = count ? count.textContent : '';
  fig.classList.add('is-armed');
  if (count) count.textContent = String(Number(total) - 1);
  const io = new IntersectionObserver((entries) => {
    if (!entries.some((e) => e.isIntersecting)) return;
    io.disconnect();
    requestAnimationFrame(() => fig.classList.add('is-played'));
    if (count) setTimeout(() => { count.textContent = total; }, 1900);
  }, { threshold: 0.45 });
  io.observe(fig);
})();

/* 05 Use cases (the pairs to vote on and the call that follows them) is driven by pairs.js. */

/* The nav stays with the reader. Once they scroll past the top it tightens, and the early-access link becomes a small
   filled button, so the one action is always a tap away. */
(() => {
  const top = document.querySelector('[data-top]');
  if (!top) return;
  const hero = document.querySelector('.hero');
  // The nav takes the paper it is over: the hero's cool paper, then the warm paper of the rest of the page.
  const set = () => {
    top.classList.toggle('is-stuck', window.scrollY > 80);
    top.classList.toggle('is-warm', !!hero && hero.getBoundingClientRect().bottom < top.offsetHeight);
  };
  set();
  window.addEventListener('scroll', set, { passive: true });
})();
