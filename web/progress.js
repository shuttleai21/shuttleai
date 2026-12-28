// One cumulative progress tracker for the whole journey: connect -> upload -> queue -> read -> build.
// The bar only moves forward. While a step has no real progress signal (server waking, worker queue,
// analysis), it creeps toward that step's ceiling so the page never looks frozen, and the current
// step shows a live elapsed timer plus a plain-language note when a step runs long.
import { h, mmss } from "./lib.js";

export const STEPS = [
  { k: "connect", label: "Connecting to the server", from: 0, to: 6, slowAfter: 8,
    slow: "The server is waking up (free tier). This can take up to a minute, only on the first upload." },
  { k: "upload", label: "Uploading your video", from: 6, to: 45 },
  { k: "queued", label: "Waiting for an analysis worker", from: 45, to: 52, slowAfter: 45,
    slow: "Workers are busy or starting up. Your video is safe and in the queue." },
  { k: "running", label: "Reading the scoreboard point by point", from: 52, to: 94, slowAfter: 240,
    slow: "Long match or slow worker: still reading. You can leave this tab open." },
  { k: "build", label: "Building your preview", from: 94, to: 100 },
];

export class Progress {
  constructor({ estRunS = null } = {}) {
    this.state = loadState();
    if (estRunS) { this.state.estRunS = estRunS; saveState(this.state); }
    this.estRunS = this.state.estRunS || 150;
    this.bar = h("i");
    this.pct = h("b", { class: "mono" }, "0%");
    this.clock = h("span", { class: "mono faint small" });
    this.items = STEPS.map((s) => {
      const time = h("span", { class: "mono faint small push" });
      const li = h("li", { "data-k": s.k }, h("span", {}, s.label), time);
      return { s, li, time };
    });
    this.note = h("div", { class: "hint", "aria-live": "polite" });
    this.el = h("div", { class: "col progress" },
      h("div", { class: "row" }, this.pct, h("span", { class: "muted small" }, "overall"), h("span", { class: "push" }), this.clock),
      h("div", { class: "bar", role: "progressbar", "aria-valuemin": 0, "aria-valuemax": 100 }, this.bar),
      h("ol", { class: "steps" }, this.items.map((i) => i.li)), this.note);
    this.timer = setInterval(() => this.render(), 500);
    this.render();
  }

  // Enter step k (never moves backwards). `frac` = real progress within the step, if known.
  set(k, frac = null) {
    const idx = STEPS.findIndex((s) => s.k === k);
    const cur = STEPS.findIndex((s) => s.k === this.state.step);
    if (idx < cur) return;
    if (idx > cur) {
      const now = Date.now();
      for (let i = Math.max(cur, 0); i < idx; i++) this.state.done[STEPS[i].k] = this.state.done[STEPS[i].k] || now;
      this.state.step = k;
      this.state.since = now;
      this.state.started = this.state.started || now;
    }
    if (frac != null) this.state.frac = Math.max(0, Math.min(1, frac));
    else if (idx > cur) this.state.frac = null;
    saveState(this.state);
    this.render();
  }

  finish() { this.set("build", 1); clearInterval(this.timer); clearState(); }
  stop() { clearInterval(this.timer); }

  value() {
    const s = STEPS.find((x) => x.k === this.state.step) || STEPS[0];
    const elapsed = (Date.now() - (this.state.since || Date.now())) / 1000;
    let f = this.state.frac;
    if (f == null) {
      // No real signal: ease toward 90% of the step over its expected duration, never reaching the end.
      const tau = s.k === "running" ? this.estRunS : s.k === "queued" ? 30 : 10;
      f = 0.9 * (1 - Math.exp(-elapsed / tau));
    }
    const v = s.from + (s.to - s.from) * f;
    this.state.max = Math.max(this.state.max || 0, v); // monotonic
    return this.state.max;
  }

  render() {
    const v = this.value();
    this.bar.style.width = `${v.toFixed(1)}%`;
    this.bar.parentElement && this.bar.parentElement.setAttribute("aria-valuenow", Math.round(v));
    this.pct.textContent = `${Math.round(v)}%`;
    const now = Date.now();
    this.clock.textContent = this.state.started ? `${mmss((now - this.state.started) / 1000)} elapsed` : "";
    const cur = STEPS.findIndex((s) => s.k === this.state.step);
    this.items.forEach(({ s, li, time }, i) => {
      li.className = i < cur ? "done" : i === cur ? "now" : "";
      if (i < cur && this.state.done[s.k]) time.textContent = "✓";
      else if (i === cur && this.state.since) time.textContent = mmss((now - this.state.since) / 1000);
      else time.textContent = "";
    });
    const s = STEPS[cur];
    const el = this.state.since ? (now - this.state.since) / 1000 : 0;
    this.note.textContent = s && s.slow && el > s.slowAfter ? s.slow : "";
  }
}

// Survives the hash change from the upload page to the job page (same tab only).
const KEY = "shuttleai.progress";
function loadState() {
  try { return JSON.parse(sessionStorage.getItem(KEY)) || fresh(); } catch { return fresh(); }
}
function saveState(s) { try { sessionStorage.setItem(KEY, JSON.stringify(s)); } catch { /* private mode */ } }
function clearState() { try { sessionStorage.removeItem(KEY); } catch { /* ignore */ } }
function fresh() { return { estRunS: null, step: null, since: null, started: null, frac: null, done: {}, max: 0 }; }
export function resetProgress() { clearState(); }
