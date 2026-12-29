// Admin dashboard: usage funnel, timings, failures, quality, insight votes, cost, feedback inbox, export.
// The token lives in this tab's memory only. All data comes from GET /admin/stats (R2 files + live counters).
import { h } from "./lib.js";

const app = document.getElementById("app");
const base = window.SHUTTLEAI.API_URL.replace(/\/$/, "");
const st = { token: "", days: 7, data: null, purpose: "", tab: "overview" };

async function call(path, opts = {}) {
  const r = await fetch(base + path, { ...opts, headers: { authorization: `Bearer ${st.token}`, "content-type": "application/json", ...(opts.headers || {}) } });
  if (r.status === 404) throw new Error("Wrong admin token (or ADMIN_TOKEN isn't set in Render).");
  if (!r.ok) throw new Error(`Request failed (${r.status})`);
  return r.json();
}

function login(msg) {
  const inp = h("input", { type: "password", placeholder: "Admin token", "aria-label": "Admin token", autocomplete: "off" });
  const go = h("button", { class: "btn btn-primary", type: "button" }, "Open");
  const err = h("div", { class: msg ? "err" : "hidden" }, msg || "");
  go.onclick = () => { st.token = inp.value.trim(); load(); };
  inp.onkeydown = (e) => { if (e.key === "Enter") go.click(); }; // braces: returning false would cancel every keystroke
  app.replaceChildren(h("section", { class: "card col" }, h("h1", {}, "Admin"), h("div", { class: "row" }, inp, go), err));
}

async function load() {
  app.replaceChildren(h("div", { class: "hint" }, "Loading…"));
  try { st.data = await call(`/admin/stats?days=${st.days}`); render(); }
  catch (e) { login(e.message); }
}

const n = (x) => (x == null ? "–" : typeof x === "number" ? x.toLocaleString() : x);
const pct = (a, b) => (b ? `${Math.round((100 * a) / b)}%` : "–");
const card = (title, ...kids) => h("section", { class: "card" }, h("h2", {}, title), ...kids);
const table = (head, rows) => h("table", {}, h("tr", {}, head.map((x) => h("th", { class: /^#|n$|s$|%|ms|\$/.test(x) ? "num" : "" }, x))),
  rows.map((r) => h("tr", {}, r.map((c, i) => h("td", { class: i && typeof c !== "object" ? "num" : "" }, c ?? "–")))));
const kv = (obj) => table(["", ""], Object.entries(obj || {}).map(([k, v]) => [k, typeof v === "object" && v ? JSON.stringify(v) : n(v)]));

function render() {
  const d = st.data, s = d.summary;
  const daySel = h("select", { "aria-label": "Period" }, [7, 30, 90].map((x) => h("option", { value: x, selected: x === st.days || null }, `Last ${x} days`)));
  daySel.onchange = () => { st.days = +daySel.value; load(); };
  const tabs = ["overview", "jobs", "inbox", "export"].map((t) => h("button", { class: st.tab === t ? "on" : "", type: "button",
    onclick: () => { st.tab = t; render(); } }, t === "inbox" ? `Inbox (${s.feedback.new} new)` : t[0].toUpperCase() + t.slice(1)));
  const head = h("div", { class: "row" }, h("h1", { style: "margin:0" }, "Usage"), h("span", { class: "push" }), h("div", { class: "seg" }, tabs), daySel,
    h("button", { class: "btn", type: "button", onclick: load }, "Refresh"));
  const r = d.retention;
  const banner = r && r.warn ? h("div", { class: "warn" },
    `Data from ${r.oldest} (${r.age_days} days old) moves to the archive on ${r.moves_to_archive_on}, and is deleted 90 days after that. `,
    h("a", { href: "#", onclick: (e) => { e.preventDefault(); st.tab = "export"; render(); } }, "Export it now")) : null;
  const privacy = s.feedback.privacy_requests ? h("div", { class: "warn" }, `${s.feedback.privacy_requests} open data-deletion / privacy request(s) in the Inbox.`) : null;
  const body = { overview, jobs, inbox, export: exportTab }[st.tab](d, s);
  app.replaceChildren(head, banner, privacy, ...body);
}

function overview(d, s) {
  const f = s.funnel, top = Math.max(1, ...f.map((x) => x.n));
  const tot = (k) => s.daily.reduce((a, x) => a + (x[k] || 0), 0);
  const tiles = [["Visits", tot("visit")], ["Unique visitors / day (sum)", tot("visitors")], ["Uploads", tot("created")],
    ["Teasers", tot("teaser_ready")], ["Unlocks", tot("unlocked")], ["Full reports", tot("full_ready")], ["Feedback", tot("feedback")]];
  const t = s.timings;
  const votes = Object.entries(s.votes).sort((a, b) => (b[1].up + b[1].down) - (a[1].up + a[1].down));
  return [
    h("div", { class: "tiles" }, tiles.map(([l, v]) => h("div", { class: "tile" }, h("b", {}, n(v)), h("span", {}, l)))),
    card("Funnel", table(["Step", "#", "of previous", "of visits", ""], f.map((x, i) => [x.label, n(x.n),
      i ? pct(x.n, f[i - 1].n) : "", pct(x.n, f[0].n), h("div", { class: "funnel-bar", style: `width:${Math.round((100 * x.n) / top)}%` })]))),
    h("div", { class: "grid" },
      card("Daily", table(["Day", "visits", "uniq", "uploads", "teasers", "unlocks", "full", "fb"],
        s.daily.map((x) => [x.day, x.visit, x.visitors, x.created, x.teaser_ready, x.unlocked, x.full_ready, x.feedback]))),
      card("Timings (median)", table(["", "value"], [
        ["Server wake-up (cold start)", t.cold_start_ms != null ? `${n(t.cold_start_ms)} ms` : "–"],
        ["Upload", t.upload_s != null ? `${t.upload_s} s · ${t.upload_mbps} Mbps` : "–"],
        ["Teaser: queue / run", `${n(t.teaser_queue_s)} s / ${n(t.teaser_exec_s)} s`],
        ["Full report: queue / run", `${n(t.full_queue_s)} s / ${n(t.full_exec_s)} s`]]),
        h("h3", { class: "small" }, "API response time by route (Render, average)"),
        table(["Route", "ms"], Object.entries(t.api_ms_by_route).sort().map(([k, v]) => [k, n(v)]))),
      card("Failures", Object.keys(s.failures).length ? kv(s.failures) : h("div", { class: "hint" }, "None in this period.")),
      card("Quality", h("div", { class: "small muted" }, "Sections hidden by a quality gate (full report)"), kv(s.quality.sections_hidden),
        h("div", { class: "small muted" }, `Scoreboard missed the last point(s) and the user's final filled it: ${s.quality.user_finals_needed.scoreboard_missed_end} of ${s.quality.user_finals_needed.jobs_with_finals} jobs with finals entered`),
        s.quality.full_coverage.length ? h("div", { class: "small muted" }, "Full-report coverage: " + s.quality.full_coverage.join(" · ")) : null),
      card("Cost (USD)", kv({ "Teasers (CPU)": s.cost.teaser_usd ?? "set CPU_RATE_PER_S", "Full reports (GPU)": s.cost.full_usd,
        "Per full report (median)": s.cost.per_full_usd, "Coupons redeemed": s.cost.coupons_redeemed })),
      card("Inputs", kv({ "Video length (min, median)": s.inputs.video_min, "File size (MB, median)": s.inputs.size_mb,
        "Resolution (height → jobs)": s.inputs.heights, "Tapped a player": s.inputs.tap_given, "Entered finals": s.inputs.finals_given,
        "Devices (visits)": s.devices })),
      card("Engagement (jobs)", kv(s.engagement))),
    card("Insight feedback 👍 / 👎", votes.length ? table(["Insight", "👍", "👎", "Comments"], votes.map(([k, v]) =>
      [k, v.up, v.down, v.comments.length ? h("div", { class: "small" }, v.comments.slice(-5).map((c) => h("div", {}, `“${c}”`))) : ""]))
      : h("div", { class: "hint" }, "No votes yet.")),
  ];
}

function jobs(d) {
  return [card(`Recent jobs (${d.jobs.length})`, table(["Created", "Steps", "Teaser run", "Full run", "Coverage", ""], d.jobs.map((j) => {
    const pre = h("pre", { class: "hidden" }, JSON.stringify(j, null, 1));
    const steps = Object.keys(j.first || {}).filter((k) => !/^(fold_open|teaser_scroll|insight_vote|overlay_play|timeline_click)$/.test(k)).join(" → ");
    return [(j.first && j.first.created || "").slice(0, 16).replace("T", " "), h("div", { class: "small" }, steps, pre),
      j.teaser && j.teaser.exec_s != null ? `${j.teaser.exec_s} s` : (j.teaser && j.teaser.failure) || "–",
      j.full && j.full.exec_s != null ? `${j.full.exec_s} s` : (j.full && j.full.failure) || "–",
      (j.full && j.full.coverage) || "–",
      h("button", { class: "btn", type: "button", onclick: () => pre.classList.toggle("hidden") }, "JSON")];
  })))];
}

function inbox(d) {
  const purposes = ["", "analysis_wrong", "feature_request", "payment", "complaint", "privacy", "other"];
  const sel = h("select", { "aria-label": "Filter by purpose" }, purposes.map((p) => h("option", { value: p, selected: p === st.purpose || null }, p || "All purposes")));
  sel.onchange = () => { st.purpose = sel.value; render(); };
  const items = d.feedback.filter((f) => !st.purpose || f.purpose === st.purpose)
    .sort((a, b) => (b.purpose === "privacy" && b.status !== "closed") - (a.purpose === "privacy" && a.status !== "closed"));
  return [card("Feedback inbox", h("div", { class: "row" }, sel),
    items.length ? items.map((f) => {
      const set = async (status) => { await call(`/admin/feedback/${f.day}/${f.id}`, { method: "POST", body: JSON.stringify({ status }) }); f.status = status; render(); };
      return h("article", { class: "card" },
        h("div", { class: "row" }, h("span", { class: `pill ${f.purpose === "privacy" ? "privacy" : ""}` }, f.purpose),
          h("span", { class: `pill ${f.status}` }, f.status), h("span", { class: "faint small mono" }, f.at.slice(0, 16).replace("T", " ")),
          f.job_id ? h("span", { class: "faint small mono" }, `job ${f.job_id}${f.section ? " · " + f.section : ""}`) : null),
        h("div", {}, f.message),
        f.email ? h("div", { class: "small" }, "Reply to: ", h("a", { href: `mailto:${f.email}?subject=shuttleAI%20feedback` }, f.email)) : h("div", { class: "faint small" }, "No reply email"),
        h("div", { class: "row" }, ["new", "replied", "closed"].map((s) => h("button", { class: "btn", type: "button", disabled: f.status === s || null, onclick: () => set(s) }, s))));
    }) : h("div", { class: "hint" }, "Nothing here."))];
}

function exportTab() {
  const dl = (name, text, type) => { const a = h("a", { href: URL.createObjectURL(new Blob([text], { type })), download: name }); document.body.append(a); a.click(); a.remove(); };
  const run = async (archive, csv) => {
    const data = await call(`/admin/export?days=${archive ? 180 : 90}&archive=${archive ? 1 : 0}`);
    const tag = `${archive ? "archive" : "live"}-${new Date().toISOString().slice(0, 10)}`;
    if (!csv) return dl(`shuttleai-analytics-${tag}.json`, JSON.stringify(data, null, 1), "application/json");
    const flat = data.jobs.map((j) => flatten(j));
    const cols = [...new Set(flat.flatMap(Object.keys))].sort();
    const esc = (v) => (v == null ? "" : /[",\n]/.test(String(v)) ? `"${String(v).replace(/"/g, '""')}"` : String(v));
    dl(`shuttleai-jobs-${tag}.csv`, [cols.join(","), ...flat.map((r) => cols.map((c) => esc(r[c])).join(","))].join("\n"), "text/csv");
  };
  return [card("Export",
    h("p", { class: "muted small" }, "Live data covers the last 90 days. After 90 days files move to the archive, which is deleted 90 days later."),
    h("div", { class: "row" },
      h("button", { class: "btn", type: "button", onclick: () => run(false, false) }, "Live: JSON (everything)"),
      h("button", { class: "btn", type: "button", onclick: () => run(false, true) }, "Live: jobs CSV"),
      h("button", { class: "btn", type: "button", onclick: () => run(true, false) }, "Archive: JSON"),
      h("button", { class: "btn", type: "button", onclick: () => run(true, true) }, "Archive: jobs CSV")))];
}

function flatten(o, p = "", out = {}) {
  for (const [k, v] of Object.entries(o)) {
    const key = p ? `${p}.${k}` : k;
    if (v && typeof v === "object" && !Array.isArray(v)) flatten(v, key, out);
    else out[key] = Array.isArray(v) ? JSON.stringify(v) : v;
  }
  return out;
}

login();
