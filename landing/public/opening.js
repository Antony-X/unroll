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
