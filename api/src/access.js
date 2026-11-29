import { createRemoteJWKSet, jwtVerify } from "jose";

const keySets = new Map();

export async function verifyPerson(token, issuer, audience, keys) {
  const { payload } = await jwtVerify(token, keys, {
    issuer, audience, algorithms: ["RS256"], requiredClaims: ["exp", "sub", "email"],
  });
  if (payload.type !== "app" || typeof payload.sub !== "string" || !payload.sub ||
      typeof payload.email !== "string" || !payload.email) throw new Error("human identity required");
  return payload.sub;
}

export async function person(request, issuer, audience) {
  if (!audience || !/^https:\/\/[a-z0-9-]+\.cloudflareaccess\.com$/.test(issuer || "")) return null;
  const token = request.headers.get("Cf-Access-Jwt-Assertion");
  if (!token) return null;
  if (!keySets.has(issuer)) keySets.set(issuer, createRemoteJWKSet(new URL("/cdn-cgi/access/certs", issuer)));
  try {
    return await verifyPerson(token, issuer, audience, keySets.get(issuer));
  } catch {
    return null;
  }
}
