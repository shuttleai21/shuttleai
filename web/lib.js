// Tiny DOM helper: builds elements without innerHTML, so user-entered text (team names) is never parsed as HTML.
export function h(tag, attrs = {}, ...kids) {
  const el = document.createElementNS(tag.startsWith("svg:") ? "http://www.w3.org/2000/svg" : "http://www.w3.org/1999/xhtml",
    tag.replace("svg:", ""));
  for (const [k, v] of Object.entries(attrs || {})) {
    if (v == null || v === false) continue;
    if (k.startsWith("on")) el.addEventListener(k.slice(2), v);
    else if (k === "class") el.setAttribute("class", v);
    else el.setAttribute(k, v === true ? "" : v);
  }
  for (const kid of kids.flat(Infinity)) {
    if (kid == null || kid === false) continue;
    el.append(kid instanceof Node ? kid : document.createTextNode(String(kid)));
  }
  return el;
}

export const $ = (sel, root = document) => root.querySelector(sel);

export function mmss(t) {
  if (t == null) return "–";
  const s = Math.max(0, Math.round(t));
  const hh = Math.floor(s / 3600), mm = Math.floor((s % 3600) / 60), ss = s % 60;
  return (hh ? `${hh}:${String(mm).padStart(2, "0")}` : `${mm}`) + `:${String(ss).padStart(2, "0")}`;
}

export function mb(bytes) { return `${(bytes / 1048576).toFixed(0)} MB`; }

const apiBase = () => window.SHUTTLEAI.API_URL.replace(/\/$/, "");

// The free API server sleeps when idle; the first request after that can be cut off
// ("Failed to fetch") while it boots (~30-60 s). wake() polls /health until it answers.
let awake = null;
export function wake(onSlow) {
  if (awake) return awake;
  awake = (async () => {
    const until = Date.now() + 120000;
    let slowTold = false;
    for (let i = 0; Date.now() < until; i++) {
      try {
        const ctl = new AbortController();
        const t = setTimeout(() => ctl.abort(), 15000);
        const r = await fetch(apiBase() + "/health", { signal: ctl.signal, cache: "no-store" });
        clearTimeout(t);
        if (r.ok) return true;
      } catch { /* still booting */ }
      if (!slowTold && i >= 0 && onSlow) { slowTold = true; onSlow(); }
      await new Promise((r) => setTimeout(r, Math.min(2000 + i * 1000, 5000)));
    }
    awake = null;
    return false;
  })();
  return awake;
}

export async function api(path, opts = {}) {
  let r;
  try {
    r = await fetch(apiBase() + path, {
      ...opts, headers: { "content-type": "application/json", ...(opts.headers || {}) },
      body: opts.body ? JSON.stringify(opts.body) : undefined,
    });
  } catch (err) {
    awake = null; // next wake() really checks again
    const e = new Error("Couldn't reach the shuttleAI server. Check your connection and press Analyse again.");
    e.status = 0; e.code = "network";
    throw e;
  }
  let data = null;
  try { data = await r.json(); } catch { /* empty body */ }
  if (!r.ok) {
    const e = new Error((data && data.message) || `Request failed (${r.status})`);
    e.status = r.status; e.code = data && data.error;
    throw e;
  }
  return data;
}

// Upload straight to R2 with progress (fetch has no upload progress).
export function putFile(url, file, onProgress) {
  return new Promise((resolve, reject) => {
    const x = new XMLHttpRequest();
    x.open("PUT", url);
    x.upload.onprogress = (e) => e.lengthComputable && onProgress(e.loaded / e.total);
    x.onload = () => (x.status >= 200 && x.status < 300 ? resolve() : reject(new Error(`Upload failed (${x.status})`)));
    x.onerror = () => reject(new Error("Upload failed: network error"));
    x.send(file);
  });
}
