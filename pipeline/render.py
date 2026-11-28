"""Render p5.brush sketches to PNG with the shared harness (brush/render.html) in headless EDGE.

One browser, N pages in parallel, a fresh page per render (p5.brush binds to the first p5 instance on a page), the
browser is recycled every `recycle` renders, and a render that runs past `hard_timeout_s` is abandoned.

    from render import render_many
    report = render_many([(name, code), ...], out_dir, pages=10, backend="d3d11")

As a script (speed test):  python render.py <dir with .js files> <out dir> [--backend d3d11|swiftshader] [--pages N]
"""
import asyncio, base64, json, sys, threading, time
from functools import partial
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

ENV = Path(__file__).resolve().parents[1] / "brush"

GL_ARGS = {
    "swiftshader": ["--use-gl=angle", "--use-angle=swiftshader", "--enable-unsafe-swiftshader"],
    "d3d11": ["--use-gl=angle", "--use-angle=d3d11", "--enable-gpu", "--ignore-gpu-blocklist",
              "--enable-gpu-rasterization"],
}
COMMON_ARGS = ["--disable-gpu-sandbox", "--disable-background-timer-throttling", "--disable-renderer-backgrounding",
               "--disable-backgrounding-occluded-windows", "--mute-audio", "--no-first-run"]


class _Quiet(SimpleHTTPRequestHandler):
    def log_message(self, *a):
        pass


def _serve():
    srv = ThreadingHTTPServer(("127.0.0.1", 0), partial(_Quiet, directory=str(ENV)))
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return srv, f"http://127.0.0.1:{srv.server_address[1]}/render.html"


async def _render_async(items, out_dir, pages, backend, seed, hard_timeout_s, recycle, log):
    from playwright.async_api import async_playwright
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    srv, url = _serve()
    report = {}
    queue = list(items)
    done = 0
    async with async_playwright() as p:
        async def launch():
            return await p.chromium.launch(channel="msedge", headless=True, args=GL_ARGS[backend] + COMMON_ARGS)

        browser = await launch()
        lock = asyncio.Lock()
        since_launch = 0
        active = 0

        async def one(name, code):
            nonlocal since_launch, browser, active
            async with lock:
                # recycle the browser between batches, only when no page is open
                while since_launch >= recycle and active > 0:
                    lock.release(); await asyncio.sleep(0.2); await lock.acquire()
                if since_launch >= recycle:
                    try:
                        await browser.close()
                    except Exception:  # noqa: BLE001
                        pass
                    browser = await launch()
                    since_launch = 0
                since_launch += 1
                active += 1
                b = browser
            t0 = time.time()
            page = None
            try:
                page = await b.new_page(viewport={"width": 700, "height": 700})
                await page.goto(url, wait_until="load")
                await page.evaluate("() => window.harnessReady")
                res = await asyncio.wait_for(
                    page.evaluate("(a) => window.paintSketch({source: a[0], seed: a[1]})", [code, seed]),
                    timeout=hard_timeout_s)
            except asyncio.TimeoutError:
                res = {"ok": False, "stage": "hard_timeout", "error": f"> {hard_timeout_s}s"}
            except Exception as e:  # noqa: BLE001
                res = {"ok": False, "stage": "harness", "error": str(e)[:300]}
            finally:
                if page is not None:
                    try:
                        await page.close()
                    except Exception:  # noqa: BLE001
                        pass
                async with lock:
                    active -= 1
            png = out_dir / f"{name}.png"
            if res.get("ok"):
                png.write_bytes(base64.b64decode(res.pop("png").split(",", 1)[1]))
            elif png.exists():
                png.unlink()
            m = res.get("metrics") or {}
            st = res.get("settle") or {}
            report[name] = {"ok": bool(res.get("ok")), "stage": res.get("stage"), "error": res.get("error"),
                            "shapes": res.get("shapes"), "brushCalls": res.get("brushCalls"),
                            "timingMs": res.get("timingMs"), "wallS": round(time.time() - t0, 2),
                            "settled": st.get("settled"), "settleReason": st.get("reason"),
                            "coverage": m.get("coverage"), "inkMass": m.get("inkMass"),
                            "distinctHues": m.get("distinctHues"), "bboxFill": m.get("bboxFill")}
            return name

        sem = asyncio.Semaphore(pages)

        async def guarded(name, code):
            nonlocal done
            async with sem:
                await one(name, code)
                done += 1
                r = report[name]
                if log:
                    print(f"[{done}/{len(items)}] {name} ok={r['ok']} shapes={r['shapes']} cov={r['coverage']} "
                          f"t={r['timingMs']}ms settled={r['settled']} {r['stage'] or ''}", flush=True)

        try:
            await asyncio.gather(*(guarded(n, c) for n, c in queue))
        finally:
            try:
                await browser.close()
            except Exception:  # noqa: BLE001
                pass
            srv.shutdown()
    return report


def render_many(items, out_dir, pages=10, backend="d3d11", seed=7, hard_timeout_s=180, recycle=20, log=True):
    """items: list of (name, js_code). Writes <out_dir>/<name>.png for every sketch that rendered. Returns a report."""
    return asyncio.run(_render_async(items, out_dir, pages, backend, seed, hard_timeout_s, recycle, log))


async def _gpu_info(backend):
    from playwright.async_api import async_playwright
    srv, url = _serve()
    async with async_playwright() as p:
        b = await p.chromium.launch(channel="msedge", headless=True, args=GL_ARGS[backend] + COMMON_ARGS)
        page = await b.new_page()
        await page.goto(url)
        info = await page.evaluate("""() => { const c = document.createElement('canvas'); const gl = c.getContext('webgl2');
            if (!gl) return 'no webgl2'; const e = gl.getExtension('WEBGL_debug_renderer_info');
            return e ? gl.getParameter(e.UNMASKED_RENDERER_WEBGL) : gl.getParameter(gl.RENDERER); }""")
        await b.close()
    srv.shutdown()
    return info


if __name__ == "__main__":
    args = sys.argv[1:]
    backend = args[args.index("--backend") + 1] if "--backend" in args else "d3d11"
    pages = int(args[args.index("--pages") + 1]) if "--pages" in args else 10
    limit = int(args[args.index("--limit") + 1]) if "--limit" in args else None
    if "--info" in args:
        print(backend, "->", asyncio.run(_gpu_info(backend)))
        sys.exit()
    src, out = Path(args[0]), Path(args[1])
    files = sorted(src.glob("*.js"))[:limit]
    items = [(f.stem, f.read_text(encoding="utf-8")) for f in files]
    t = time.time()
    rep = render_many(items, out, pages=pages, backend=backend)
    wall = time.time() - t
    out.mkdir(parents=True, exist_ok=True)
    (out / "report.json").write_text(json.dumps(rep, indent=1), encoding="utf-8")
    ok = [r for r in rep.values() if r["ok"]]
    ts = sorted(r["timingMs"] for r in ok)
    print(json.dumps({"backend": backend, "pages": pages, "n": len(items), "ok": len(ok), "wall_s": round(wall, 1),
                      "renders_per_hour": round(len(items) / wall * 3600),
                      "median_ms": ts[len(ts) // 2] if ts else None, "max_ms": ts[-1] if ts else None,
                      "unsettled": sum(1 for r in ok if not r["settled"])}))
