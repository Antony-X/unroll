# Third-party components

The MIT licence in `LICENSE` covers the Unroll code. These parts keep their own licences, and each licence text sits
next to the files it covers:

| Path | Component | Licence | Licence text |
|---|---|---|---|
| `brush/vendor/p5.min.js` | [p5.js](https://p5js.org) 2.2.0, unmodified | LGPL-2.1 | `brush/vendor/LICENSE-p5.js.txt` |
| `brush/vendor/p5.brush.js` | [p5.brush](https://github.com/acamposuribe/p5.brush) 2.2.3 by Alejandro Campos Uribe, unmodified | MIT | `brush/vendor/LICENSE-p5.brush.md` |
| `tap_app/public/fonts/Geist-*.woff2` | [Geist](https://github.com/vercel/geist-font) 1.800, latin and latin-ext subsets | SIL Open Font License 1.1 | `tap_app/public/fonts/OFL.txt` |
| (not included) base model | [Qwen/Qwen3.5-9B](https://huggingface.co/Qwen/Qwen3.5-9B), used through `transformers` | Apache-2.0 | |
| (not included) our adapter | [Antony-X/unroll-flower-painter](https://huggingface.co/Antony-X/unroll-flower-painter) | Apache-2.0 | |

The Python package (`pip install -e .`) contains none of these: its wheel holds only the `unroll/` code and `LICENSE`.

## Where the copies come from

- **p5.js.** `p5.min.js` is `lib/p5.min.js` from the npm package `p5@2.2.0`. `LICENSE-p5.js.txt` is that package's
  `license.txt`, the same file as `license.txt` at the p5.js tag
  [v2.2.0](https://github.com/processing/p5.js/tree/v2.2.0). That tag is the source of this build, and the
  unminified build is `lib/p5.js` in the same npm package. The authors are listed in its
  [CONTRIBUTORS.md](https://github.com/processing/p5.js/blob/v2.2.0/CONTRIBUTORS.md). `brush/render.html` loads
  the library with a plain `<script>` tag, so any other build of p5.js 2.2 can be put in its place.
- **p5.brush.** `p5.brush.js` is `dist/p5.brush.js` from the npm package `p5.brush@2.2.3`, and
  `LICENSE-p5.brush.md` is that package's `LICENSE.md` ("Copyright (c) 2023-2026 Alejandro Campos Uribe").
- **Geist.** The font files name themselves "Copyright 2024 The Geist Project Authors
  (https://github.com/vercel/geist-font)", version 1.800. `OFL.txt` is the licence file published with that build in
  Google Fonts ([ofl/geist/OFL.txt](https://github.com/google/fonts/blob/main/ofl/geist/OFL.txt)), which carries the
  same copyright line. The Geist repository's own
  [LICENSE.txt](https://github.com/vercel/geist-font/blob/main/LICENSE.txt) is the same licence with the line
  "Copyright (c) 2023 Vercel, in collaboration with basement.studio".

All paintings in `docs/`, `run/rounds/demo/` and `tap_app/public/assets/` were painted by our own model (base Qwen3.5-9B
with or without our adapter) and rendered with p5.brush. They were resized, never retouched.
