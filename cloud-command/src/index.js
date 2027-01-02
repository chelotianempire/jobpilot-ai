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

// Byte-level hex/base64url decoding for the (multi-MB) bundle token.
// The previous string path materialised the 41 MB hex file as a JS
// string (twice over with the whitespace-strip copy) and regex-scanned
// all of it, plus 20M parseInt(substr(...)) calls — on a cache miss
// that intermittently blew the Worker's CPU/memory budget and the edge
// answered a bare 503 ("Hub API failed (503)" in the dashboard).
function _hexVal(c) {
  return c >= 48 && c <= 57 ? c - 48 : c >= 97 && c <= 102 ? c - 87 : c >= 65 && c <= 70 ? c - 55 : -1;
}
function _b64Val(c) {
  return c >= 65 && c <= 90 ? c - 65 : c >= 97 && c <= 122 ? c - 71
    : c >= 48 && c <= 57 ? c + 4 : (c === 43 || c === 45) ? 62 : (c === 47 || c === 95) ? 63 : -1;
}
function _hexTextToBytes(input) {
  const out = new Uint8Array((input.length >> 1) + 1);
  let n = 0, hi = -1;
  for (let i = 0; i < input.length; i++) {
    const c = input[i];
    if (c === 9 || c === 10 || c === 13 || c === 32) continue;
    const v = _hexVal(c);
    if (v < 0) throw new Error("Invalid hex bundle encoding");
    if (hi < 0) hi = v;
    else { out[n++] = (hi << 4) | v; hi = -1; }
  }
  return out.subarray(0, n);
}
function _b64TextToBytes(input) {
  const out = new Uint8Array(((input.length >> 2) + 1) * 3);
  let n = 0, acc = 0, accBits = 0;
  for (let i = 0; i < input.length; i++) {
    const c = input[i];
    if (c === 61) break; // '=' padding
    if (c === 9 || c === 10 || c === 13 || c === 32) continue;
    const v = _b64Val(c);
    if (v < 0) throw new Error("Invalid base64 bundle encoding");
    acc = (acc << 6) | v;
    accBits += 6;
    if (accBits >= 8) {
      accBits -= 8;
      out[n++] = (acc >> accBits) & 0xff;
    }
  }
  return out.subarray(0, n);
}

export async function fernetDecrypt(tokenBytes, keyString) {
  const input = tokenBytes instanceof Uint8Array ? tokenBytes : new Uint8Array(tokenBytes);
  // cryptography.fernet.encrypt() returns a base64url token; older/raw
  // callers may hand us the decoded bytes directly. Current bundles are
  // hex-encoded (avoids GitHub push-protection false positives on the
  // base64 ciphertext); legacy base64 tokens still work (they always
  // start with 'g' from the 0x80 version byte, never a hex char pair).
  let data;
  if (input[0] === 0x80) {
    data = input;
  } else {
    // Hex bundles: first significant bytes are all hex digits (a legacy
    // base64 Fernet token always starts 'g', never a hex char). Scan a
    // bounded prefix only — digit parity/validity is enforced by the
    // byte decoder + HMAC below, and whitespace anywhere is skipped.
    let isHex = input.length >= 64, _sig = 0;
    if (isHex) {
      for (let i = 0; i < input.length && _sig < 64; i++) {
        const c = input[i];
        if (c === 9 || c === 10 || c === 13 || c === 32) continue;
        if (_hexVal(c) < 0) { isHex = false; break; }
        _sig++;
      }
      if (_sig < 64) isHex = false;
    }
    data = _b64TextToBytes(isHex ? _hexTextToBytes(input) : input);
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

function timingSafeEqual(a, b) {
  const ba = new TextEncoder().encode(String(a || ""));
  const bb = new TextEncoder().encode(String(b || ""));
  if (ba.length !== bb.length) return false;
  let diff = 0;
  for (let i = 0; i < ba.length; i++) diff |= ba[i] ^ bb[i];
  return diff === 0;
}

// Caller auth for the hub APIs. The GitHub token lives SERVER-SIDE as the
// GITHUB_TOKEN Worker secret: a browser/device connects once with the hub
// password (HUB_PASSWORD secret), which resolves to that server token — no
// GitHub token ever enters the browser. Legacy browsers still carrying a
// fine-grained GitHub token keep working (verified repo-write as before).
// When no hub password is configured at all, a missing Authorization header
// falls back to the server token (token-free convenience; set HUB_PASSWORD
// to require the password — recommended, the Worker URL is public).
async function resolveHubAuth(request, env) {
  const bearer = bearerToken(request);
  const pw = env.HUB_PASSWORD || "";
  if (pw && bearer && timingSafeEqual(bearer, pw)) {
    if (!env.GITHUB_TOKEN) {
      return { ok: false, status: 501, error: "Worker secret GITHUB_TOKEN is not configured (npx wrangler secret put GITHUB_TOKEN)." };
    }
    return { ok: true, token: env.GITHUB_TOKEN, via: "hub-password" };
  }
  if (bearer) {
    const v = await verifyRepoWrite(env, bearer);
    return v.ok ? { ok: true, token: bearer, via: "browser-token" } : v;
  }
  if (!pw && env.GITHUB_TOKEN) {
    return { ok: true, token: env.GITHUB_TOKEN, via: "server-token" };
  }
  return { ok: false, status: 401, error: "Hub password or GitHub token required." };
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
    let rawRes = await fetch(`${rawBase}/${name}`);
    if (rawRes.status === 503) {
      // Varnish "Backend.max_conn reached" is transient — one retry
      // before falling back to the Contents API below.
      try { rawRes = await fetch(`${rawBase}/${name}`); } catch { /* keep first */ }
    }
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

// Pass-through for one allow-listed GitHub API call made with the resolved
// (server-side) token. Response status/body are forwarded verbatim so the
// dashboard's existing GitHub response handling applies unchanged.
async function ghProxy(env, token, upstreamPath, init = {}) {
  const r = await ghFetch(env, upstreamPath, token, init);
  const text = r.status === 204 ? "" : await r.text();
  return new Response(text, {
    status: r.status,
    headers: { "Content-Type": "application/json; charset=utf-8" },
  });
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
        serverTokenConfigured: !!env.GITHUB_TOKEN,
        hubPasswordConfigured: !!env.HUB_PASSWORD,
      });
    }
    if (url.pathname === "/api/hub") {
      if (request.method !== "GET") return json({ ok: false, error: "Method not allowed" }, 405);
      const auth = await resolveHubAuth(request, env);
      if (!auth.ok) return json({ ok: false, error: auth.error }, auth.status);
      try {
        return await getHubSnapshot(env, auth.token);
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
      const auth = await resolveHubAuth(request, env);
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
    if (url.pathname.startsWith("/api/gh/")) {
      // Allow-listed GitHub proxy (server-side token): workflow state, runs,
      // dispatch, cancel, schedule toggle/variable and the workflow-file
      // read/write the dashboard needs — nothing else is reachable.
      const auth = await resolveHubAuth(request, env);
      if (!auth.ok) return json({ ok: false, error: auth.error }, auth.status);
      const { owner, repo } = repoVars(env);
      const base = `/repos/${owner}/${repo}`;
      const wf = "jobpilot-agent.yml";
      if (request.method === "GET" && url.pathname === "/api/gh/workflow") {
        return ghProxy(env, auth.token, `${base}/actions/workflows/${wf}`);
      }
      if (request.method === "GET" && url.pathname === "/api/gh/runs") {
        let n = parseInt(url.searchParams.get("per_page") || "12", 10);
        if (!Number.isFinite(n) || n < 1) n = 12;
        n = Math.min(n, 100);
        return ghProxy(env, auth.token, `${base}/actions/workflows/${wf}/runs?per_page=${n}`);
      }
      if (request.method === "POST" && url.pathname === "/api/gh/dispatch") {
        let body = {};
        try { body = await request.json(); } catch { body = {}; }
        const mode = ["scan", "report", "repair", "both"].includes(body.mode) ? body.mode : "scan";
        return ghProxy(env, auth.token, `${base}/actions/workflows/${wf}/dispatches`, {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ ref: "main", inputs: { mode } }),
        });
      }
      const cancelM = url.pathname.match(/^\/api\/gh\/runs\/(\d+)\/cancel$/);
      if (request.method === "POST" && cancelM) {
        return ghProxy(env, auth.token, `${base}/actions/runs/${cancelM[1]}/cancel`, { method: "POST" });
      }
      if (request.method === "POST" && url.pathname === "/api/gh/workflow-toggle") {
        let body = {};
        try { body = await request.json(); } catch { body = {}; }
        const verb = body.enabled === false ? "disable" : "enable";
        return ghProxy(env, auth.token, `${base}/actions/workflows/${wf}/${verb}`, { method: "PUT" });
      }
      if (request.method === "POST" && url.pathname === "/api/gh/schedule-var") {
        let body = {};
        try { body = await request.json(); } catch { body = {}; }
        const payload = JSON.stringify({
          name: "JOBPILOT_ACTIONS_SCHEDULE",
          value: body.value === "false" || body.value === false ? "false" : "true",
        });
        const varPath = `${base}/actions/variables/JOBPILOT_ACTIONS_SCHEDULE`;
        let r = await ghFetch(env, varPath, auth.token, { method: "POST", headers: { "Content-Type": "application/json" }, body: payload });
        if (r.status === 422) {
          r = await ghFetch(env, varPath, auth.token, { method: "PATCH", headers: { "Content-Type": "application/json" }, body: payload });
        }
        const text = r.status === 204 ? "" : await r.text();
        return new Response(text, { status: r.status, headers: { "Content-Type": "application/json; charset=utf-8" } });
      }
      if (url.pathname === "/api/gh/workflow-file") {
        const filePath = `${base}/contents/.github/workflows/${wf}`;
        if (request.method === "GET") {
          return ghProxy(env, auth.token, `${filePath}?ref=main`);
        }
        if (request.method === "PUT") {
          let body = {};
          try { body = await request.json(); } catch { body = {}; }
          if (!body.content || !body.sha || !body.message) {
            return json({ ok: false, error: "workflow-file PUT needs message, content and sha." }, 400);
          }
          return ghProxy(env, auth.token, filePath, {
            method: "PUT",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({ message: body.message, content: body.content, sha: body.sha, branch: "main" }),
          });
        }
      }
      return json({ ok: false, error: "Not found" }, 404);
    }
    if (url.pathname.startsWith("/api/")) {
      return json({ ok: false, error: "Not found" }, 404);
    }
    if (env.ASSETS) return env.ASSETS.fetch(request);
    return new Response("Not found", { status: 404 });
  },
};
