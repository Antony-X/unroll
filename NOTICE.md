# Third-party components

The MIT licence in `LICENSE` covers the Unroll code. These parts keep their own licences:

| Path | Component | Licence |
|---|---|---|
| `brush/vendor/p5.min.js` | [p5.js](https://p5js.org) 2.2.0, unmodified | LGPL-2.1 |
| `brush/vendor/p5.brush.js` | [p5.brush](https://github.com/acamposuribe/p5.brush) 2.2.3, unmodified | MIT |
| `tap_app/public/fonts/Geist-*.woff2` | [Geist](https://github.com/vercel/geist-font) font by Vercel | SIL Open Font License 1.1 |
| (not included) base model | [Qwen/Qwen3.5-9B](https://huggingface.co/Qwen/Qwen3.5-9B), used through `transformers` | Apache-2.0 |
| (not included) our adapter | [Antony-X/unroll-flower-painter](https://huggingface.co/Antony-X/unroll-flower-painter) | Apache-2.0 |

All paintings in `docs/`, `run/rounds/demo/` and `tap_app/public/assets/` were painted by our own model (base Qwen3.5-9B
with or without our adapter) and rendered with p5.brush. They were resized, never retouched.
