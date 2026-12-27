// JobPilot Cloud Command — Cloudflare Worker backend + static dashboard.
// The Worker verifies the browser's GitHub token (repo write access), fetches
// the encrypted cloud-data bundle, decrypts it with the JOBPILOT_DATA_KEY
// Worker secret, and returns only the sanitized hub-status.json snapshot.
// Credentials and full data never leave the Worker/decrypted bundle.

const JSON_HEADERS = { "Content-Type": "application/json; charset=utf-8" };

function json(data, status = 200, extraHeaders = {}) {
  return new Response(JSON.stringify(data), {
    status,
    headers: { ...JSON_HEADERS, ...extraHeaders },
  });
}

function b64urlToBytes(input) {
  let s = String(input || "").replace(/\s+/g, "").replace(/-/g, "+").replace(/_/g, "/");
  while (s.length % 4) s += "=";
  const bin = atob(s);
  const out = new Uint8Array(bin.length);
  for (let i = 0; i < bin.length; i++) out[i] = bin.charCodeAt(i);
  return out;
}

function hexToBytes(s) {
  const out = new Uint8Array(s.length / 2);
  for (let i = 0; i < out.length; i++) out[i] = parseInt(s.substr(i * 2, 2), 16);
  return out;
}

export async function fernetDecrypt(tokenBytes, keyString) {
  const input = tokenBytes instanceof Uint8Array ? tokenBytes : new Uint8Array(tokenBytes);
  // cryptography.fernet.encrypt() returns a base64url token; older/raw
  // callers may hand us the decoded bytes directly. Current bundles are
  // hex-encoded (avoids GitHub push-protection false positives on the
  // base64 ciphertext); legacy base64 tokens still work (they contain
  // uppercase/padding, so they never look like pure lowercase hex).
  let data;
  if (input[0] === 0x80) {
    data = input;
  } else {
    let text = new TextDecoder().decode(input).replace(/\s+/g, "");
    // Hex bundles: hex-decode back to the base64url token text first, then
    // base64url-decode that to the raw Fernet bytes (both steps needed).
    if (/^[0-9a-f]+$/.test(text) && text.length % 2 === 0) {
      text = new TextDecoder().decode(hexToBytes(text));
    }
    data = b64urlToBytes(text);
  }
  const key = b64urlToBytes(keyString);
  if (key.length !== 32) throw new Error("JOBPILOT_DATA_KEY is not a valid Fernet key");
  if (data.length < 1 + 8 + 16 + 16 + 32) throw new Error("Encrypted bundle is too short");
  if (data[0] !== 0x80) throw new Error("Unsupported Fernet version");
  const hmacOffset = data.length - 32;
  const signingKey = key.slice(0, 16);
  const encKey = key.slice(16, 32);
  const hmacKey = await crypto.subtle.importKey(
    "raw", signingKey, { name: "HMAC", hash: "SHA-256" }, false, ["verify"]
  );
  const signedPart = data.subarray(0, hmacOffset);
  const tag = data.subarray(hmacOffset);
  const valid = await crypto.subtle.verify("HMAC", hmacKey, tag, signedPart);
  if (!valid) throw new Error("Bundle HMAC verification failed — wrong data key or corrupt bundle");
  const iv = data.subarray(9, 25);
  const ciphertext = data.subarray(25, hmacOffset);
  const aesKey = await crypto.subtle.importKey(
    "raw", encKey, { name: "AES-CBC" }, false, ["decrypt"]
  );
  const plain = await crypto.subtle.decrypt({ name: "AES-CBC", iv }, aesKey, ciphertext);
  return new Uint8Array(plain);
}

function u16(d, o) { return d[o] | (d[o + 1] << 8); }
function u32(d, o) {
  return (d[o] | (d[o + 1] << 8) | (d[o + 2] << 16) | (d[o + 3] << 24)) >>> 0;
}

export function parseZipEntries(d) {
  let eocd = -1;
  const min = Math.max(0, d.length - 22 - 65535);
  for (let i = d.length - 22; i >= min; i--) {
    if (d[i] === 0x50 && d[i + 1] === 0x4b && d[i + 2] === 0x05 && d[i + 3] === 0x06) {
      eocd = i;
      break;
    }
  }
  if (eocd < 0) throw new Error("ZIP end-of-central-directory not found");
  const count = u16(d, eocd + 10);
  const cdOffset = u32(d, eocd + 16);
  const entries = new Map();
  let p = cdOffset;
  for (let i = 0; i < count; i++) {
    if (u32(d, p) !== 0x02014b50) throw new Error("Invalid ZIP central directory");
    const method = u16(d, p + 10);
    const compSize = u32(d, p + 20);
    const uncompSize = u32(d, p + 24);
    const nameLen = u16(d, p + 28);
    const extraLen = u16(d, p + 30);
    const commentLen = u16(d, p + 32);
    const localOff = u32(d, p + 42);
    const name = new TextDecoder().decode(d.subarray(p + 46, p + 46 + nameLen));
    entries.set(name, { method, compSize, uncompSize, localOff });
    p += 46 + nameLen + extraLen + commentLen;
  }
  return entries;
}

export async function extractZipEntry(d, e) {
  const o = e.localOff;
  if (u32(d, o) !== 0x04034b50) throw new Error("Invalid ZIP local header");
  const fnLen = u16(d, o + 26);
  const exLen = u16(d, o + 28);
  const start = o + 30 + fnLen + exLen;
  const comp = d.subarray(start, start + e.compSize);
  if (e.method === 0) return comp.slice();
  if (e.method === 8) {
    const stream = new Blob([comp]).stream().pipeThrough(new DecompressionStream("deflate-raw"));
    return new Uint8Array(await new Response(stream).arrayBuffer());
  }
  throw new Error("Unsupported ZIP compression method " + e.method);
}

async function ghFetch(env, path, token, init = {}) {
  const headers = {
    "Accept": "application/vnd.github+json",
    "X-GitHub-Api-Version": "2022-11-28",
    "User-Agent": "jobpilot-cloud-command",
    ...(init.headers || {}),
  };
  if (token) headers["Authorization"] = "Bearer " + token;
  return fetch("https://api.github.com" + path, { ...init, headers });
}

function repoVars(env) {
  return {
    owner: (env.REPO_OWNER || "chelotianempire").trim(),
    repo: (env.REPO_NAME || "jobpilot-ai").trim(),
  };
}

function bearerToken(request) {
  const h = request.headers.get("Authorization") || "";
  return h.startsWith("Bearer ") ? h.slice(7).trim() : "";
}

async function verifyRepoWrite(env, token) {
  if (!token) return { ok: false, status: 401, error: "GitHub token required." };
  const { owner, repo } = repoVars(env);
  const r = await ghFetch(env, `/repos/${owner}/${repo}`, token);
  if (r.status === 401) return { ok: false, status: 401, error: "GitHub rejected the token (401)." };
  if (r.status === 404) return { ok: false, status: 404, error: "Repository not found (404)." };
  if (!r.ok) return { ok: false, status: 502, error: `GitHub repo check failed (${r.status}).` };
  const info = await r.json();
  const perms = info.permissions || {};
  if (!(perms.push || perms.admin || perms.maintain)) {
    return {
      ok: false, status: 403,
      error: "This token cannot write to the repository. Grant Contents = Read/write on this repo.",
    };
  }
  return { ok: true };
}

async function getHubSnapshot(env, token) {
  const { owner, repo } = repoVars(env);
  if (!env.JOBPILOT_DATA_KEY) {
    return json({
      ok: false,
      error: "Worker secret JOBPILOT_DATA_KEY is not configured. Run: npx wrangler secret put JOBPILOT_DATA_KEY",
    }, 500);
  }
  const refRes = await ghFetch(env, `/repos/${owner}/${repo}/git/ref/heads/cloud-data`, token);
  if (refRes.status === 404) {
    return json({ ok: true, sha: "", meta: {}, cloud: null, note: "No cloud-data branch yet." });
  }
  if (!refRes.ok) {
    return json({ ok: false, error: `Could not read cloud-data branch (${refRes.status}).` }, 502);
  }
  const ref = await refRes.json();
  const sha = ref?.object?.sha || "";
  if (!sha) return json({ ok: false, error: "cloud-data branch has no commit." }, 502);

  const cacheKey = new Request(`https://jobpilot-command.internal/cloud/${owner}/${repo}/${sha}`);
  let cache = null;
  try { cache = caches.default; } catch { cache = null; }
  if (cache) {
    try {
      const hit = await cache.match(cacheKey);
      if (hit) return hit;
    } catch { /* cache miss/error -> fetch fresh */ }
  }

  const rawBase = `https://raw.githubusercontent.com/${owner}/${repo}/${sha}`;
  // raw.githubusercontent.com sporadically answers 503 ("Backend.max_conn
  // reached", Varnish) for big files — fall back to the Contents API raw
  // media type, which serves the same bytes through api.github.com.
  async function fetchBundleFile(name) {
    const rawRes = await fetch(`${rawBase}/${name}`);
    if (rawRes.ok) return rawRes;
    try {
      const apiRes = await ghFetch(env, `/repos/${owner}/${repo}/contents/${name}?ref=${sha}`, token,
                                     { headers: { "Accept": "application/vnd.github.raw" } });
      if (apiRes.ok) return apiRes;
    } catch { /* fall through to the original raw error */ }
    return rawRes;
  }
  const [encRes, metaRes] = await Promise.all([
    fetchBundleFile("data.enc"),
    fetchBundleFile("meta.json"),
  ]);
  if (!encRes.ok) {
    return json({ ok: false, error: `Could not download encrypted bundle (${encRes.status}).` }, 502);
  }
  let meta = {};
  if (metaRes.ok) { try { meta = await metaRes.json(); } catch { meta = {}; } }

  let cloud = null;
  let note = "";
  try {
    const plain = await fernetDecrypt(new Uint8Array(await encRes.arrayBuffer()), env.JOBPILOT_DATA_KEY);
    const entries = parseZipEntries(plain);
    if (entries.has("hub-status.json")) {
      const bytes = await extractZipEntry(plain, entries.get("hub-status.json"));
      cloud = JSON.parse(new TextDecoder().decode(bytes));
    } else {
      note = "Waiting for the next cloud run to write hub-status.json.";
    }
  } catch (e) {
    return json({ ok: false, error: `Could not decrypt cloud bundle: ${e.message || e}` }, 500);
  }

  const payload = { ok: true, sha, meta, cloud, note };
  const response = json(payload, 200, { "Cache-Control": "private, max-age=30" });
  if (cache) {
    try {
      const cacheable = json(payload, 200, { "Cache-Control": "public, max-age=86400" });
      await cache.put(cacheKey, cacheable);
    } catch { /* ignore cache write failures */ }
  }
  return response;
}

export default {
  async fetch(request, env) {
    const url = new URL(request.url);
    if (url.pathname === "/api/health") {
      const { owner, repo } = repoVars(env);
      return json({
        ok: true,
        service: "jobpilot-cloud-command",
        repo: `${owner}/${repo}`,
        dataKeyConfigured: !!env.JOBPILOT_DATA_KEY,
      });
    }
    if (url.pathname === "/api/hub") {
      if (request.method !== "GET") return json({ ok: false, error: "Method not allowed" }, 405);
      const token = bearerToken(request);
      const auth = await verifyRepoWrite(env, token);
      if (!auth.ok) return json({ ok: false, error: auth.error }, auth.status);
      try {
        return await getHubSnapshot(env, token);
      } catch (e) {
        return json({ ok: false, error: e.message || String(e) }, 500);
      }
    }
    if (url.pathname === "/api/schedule") {
      // Pause/resume via the Worker secret GITHUB_TOKEN (a classic token
      // with repo+workflow scopes): fine-grained browser tokens 403 on
      // the enable/disable endpoint ("Resource not accessible by
      // personal access token") even with Actions granted, while a
      // workflow-scoped token succeeds. Caller auth = same repo-write
      // verification as /api/hub.
      if (request.method !== "POST") return json({ ok: false, error: "Method not allowed" }, 405);
      const token = bearerToken(request);
      const auth = await verifyRepoWrite(env, token);
      if (!auth.ok) return json({ ok: false, error: auth.error }, auth.status);
      if (!env.GITHUB_TOKEN) {
        return json({ ok: false, error: "Worker secret GITHUB_TOKEN is not configured (npx wrangler secret put GITHUB_TOKEN)." }, 501);
      }
      let body = {};
      try { body = await request.json(); } catch { body = {}; }
      const enabled = body.enabled !== false;
      const { owner, repo } = repoVars(env);
      const verb = enabled ? "enable" : "disable";
      const r = await ghFetch(env, `/repos/${owner}/${repo}/actions/workflows/jobpilot-agent.yml/${verb}`, env.GITHUB_TOKEN, { method: "PUT" });
      if (!r.ok) {
        let msg = "";
        try { msg = (await r.json())?.message || ""; } catch { msg = ""; }
        return json({ ok: false, error: `GitHub enable/disable failed (${r.status}). ${msg}`.trim() }, 502);
      }
      // GitHub's workflow state can lag the PUT by a few seconds — poll
      // briefly (cache-busted) so the hub only reports success once the
      // state actually flipped, instead of the user watching a stale pill.
      let confirmed = false, lastState = "";
      for (let i = 0; i < 6; i++) {
        const w = await ghFetch(env, `/repos/${owner}/${repo}/actions/workflows/jobpilot-agent.yml?ts=${Date.now()}`, env.GITHUB_TOKEN);
        if (w.ok) {
          lastState = (await w.json())?.state || "";
          if ((enabled && lastState === "active") || (!enabled && lastState && lastState !== "active")) { confirmed = true; break; }
        }
        await new Promise((res) => setTimeout(res, 1500));
      }
      return json({ ok: true, enabled, confirmed, state: lastState });
    }
    if (url.pathname.startsWith("/api/")) {
      return json({ ok: false, error: "Not found" }, 404);
    }
    if (env.ASSETS) return env.ASSETS.fetch(request);
    return new Response("Not found", { status: 404 });
  },
};
