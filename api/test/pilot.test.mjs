import assert from "node:assert/strict";
import test from "node:test";
import { build } from "esbuild";
import { exportJWK, generateKeyPair, SignJWT } from "jose";
import { Miniflare } from "miniflare";

test("self-service keys and private-panel votes through the Worker", async () => {
  const { privateKey, publicKey } = await generateKeyPair("RS256");
  const jwk = { ...await exportJWK(publicKey), kid: "fixture", alg: "RS256" };
  const issuer = "https://pilot.cloudflareaccess.com", origin = "https://pilot.example";
  const token = (sub, aud, exp = "5m") => new SignJWT({ email: sub + "@example.org", type: "app" })
    .setProtectedHeader({ alg: "RS256", kid: "fixture" }).setIssuer(issuer).setSubject(sub)
    .setAudience(aud).setExpirationTime(exp).sign(privateKey);
  const keyAdmin = await token("lab-one", "signup"), other = await token("lab-two", "signup");
  const panel = await token("voter", "voting");
  const { outputFiles } = await build({ entryPoints: ["src/index.js"], bundle: true, write: false,
    format: "esm", external: ["cloudflare:workers"], loader: { ".html": "text" } });
  const mf = new Miniflare({ modules: true, script: outputFiles[0].text, compatibilityDate: "2026-07-01",
    durableObjects: Object.fromEntries(Object.entries({ JOBS: "Job", ACCOUNTS: "Account", KEY_DIRECTORY: "KeyDirectory" })
      .map(([k, className]) => [k, { className, useSQLite: true }])),
    bindings: { ACCESS_ISSUER: issuer, REGISTRATION_AUD: "signup", VOTER_MODE: "private", VOTER_AUD: "voting" },
    outboundService: async req => {
      assert.equal(req.url, issuer + "/cdn-cgi/access/certs");
      return Response.json({ keys: [jwk] });
    } });
  const call = async (path, { jwt, key, actionOrigin = origin, method = "GET", body } = {}) => {
    const headers = { Origin: actionOrigin };
    if (jwt) headers["Cf-Access-Jwt-Assertion"] = jwt;
    if (key) headers.Authorization = "Bearer " + key;
    if (body) headers["Content-Type"] = "application/json";
    const data = body ? JSON.stringify(body) : undefined;
    if (data) headers["Content-Length"] = String(Buffer.byteLength(data));
    return mf.dispatchFetch(origin + path, { method, headers, body: data });
  };
  const create = "/account?action=create&version=";
  const createKey = async jwt => {
    const result = await call(create, { jwt, method: "POST" });
    assert.equal(result.status, 201);
    assert.equal(result.headers.get("Cache-Control"), "no-store");
    return (await result.text()).match(/<pre>([^<]+)<\/pre>/)[1];
  };
  const changePath = async action => {
    const html = await (await call("/account", { jwt: keyAdmin })).text();
    const version = html.match(/version=([0-9a-f]{64})/)[1];
    return "/account?action=" + action + "&version=" + version;
  };
  try {
    for (const jwt of [undefined, panel, "invalid", await token("expired", "signup", 1)]) {
      assert.equal((await call("/account", { jwt })).status, 403);
    }
    assert.equal((await call(create, { jwt: keyAdmin, actionOrigin: "https://other.example", method: "POST" })).status, 403);
    const key = await createKey(keyAdmin), otherKey = await createKey(other);
    assert.equal((await call(create, { jwt: keyAdmin, method: "POST" })).status, 409);
    const item = text => ({ type: "text", text });
    const made = await call("/v1/jobs", { key, method: "POST", body: { ask: "Which?", pairs: [{ a: item("one"), b: item("two") }] } });
    assert.equal(made.status, 201);
    const job = await made.json(), path = "/v1/jobs/" + job.id;
    assert.equal((await call(path, { key: otherKey })).status, 404);
    for (const p of ["/v/" + job.id, path + "/next?rater=x", path + "/media/m_aaaaaaaaaaaaaaaa"]) {
      assert.equal((await call(p)).status, 403);
    }
    assert.equal((await call("/v/" + job.id, { jwt: panel })).status, 200);
    const next = await (await call(path + "/next?rater=x", { jwt: panel })).json();
    assert.equal(next.pair.id, "p1");
    const vote = { rater: "browser-one", choice: "a", pair_id: "p1" };
    assert.equal((await call(path + "/votes", { method: "POST", body: vote })).status, 403);
    assert.equal((await call(path + "/votes", { jwt: panel, method: "POST", body: vote })).status, 201);
    assert.equal((await call(path + "/votes", { jwt: panel, method: "POST", body: { ...vote, rater: "browser-two" } })).status, 409);
    assert.equal((await call(path + "/pairs", { key, method: "POST", body: { pairs: [{ a: item("x"), b: { type: "image", url: "https://example.org/p.png" } }] } })).status, 400);
    const rotate = await changePath("rotate");
    const changed = await call(rotate, { jwt: keyAdmin, method: "POST" });
    assert.equal(changed.status, 201);
    const replacement = (await changed.text()).match(/<pre>([^<]+)<\/pre>/)[1];
    assert.equal((await call(rotate, { jwt: keyAdmin, method: "POST" })).status, 409);
    assert.equal((await call(path, { key })).status, 401);
    assert.equal((await call(path, { key: replacement })).status, 200);
    assert.equal((await call(await changePath("revoke"), { jwt: keyAdmin, method: "POST" })).status, 200);
    assert.equal((await call(path, { key: replacement })).status, 401);
  } finally { await mf.dispose(); }
});
