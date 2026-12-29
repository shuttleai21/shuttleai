import { h, $, api, putFile, mb, mmss, wake } from "./lib.js";
import { renderTeaser } from "./teaser.js";
import { renderFull } from "./full.js";
import { Progress, resetProgress } from "./progress.js";
import { track, trackOnce, setJob, installReportTracking, observeLocked } from "./events.js";
import { feedbackPage } from "./feedback.js";

const app = $("#app");
// The chosen file stays in this tab's memory only, so the teaser clip can play from it. Never stored.
const session = { file: null, jobs: {} };

const FORMATS = {
  "21": { label: "21 points, 3 games", points_per_game: 21, cap: 30, games_to_win: 2 },
  "15": { label: "15 points, 3 games (cap 17)", points_per_game: 15, cap: 17, games_to_win: 2 },
  "11": { label: "11 points, 5 games (cap 15)", points_per_game: 11, cap: 15, games_to_win: 3 },
};

function route() {
  const m = location.hash.match(/^#\/job\/([\w-]+)/);
  if (m) return jobPage(m[1]);
  setJob(null);
  if (location.hash.startsWith("#/feedback")) return feedbackPage(app, new URLSearchParams(location.hash.split("?")[1] || ""), mountTurnstile);
  uploadPage();
}
window.addEventListener("hashchange", route);
track("visit", { mobile: matchMedia("(pointer:coarse)").matches, w: innerWidth, page: location.hash.split("?")[0] || "#/" });
route();

// ---------------- upload ----------------

function uploadPage() {
  wake(); // start booting a sleeping API server while the user picks a file
  const st = { file: null, discipline: "doubles", format: "21", ourRow: null, finals: {}, consent: false, token: null, duration: 0, tap: null };
  app.replaceChildren();

  const err = h("div", { class: "err hidden", role: "alert" });
  const fileInput = h("input", { type: "file", accept: "video/*", class: "hidden", onchange: (e) => pick(e.target.files[0]) });
  const fileInfo = h("div", { class: "hint" }, "MP4 or MOV from a phone or camera, up to 2 GB.");
  const drop = h("label", { class: "drop", tabindex: "0" },
    h("div", {}, h("b", {}, "Choose match video"), " or drop it here"), fileInfo, fileInput);
  drop.addEventListener("dragover", (e) => { e.preventDefault(); drop.classList.add("over"); });
  drop.addEventListener("dragleave", () => drop.classList.remove("over"));
  drop.addEventListener("drop", (e) => { e.preventDefault(); drop.classList.remove("over"); pick(e.dataTransfer.files[0]); });

  const canvas = h("canvas", { width: 640, height: 360 });
  const rowSeg = seg([["top", "Top row"], ["bottom", "Bottom row"]], null, (v) => { st.ourRow = v; validate(); });
  const framePick = h("div", { class: "col hidden" },
    h("div", { class: "label" }, "WHICH SCOREBOARD ROW IS YOUR TEAM?"),
    h("div", { class: "frame-pick" }, canvas),
    h("div", { class: "row" }, rowSeg.el, h("button", { class: "btn", type: "button", onclick: () => grabFrame(true) }, "Show another frame")),
    h("div", { class: "hint" }, "Then tap one of your players in the picture — it tells the full report which shirts are yours."),
    h("div", { class: "hint" }, "We read the score from the on-screen scoreboard. No scoreboard? The free preview can't run on this video yet."));
  canvas.addEventListener("click", (e) => {
    const r = canvas.getBoundingClientRect();
    const x = (e.clientX - r.left) * (canvas.width / r.width), y = (e.clientY - r.top) * (canvas.height / r.height);
    st.tap = { t: probe ? probe.currentTime : 0, x, y };
    trackOnce("tap_set");
    drawFrame();
    const g = canvas.getContext("2d");
    g.strokeStyle = "#6aabf7"; g.lineWidth = Math.max(3, canvas.width / 300);
    g.beginPath(); g.arc(x, y, canvas.width / 40, 0, 7); g.stroke();
  });

  const fmtSelect = h("select", { onchange: (e) => { st.format = e.target.value; buildFinals(); } },
    Object.entries(FORMATS).map(([k, f]) => h("option", { value: k }, f.label)));
  const ours = h("input", { type: "text", maxlength: 30, value: "Our team", "aria-label": "Your team's name" });
  const theirs = h("input", { type: "text", maxlength: 30, value: "Opponent", "aria-label": "Opponent's name" });
  const finalsBox = h("div", { class: "col" });

  function buildFinals() {
    const n = FORMATS[st.format].games_to_win * 2 - 1;
    st.finals = {};
    finalsBox.replaceChildren(
      h("div", { class: "label" }, "FINAL SCORE (OPTIONAL)"),
      h("div", { class: "hint" }, "Only if the video cuts off or the scoreboard disappears before the end. Leave blank otherwise."),
      h("div", { class: "row" }, Array.from({ length: n }, (_, i) => {
        const g = i + 1;
        const a = h("input", { type: "number", min: 0, max: 40, placeholder: "us", "aria-label": `Game ${g} our score` });
        const b = h("input", { type: "number", min: 0, max: 40, placeholder: "them", "aria-label": `Game ${g} their score` });
        const upd = () => {
          if (a.value !== "" && b.value !== "") { st.finals[g] = { ours: +a.value, theirs: +b.value }; trackOnce("finals_entered"); }
          else delete st.finals[g];
        };
        a.oninput = b.oninput = upd;
        return h("span", { class: "row", style: "gap:4px;margin-right:10px" }, h("span", { class: "label" }, `G${g}`), a, "–", b);
      })));
  }
  buildFinals();

  const consent = h("input", { type: "checkbox", onchange: (e) => { st.consent = e.target.checked; validate(); } });
  const turnstileBox = h("div", {});
  const go = h("button", { class: "btn btn-primary btn-lg", disabled: true, onclick: submit }, "Analyse match");

  app.append(
    h("section", { class: "hero" },
      h("h1", {}, "Upload a badminton match. See where it was won and lost."),
      h("p", {}, "Free preview: result, momentum swings, how often you closed out game points, and the rally that cost the most. The full report adds every rally, player movement and a next-match plan.")),
    h("section", { class: "card" }, h("h2", {}, "1 · Your video"), drop,
      h("div", { class: "note" },
        h("b", {}, "Video on YouTube? "),
        "If it's your channel: YouTube Studio → Content → ⋮ → Download, then upload it here. ",
        "A tournament stream: ask the organiser for the original file (you need their permission anyway).")),
    h("section", { class: "card" }, h("h2", {}, "2 · Match details"),
      h("div", { class: "row" }, seg([["doubles", "Doubles"], ["singles", "Singles"]], "doubles", (v) => { st.discipline = v; }).el, fmtSelect),
      h("div", { class: "grid2" },
        h("label", { class: "col" }, h("span", { class: "label" }, "YOUR TEAM"), ours),
        h("label", { class: "col" }, h("span", { class: "label" }, "OPPONENT"), theirs)),
      h("div", { class: "hint" }, "Use labels like “Blue pair”, not players' full names."),
      framePick, finalsBox),
    h("section", { class: "card" },
      h("label", { class: "check" }, consent,
        h("span", {}, "I own this video or have the owner's permission, and the players (or their parents/guardians, for under-18s) have agreed to it being analysed.")),
      turnstileBox, err, go));

  mountTurnstile(turnstileBox, (tok) => { st.token = tok; validate(); });

  function validate() {
    const needToken = !!window.SHUTTLEAI.TURNSTILE_SITE_KEY;
    go.disabled = !(st.file && st.ourRow && st.consent && (!needToken || st.token));
  }

  function pick(file) {
    err.classList.add("hidden");
    if (!file) return;
    if (!file.type.startsWith("video/")) return showErr("That isn't a video file.");
    if (file.size > 2048 * 1048576) return showErr("That file is over 2 GB. Trim it or export at 720p.");
    st.file = file;
    track("file_chosen", { size_mb: Math.round(file.size / 1e6) });
    fileInfo.textContent = `${file.name} · ${mb(file.size)}`;
    grabFrame(false);
    validate();
  }

  // Show a frame from the user's own file so they can see the scoreboard. Runs locally; nothing is uploaded yet.
  let probe = null;
  function grabFrame(another) {
    if (!probe) {
      probe = h("video", { muted: true, playsinline: true, preload: "auto" });
      probe.src = URL.createObjectURL(st.file);
      probe.addEventListener("loadedmetadata", () => {
        st.duration = probe.duration;
        st.height = probe.videoHeight;
        fileInfo.textContent = `${st.file.name} · ${mb(st.file.size)} · ${mmss(probe.duration)}`;
        if (probe.duration < 60) showErr("This video is under a minute. Upload a full match for a useful analysis.");
        probe.currentTime = probe.duration * 0.33;
      });
      probe.addEventListener("seeked", () => {
        canvas.width = probe.videoWidth || 640;
        canvas.height = probe.videoHeight || 360;
        st.tap = null; // a new frame needs a new tap
        drawFrame();
        framePick.classList.remove("hidden");
      });
      probe.addEventListener("error", () => {
        framePick.classList.remove("hidden");
        canvas.getContext("2d").fillText("Preview not supported in this browser; the analysis still works.", 20, 40);
      });
    } else if (another && probe.duration) {
      probe.currentTime = probe.duration * (0.1 + Math.random() * 0.8);
    }
  }

  function drawFrame() {
    if (probe && probe.readyState >= 2) canvas.getContext("2d").drawImage(probe, 0, 0, canvas.width, canvas.height);
  }

  function showErr(msg) { err.textContent = msg; err.classList.remove("hidden"); }

  async function submit() {
    go.disabled = true;
    err.classList.add("hidden");
    resetProgress();
    // Expected analysis time: ~3.5 s of worker time per minute of video, plus start-up.
    const prog = new Progress({ estRunS: Math.max(60, (st.duration || 1800) * 0.055 + 25) });
    go.replaceWith(prog.el);
    prog.el.scrollIntoView({ behavior: "smooth", block: "center" }); // on phones the button sits below the fold
    try {
      prog.set("connect");
      track("analyse_clicked");
      const tWake = performance.now();
      if (!(await wake())) {
        throw Object.assign(new Error("The shuttleAI server isn't responding right now. Please try again in a minute."), { code: "network" });
      }
      const job = await api("/jobs", { method: "POST", body: {
        filename: st.file.name, size_bytes: st.file.size, content_type: st.file.type || "video/mp4",
        consent: true, turnstile_token: st.token } });
      track("cold_start", { ms: Math.round(performance.now() - tWake) }, job.job_id);
      prog.set("upload", 0);
      const tUp = performance.now();
      try {
        await putFile(job.upload_url, st.file, (p) => prog.set("upload", p));
      } catch (e) {
        track("upload_failed", { after_s: Math.round((performance.now() - tUp) / 1000), size_mb: Math.round(st.file.size / 1e6) }, job.job_id);
        throw e;
      }
      const upS = (performance.now() - tUp) / 1000;
      track("upload_done", { upload_s: Math.round(upS), mbps: Math.round(st.file.size * 8 / 1e6 / Math.max(upS, 0.1) * 10) / 10,
        size_mb: Math.round(st.file.size / 1e6), duration_min: Math.round((st.duration || 0) / 6) / 10, height: st.height || null }, job.job_id);
      const f = FORMATS[st.format];
      await api(`/jobs/${job.job_id}/start`, { method: "POST", body: {
        format: { discipline: st.discipline, points_per_game: f.points_per_game, cap: f.cap, games_to_win: f.games_to_win },
        ours: { label: ours.value.trim() || "Our team", colour: "" },
        theirs: { label: theirs.value.trim() || "Opponent", colour: "" },
        our_row: st.ourRow,
        our_tap: st.tap ? { t: Math.round(st.tap.t * 100) / 100, x: Math.round(st.tap.x), y: Math.round(st.tap.y) } : null,
        user_finals: Object.keys(st.finals).length ? st.finals : null } });
      prog.set("queued");
      prog.stop();
      session.file = st.file;
      session.jobs[job.job_id] = true;
      location.hash = `#/job/${job.job_id}`;
    } catch (e) {
      prog.stop();
      resetProgress();
      uploadPage();
      const box = $(".err");
      box.textContent = e.message;
      box.classList.remove("hidden");
    }
  }
}

function seg(options, initial, onChange) {
  const btns = options.map(([v, label]) => h("button", { type: "button", class: v === initial ? "on" : "", "aria-pressed": String(v === initial),
    onclick: () => { btns.forEach((b) => { b.classList.remove("on"); b.setAttribute("aria-pressed", "false"); });
      btn(v).classList.add("on"); btn(v).setAttribute("aria-pressed", "true"); onChange(v); } }, label));
  const btn = (v) => btns[options.findIndex((o) => o[0] === v)];
  return { el: h("div", { class: "seg", role: "group" }, btns) };
}

function mountTurnstile(box, onToken) {
  const key = window.SHUTTLEAI.TURNSTILE_SITE_KEY;
  if (!key) return;
  const tryRender = () => {
    if (!window.turnstile) return setTimeout(tryRender, 200);
    window.turnstile.render(box, { sitekey: key, theme: "dark", callback: onToken, "expired-callback": () => onToken(null) });
  };
  tryRender();
}

// ---------------- job ----------------

async function jobPage(id) {
  app.replaceChildren();
  const prog = new Progress();
  if (!prog.state.step) prog.set("queued"); // opened from a link: upload already done
  const note = h("div", { class: "hint" }, "Results stay at this link for 72 hours.");
  const card = h("section", { class: "card" }, h("h2", {}, "Analysing your match"), prog.el, note);
  app.append(card);
  let delay = 3000;
  for (;;) {
    let job;
    try {
      job = await api(`/jobs/${id}`);
      delay = 3000;
    } catch (e) {
      if (e.status === 404) { prog.stop(); return fail({ message: e.message }, card); }
      await sleep(delay = Math.min(delay * 1.5, 15000));
      continue;
    }
    if (job.status === "queued") prog.set("queued");
    if (job.status === "running") prog.set("running");
    if (job.status === "teaser_ready") {
      prog.finish();
      if (prog.state.started) await sleep(600); // let the bar visibly reach 100%
      showTeaser(id, job);
      return;
    }
    if (job.status === "failed") { prog.stop(); resetProgress(); return fail(job.error, card); }
    if (job.status === "awaiting_upload") { prog.stop(); resetProgress(); return fail({ message: "This upload never finished. Please start again." }, card); }
    await sleep(3000);
  }
}

function showFull(id, job) {
  const doc = job.full_report;
  setJob(id); installReportTracking(); track("full_view");
  const overlayUrl = `${window.SHUTTLEAI.API_URL.replace(/\/$/, "")}/jobs/${id}/overlay`;
  app.replaceChildren(...renderTeaser(doc, { file: session.file, jobId: id }).slice(0, 1),
    h("div", { class: "eyebrow" }, "Full Coach Report"),
    ...renderFull(doc, { file: session.file, overlayUrl: doc.overlay ? overlayUrl : null }),
    ...renderTeaser(doc, { file: session.file, jobId: id }).slice(1));
  window.scrollTo(0, 0);
}

function showTeaser(id, job) {
  if (job.full_status === "ready" && job.full_report) return showFull(id, job);
  const unlockBox = h("div", { class: "col" });
  setJob(id); installReportTracking(); track("teaser_view");
  app.replaceChildren(...renderTeaser(job.report, { file: session.file, jobId: id, unlock: () => unlockBox }));
  window.scrollTo(0, 0);
  observeLocked();
  renderUnlock(id, job, unlockBox);
}

// Coupon unlock (testers). Razorpay replaces the form later; the full-run flow behind it stays the same.
function renderUnlock(id, job, box) {
  if (job.full_status === "queued" || job.full_status === "running") return followFull(id, box);
  if (job.full_status === "ready") {
    box.replaceChildren(h("div", { class: "note" }, "Full report ready."));
    return;
  }
  const input = h("input", { type: "text", placeholder: "Coupon code", "aria-label": "Coupon code", autocomplete: "off", maxlength: 40 });
  const msg = h("div", { class: "hint" }, job.full_error ? job.full_error.message : "Have a tester coupon? Enter it to unlock the full report. Payments open soon.");
  const btn = h("button", { class: "btn btn-primary", type: "button" }, "Unlock");
  btn.onclick = async () => {
    if (!input.value.trim()) return;
    btn.disabled = true;
    try {
      await api(`/jobs/${id}/unlock`, { method: "POST", body: { coupon: input.value.trim() } });
      followFull(id, box);
    } catch (e) {
      msg.textContent = e.message;
      msg.className = "err";
      btn.disabled = false;
    }
  };
  input.onkeydown = (e) => { if (e.key === "Enter") btn.click(); }; // braces: returning false would cancel every keystroke
  box.replaceChildren(h("div", { class: "coupon" }, input, btn), msg);
}

async function followFull(id, box) {
  const started = Date.now();
  const line = h("div", { class: "hint" }, "Full analysis started…");
  box.replaceChildren(h("div", { class: "bar" }, h("i", { style: "width:100%;opacity:.35" })), line);
  for (;;) {
    let job;
    try { job = await api(`/jobs/${id}`); } catch { await sleep(5000); continue; }
    const t = mmss((Date.now() - started) / 1000);
    if (job.full_status === "queued") line.textContent = `Waiting for a GPU worker · ${t}`;
    else if (job.full_status === "running") line.textContent = `Tracking players and shuttle · ${t}`;
    else if (job.full_status === "ready") return showFull(id, job);
    else return renderUnlock(id, job, box); // unavailable / failed: show why, coupon was refunded
    await sleep(4000);
  }
}

function fail(error, card) {
  card.replaceChildren(h("h2", {}, "We couldn't analyse this video"),
    h("div", { class: "err" }, (error && error.message) || "Something went wrong."),
    h("a", { class: "btn btn-primary", href: "#/", style: "display:inline-flex;align-items:center;justify-content:center;text-decoration:none" }, "Try another video"));
}

const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
