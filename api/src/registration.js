import { DurableObject } from "cloudflare:workers";

// Route credentials to one of 256 shards. Unknown keys cannot allocate arbitrary objects.
export const directory = (env, shard) => env.KEY_DIRECTORY.get(env.KEY_DIRECTORY.idFromName(shard));
export const keyPattern = /^unrs_([0-9a-f]{2})_[0-9a-f]{64}$/;

export class KeyDirectory extends DurableObject {
  constructor(ctx, env) {
    super(ctx, env);
    this.sql = ctx.storage.sql;
    this.sql.exec("CREATE TABLE IF NOT EXISTS credentials (owner TEXT PRIMARY KEY, digest TEXT UNIQUE NOT NULL)");
  }
  current(owner) {
    return this.sql.exec("SELECT digest FROM credentials WHERE owner = ?", owner).toArray()[0]?.digest || "";
  }
  lookup(digest) {
    return this.sql.exec("SELECT owner FROM credentials WHERE digest = ?", digest).toArray()[0]?.owner || null;
  }
  change(owner, expected, digest) {
    // No await between comparison and write. A retried or stale form cannot replace a newer key.
    if (this.current(owner) !== expected) return false;
    if (digest) this.sql.exec("INSERT INTO credentials VALUES (?, ?) ON CONFLICT(owner) DO UPDATE SET digest=excluded.digest", owner, digest);
    else this.sql.exec("DELETE FROM credentials WHERE owner = ?", owner);
    return true;
  }
}

function page(body, status = 200) {
  return new Response('<!doctype html><html lang="en"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>Unroll API key</title><main><h1>Unroll API key</h1>' + body + '</main></html>', {
    status, headers: { "Content-Type": "text/html; charset=utf-8", "Cache-Control": "no-store",
      "Content-Security-Policy": "default-src 'none'; form-action 'self'; frame-ancestors 'none'; base-uri 'none'" },
  });
}

export async function manageKey(request, env, owner, digestOf) {
  const url = new URL(request.url);
  const shard = owner.slice(-2);
  const registry = directory(env, shard);
  if (request.method === "GET" || request.method === "HEAD") {
    const current = await registry.current(owner);
    const form = (action, label) => '<form method="post" action="/account?action=' + action + '&amp;version=' + current + '"><button>' + label + '</button></form>';
    return page(current ? '<p>Replacing or revoking your key immediately disables it. Your existing jobs stay with this account.</p>' +
      form("rotate", "Replace current key") + form("revoke", "Revoke current key") : form("create", "Create API key"));
  }
  if (request.method !== "POST") return page("<p>Use GET or POST.</p>", 405);
  if (request.headers.get("Origin") !== url.origin) return page("<p>Open the key page on this site.</p>", 403);
  const action = url.searchParams.get("action");
  const expected = url.searchParams.get("version");
  if (!["create","rotate","revoke"].includes(action) || expected === null ||
      (action === "create" ? expected !== "" : !/^[a-f0-9]{64}$/.test(expected))) return page("<p>Invalid key action.</p>", 400);
  const random = crypto.getRandomValues(new Uint8Array(32));
  const key = "unrs_" + shard + "_" + Array.from(random, x => x.toString(16).padStart(2, "0")).join("");
  const digest = action === "revoke" ? "" : await digestOf(key);
  if (!await registry.change(owner, expected, digest)) return page('<p>Your key changed. <a href="/account">Reload the account page</a>.</p>', 409);
  return page(digest ? '<p>Copy this key now and set it as <code>UNROLL_API_KEY</code>. It is shown once.</p><pre>' + key + '</pre>' :
    '<p>Key revoked.</p>', digest ? 201 : 200);
}
