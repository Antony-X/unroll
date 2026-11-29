(() => {
  const section = document.getElementById('uses');
  if (!section) return;
  const cards = [...section.querySelectorAll('[data-pairs] > .pc')];
  const line = section.querySelector('[data-pairs-askline]');
  const text = line && line.querySelector('[data-pairs-ask-text]');
  const hint = section.querySelector('[data-pairs-hint-text]');
  if (!cards.length || !text) return;
  const reduced = window.matchMedia('(prefers-reduced-motion: reduce)').matches;
  const qs = cards.map((c) => c.querySelector('.pc__q').textContent.replace(/\s+/g, ' ').trim());

  /* ---------- the call: which question it shows, and typing it ---------- */
  let shown = 0;          // index of the card whose question is in the call
  let timer = 0;
  let inView = false;
  let hovered = null;     // card under the mouse
  let focused = null;     // card holding keyboard focus
  let lastVoted = null;   // card the visitor voted on last
  let hoverTimer = 0;

  const mark = (i) => cards.forEach((c, j) => c.classList.toggle('is-asked', j === i));
  const hold = (on) => line.classList.toggle('is-holding', on);

  function setNow(i) {
    clearTimeout(timer);
    shown = i;
    text.textContent = qs[i];
    mark(i);
    hold(true);
  }

  // Erase what is there, then type question i. `fast` is for a card the visitor points at: it must keep up with them.
  function goTo(i, fast, then) {
    clearTimeout(timer);
    if (reduced) { setNow(i); if (then) then(); return; }
    if (text.textContent === qs[i]) { shown = i; mark(i); hold(true); if (then) then(); return; }
    shown = i;
    mark(i);
    hold(false);
    const eraseMs = fast ? 7 : 16;
    const erase = () => {
      const cur = text.textContent;
      if (cur.length && !qs[i].startsWith(cur)) { text.textContent = cur.slice(0, -1); timer = setTimeout(erase, eraseMs); return; }
      type(text.textContent.length);
    };
    const type = (n) => {
      text.textContent = qs[i].slice(0, n);
      if (n < qs[i].length) { timer = setTimeout(() => type(n + 1), fast ? 16 + Math.random() * 10 : 38 + Math.random() * 34); return; }
      hold(true);
      if (then) then();
    };
    erase();
  }

  // Idle: walk through the questions, one every few seconds, while the section is on screen.
  function cycle(delay) {
    clearTimeout(timer);
    if (reduced || !inView || target()) return;
    timer = setTimeout(() => goTo((shown + 1) % qs.length, false, () => cycle(2300)), delay);
  }

  const target = () => hovered || focused || lastVoted;

  function follow() {
    const t = target();
    if (t) goTo(cards.indexOf(t), true);
    else cycle(1600);
  }

  cards.forEach((card) => {
    card.addEventListener('pointerenter', (ev) => {
      if (ev.pointerType !== 'mouse') return;
      clearTimeout(hoverTimer);
      // A short rest before the call follows, so sweeping across the grid does not set off every card.
      hoverTimer = setTimeout(() => { hovered = card; follow(); }, 90);
    });
    card.addEventListener('pointerleave', (ev) => {
      if (ev.pointerType !== 'mouse') return;
      clearTimeout(hoverTimer);
      if (hovered === card) { hovered = null; hoverTimer = setTimeout(follow, 120); }
    });
    card.addEventListener('focusin', () => { focused = card; follow(); });
    card.addEventListener('focusout', (ev) => {
      if (card.contains(ev.relatedTarget)) return;
      if (focused === card) { focused = null; follow(); }
    });
  });

  /* ---------- voting ---------- */
  const restart = (el, cls) => { el.classList.remove(cls); void el.offsetWidth; el.classList.add(cls); };

  cards.forEach((card) => {
    const pair = card.querySelector('.pc__pair');
    if (!pair) return;
    const opts = [...pair.querySelectorAll('.pc__opt')];
    const check = pair.querySelector('.pc__check');
    const plus = pair.querySelector('.pc__plus');
    const say = card.querySelector('[data-pairs-say]');

    let mine = null; // the visitor's own pick on this card

    opts.forEach((opt) => opt.addEventListener('click', () => {
      const side = opt.dataset.side;
      const first = mine === null;
      const same = side === mine;
      mine = side;
      pair.dataset.pick = side;
      opts.forEach((o) => {
        const on = o === opt;
        o.classList.toggle('is-on', on);
        o.setAttribute('aria-pressed', String(on));

      });
      card.classList.add('is-voted');

      say.textContent = 'You picked ' + side.toUpperCase() + '.';
      if (!same) {
        plus.textContent = first ? '+1 vote' : 'Vote moved';
        restart(plus, 'is-go');
      }
      if (!reduced) restart(check, 'is-pop');
      lastVoted = card;
      if (hint) hint.textContent = 'Now try another pair.';
      follow();
    }));
  });

  /* ---------- start ---------- */
  setNow(0);
  if (reduced || !('IntersectionObserver' in window)) return;
  const io = new IntersectionObserver((entries) => {
    entries.forEach((e) => {
      if (e.isIntersecting && !inView) { inView = true; cycle(1400); }
      else if (!e.isIntersecting && inView) {
        inView = false;
        clearTimeout(timer);
        // Off screen the question is written out in full, so a still frame never shows half a word.
        setNow(target() ? cards.indexOf(target()) : shown);
      }
    });
  }, { threshold: 0.2 });
  io.observe(section);
})();
