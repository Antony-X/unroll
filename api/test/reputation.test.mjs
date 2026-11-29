import assert from "node:assert/strict";
import { mkdtemp, rm } from "node:fs/promises";
import { tmpdir } from "node:os";
import { join } from "node:path";
import test from "node:test";
import { build } from "esbuild";
import { Miniflare } from "miniflare";

test("distinct control pairs persist across sessions and Worker restarts", async () => {
  const fixture = [
    'import worker, { Room } from "../tap_app/worker/index.js";',
    'export class TestRoom extends Room {',
    '  advance() { this.flush(); this.setMeta("session", ++this.session); this.resetMemory(); }',
    '}',
    'export default { async fetch(req, env) {',
    '  if (new URL(req.url).pathname === "/test/advance") {',
    '    await env.ROOM.get(env.ROOM.idFromName("main")).advance(); return new Response("ok");',
    '  }',
    '  return worker.fetch(req, env);',
    '} };'
  ].join("\n");
  const { outputFiles } = await build({ stdin: { contents: fixture, resolveDir: process.cwd() }, bundle: true,
    write: false, format: "esm", external: ["cloudflare:workers"] });
  const storage = await mkdtemp(join(tmpdir(), "unroll-calibration-"));
  const options = { modules: true, script: outputFiles[0].text, compatibilityDate: "2026-07-01",
    durableObjects: { ROOM: { className: "TestRoom", useSQLite: true } }, durableObjectsPersist: storage };
  let mf = new Miniflare(options);
  const call = path => mf.dispatchFetch("http://localhost" + path);
  const tap = async taps => {
    const res = await mf.dispatchFetch("http://localhost/api/taps", { method: "POST", headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ d: "fixture-phone", taps }) });
    return res.json();
  };
  try {
    // Four distinct fixture checks, all failed. Ordinary choices contribute no evidence.
    const controls = [{ p: "p1636d", w: 1 }, { p: "p1a430", w: 0 }, { p: "p4d15e", w: 0 }, { p: "p5f84f", w: 0 }];
    assert.equal((await tap([controls[0], controls[0]])).acks[1].r, 1);
    for (let i = 0; i < 3; i++) {
      await call("/test/advance");
      await tap([controls[0], { p: "p014ca", w: 0 }]);
    }
    assert.equal((await (await call("/api/state")).json()).calibration.review_devices, 0);
    await tap(controls.slice(1));
    await call("/test/advance");
    await mf.dispose();
    mf = new Miniflare(options);
    await tap([{ p: "p014ca", w: 1 }]);
    assert.deepEqual((await (await call("/api/state")).json()).calibration, { observed_devices: 1, review_devices: 1 });
  } finally {
    await mf.dispose();
    await rm(storage, { recursive: true, force: true });
  }
});
