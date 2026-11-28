# p5.brush render harness

- `render.html`: loads a sketch, runs it on a 600 x 600 page with a fixed seed, and reports whether it finished and how
  much of the page it painted. `pipeline/render.py` drives it in headless Edge.
- `prompt.md`: the instructions the model gets (the run adds a few rules, see `pipeline/common.py`).
- `contract.json`: which `brush.*` calls and p5 globals a sketch may use, and its size limits.
- `vendor/`: unmodified copies of p5.js 2.2.0 (LGPL-2.1) and p5.brush 2.2.3 (MIT) with their licence texts, so
  rendering works offline. `NOTICE.md` at the top of the repository says where each copy comes from.
