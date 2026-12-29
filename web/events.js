// Usage events to our own API (no cookies, no third parties, nothing that identifies a person).
// Sent as text/plain with keepalive: no CORS preflight, and it survives the page closing.
import { h } from "./lib.js";

let jobId = null;
const once = new Set();

export function setJob(id) { jobId = id; }

export function track(type, data = null, job = jobId) {
  try {
    const url = window.SHUTTLEAI.API_URL.replace(/\/$/, "") + "/events";
    fetch(url, { method: "POST", keepalive: true, headers: { "content-type": "text/plain" },
      body: JSON.stringify({ type, job_id: job || undefined, data }) }).catch(() => {});
  } catch { /* analytics never breaks the page */ }
}

// Fire a type at most once per page load (per job when one is set).
export function trackOnce(type, data = null) {
  const k = `${type}:${jobId || ""}`;
  if (once.has(k)) return;
  once.add(k);
  track(type, data);
}

// 👍 / 👎 under an insight; 👎 offers an optional "what was wrong?" box.
export function voteBar(insightId, stage = "teaser") {
  const status = h("span", { class: "faint small" });
  const box = h("div", { class: "vote-why hidden" });
  const send = (vote, comment) => track("insight_vote", { insight: insightId, vote, comment: comment || undefined, stage });
  const up = h("button", { class: "vote", type: "button", "aria-label": "Useful", title: "Useful" }, "👍");
  const down = h("button", { class: "vote", type: "button", "aria-label": "Not useful or wrong", title: "Not useful / wrong" }, "👎");
  const done = (txt) => { up.disabled = down.disabled = true; status.textContent = txt; };
  up.onclick = () => { send("up"); done("Thanks!"); };
  down.onclick = () => {
    done("Thanks. What was wrong? (optional)");
    const ta = h("textarea", { rows: 2, maxlength: 300, placeholder: "e.g. this happened in game 2, not game 1" });
    const ok = h("button", { class: "btn", type: "button" }, "Send");
    let sent = false;
    ok.onclick = () => { sent = true; send("down", ta.value.trim()); box.replaceChildren(h("span", { class: "faint small" }, "Sent. Thank you.")); };
    box.replaceChildren(ta, ok);
    box.classList.remove("hidden");
    // a 👎 without a comment still counts if they never press Send
    setTimeout(() => { if (!sent) send("down", ta.value.trim()); sent = true; }, 30000);
  };
  return h("div", { class: "votes" }, h("span", { class: "faint small" }, "Useful?"), up, down, status, box);
}

export function problemLink(section) {
  const q = new URLSearchParams({ purpose: "analysis_wrong", ...(jobId ? { job: jobId } : {}), ...(section ? { section } : {}) });
  return h("a", { class: "small", href: `#/feedback?${q}`, onclick: () => track("feedback_link", { section }) },
    "Something wrong with this analysis?");
}

// Report page: fold opens, overlay plays, timeline clicks, scroll depth, the locked list being seen.
let installed = false;
export function installReportTracking() {
  if (installed) return;
  installed = true;
  document.addEventListener("toggle", (e) => {
    const d = e.target;
    if (d.matches && d.matches("details.fold") && d.open && jobId) track("fold_open", { name: d.id });
  }, true);
  document.addEventListener("play", (e) => {
    if (e.target.closest && e.target.closest(".overlay-wrap") && jobId) track("overlay_play", { at: Math.round(e.target.currentTime) });
  }, true);
  document.addEventListener("click", (e) => {
    const t = e.target.closest && e.target.closest("[data-ev], .rally");
    if (!t || !jobId) return;
    if (t.classList.contains("rally")) track("timeline_click");
    else track(t.dataset.ev);
  });
  let maxPct = 0, sentPct = 0;
  window.addEventListener("scroll", () => {
    if (!jobId) return;
    const pct = Math.min(100, Math.round(100 * (scrollY + innerHeight) / document.documentElement.scrollHeight));
    maxPct = Math.max(maxPct, pct);
    const step = Math.floor(maxPct / 25) * 25;
    if (step > sentPct) { sentPct = step; track("teaser_scroll", { pct: step }); }
  }, { passive: true });
}

export function observeLocked() {
  const el = document.getElementById("unlock");
  if (!el || !("IntersectionObserver" in window)) return;
  const io = new IntersectionObserver((es) => { if (es.some((x) => x.isIntersecting)) { trackOnce("locked_seen"); io.disconnect(); } });
  io.observe(el);
}
