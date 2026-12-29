// Renders a teaser document (contract/match_analysis.schema.json v2.0). Sections that are null are skipped,
// never faked. Items: 1 result · 2 lead chart · 3 game-point conversion · 4 runs/collapses · 5 clip · 6 locked · 16 data quality (short).
import { h, mmss } from "./lib.js";
import { voteBar, problemLink } from "./events.js";

export function renderTeaser(doc, { file, unlock } = {}) {
  const us = doc.coached || "T", them = us === "T" ? "O" : "T";
  const name = (k) => doc.teams[k].label;
  const snap = snapshotFacts(doc);
  const clip = (doc.clips || [])[0];
  const out = [];

  // ---- snapshot: everything that matters, above the fold ----
  const watch = clip ? h("button", { class: "btn", type: "button", onclick: () => {
    const d = document.getElementById("clip"); d.open = true; d.scrollIntoView({ behavior: "smooth" });
    const v = d.querySelector("video"); if (v) v.play().catch(() => {});
  } }, `▶ Watch the costliest rally`) : null;
  out.push(h("section", { class: "card snapshot", id: "snapshot" },
    h("div", { class: "row" }, h("span", { class: "eyebrow" }, "Match snapshot"), h("span", { class: "push" }), resultChip(doc, us, them, name)),
    snap.hook ? h("h1", { class: "hook" }, snap.hook.title) : null,
    snap.hook && snap.hookLine ? h("p", { class: "hook-line" }, snap.hookLine) : null,
    h("div", { class: "tiles" }, snap.tiles.map((t) => h("div", { class: `tile ${t.tone || ""}` }, h("b", {}, t.value), h("span", {}, t.label)))),
    snap.spark ? sparkline(doc, us, them) : null,
    h("div", { class: "row actions" }, watch,
      h("button", { class: "btn", type: "button", "data-ev": "download_png", onclick: () => shareSnapshot(doc, snap) }, "⤓ Save image"),
      h("button", { class: "btn", type: "button", "data-ev": "download_pdf", onclick: () => printAll() }, "PDF")),
    (doc.locked || []).length === 0 ? null : h("a", { class: "btn btn-primary btn-lg cta", href: "#unlock", "data-ev": "unlock_click", onclick: (e) => { e.preventDefault();
      const d = document.getElementById("unlock"); d.open = true; d.scrollIntoView({ behavior: "smooth" }); } },
      "Unlock the full report")));

  // ---- details, folded ----
  const ins = (doc.insights || []).filter((i) => i.tier === "teaser");
  if (ins.length) out.push(fold("insights", `What the scoreboard says · ${ins.length}`, true,
    ins.map((i) => h("article", { class: `insight ${i.priority ? "priority" : ""}` },
      h("div", { class: "row" }, i.priority ? h("span", { class: "tag-crit" }, "PRIORITY") : null, confChip(i.conf)),
      h("h2", {}, i.title),
      h("div", { class: "col" }, i.evidence.map((e) => h("div", { class: "ev" },
        h("span", { class: `ev-tag ev-${e.kind}` }, EV[e.kind] || e.kind.toUpperCase()), h("span", {}, e.text)))),
      i.anchors && i.anchors.length ? h("div", { class: "small faint mono" }, "At ", i.anchors.map(mmss).join(" · ")) : null,
      voteBar(i.id, "teaser")))));

  const s = doc.score, m = doc.momentum;
  if (s && s.points && s.points.length) out.push(fold("chart", "Lead after every point", false, inner(leadChart(doc, us, them))));
  if (m) out.push(fold("closing", "Closing out games", false, inner(closing(m, us, them, name))));
  if (m && (m.runs.length || m.lead_collapses.length)) out.push(fold("momentum", "Momentum swings", false,
    m.runs.slice().sort((a, b) => b.length - a.length).slice(0, 4).map((r) => h("div", { class: "row" },
      swatch(r.team), h("b", {}, `${r.length}-point run`),
      h("span", { class: "muted" }, `by ${name(r.team)} in game ${r.game}, from ${r.from_score[r.team]}–${r.from_score[r.team === "T" ? "O" : "T"]}`),
      r.t_start != null ? h("span", { class: "faint mono small" }, mmss(r.t_start)) : null)),
    m.lead_collapses.map((c) => h("div", { class: "row" }, h("span", { class: "tag-crit" }, "LEAD LOST"),
      h("span", {}, `${name(c.team)} led by ${c.peak_lead} in game ${c.game}; ${name(c.team === "T" ? "O" : "T")} won ${c.lost_points} of the next ${c.of_points}.`)))));
  if (clip) {
    const kids = [h("div", { class: "muted" }, `${clip.reason} · ${mmss(clip.t_start)}–${mmss(clip.t_end)} in your video`)];
    if (file) {
      const v = h("video", { controls: true, playsinline: true, preload: "metadata" });
      v.src = `${URL.createObjectURL(file)}#t=${clip.t_start},${clip.t_end}`;
      kids.push(v);
    } else kids.push(h("div", { class: "hint" }, "Open your video at this time to watch it. Clips play here only in the tab you uploaded from; we don't keep your video."));
    out.push(fold("clip", "The rally that cost the most", false, kids));
  }
  out.push(fold("quality", "How sure are we?", false, inner(quality(doc)), problemLink("quality")));
  if (doc.locked && doc.locked.length) {
    out.push(fold("unlock", "Unlock the full report", false,
      h("ul", { class: "locked" }, doc.locked.map((l) => h("li", {}, l.description))),
      unlock ? unlock() : null));
  }
  out.push(h("a", { class: "btn", href: "#/", style: "display:inline-flex;align-items:center;justify-content:center;text-decoration:none" }, "Analyse another match"));
  return out;
}

// Body of a section without its own heading (the fold's summary is the heading).
function inner(section) { return [...section.childNodes].filter((n) => n.tagName !== "H2"); }

function fold(id, title, open, ...kids) {
  return h("details", { class: "card fold", id, open: open || null }, h("summary", {}, title), h("div", { class: "col" }, kids));
}

function resultChip(doc, us, them, name) {
  const s = doc.score;
  if (!s) return null;
  const txt = s.winner ? `${name(s.winner)} won ${gamesWon(s, s.winner)}–${gamesWon(s, s.winner === "T" ? "O" : "T")}` : "Result incomplete";
  return h("span", { class: "result-line" }, txt, " · ",
    h("span", { class: "mono" }, s.games.map((g) => `${g[us]}–${g[them]}`).join(", ")));
}

// The facts the snapshot (and the share image) shows. Only numbers already in the document.
export function snapshotFacts(doc) {
  const us = doc.coached || "T", them = us === "T" ? "O" : "T";
  const name = (k) => doc.teams[k].label;
  const ins = (doc.insights || []).filter((i) => i.tier === "teaser");
  const hook = ins.find((i) => i.priority) || ins[0] || null;
  const hookLine = hook ? (hook.evidence.find((e) => e.kind === "observed") || {}).text : null;
  const m = doc.momentum, tiles = [];
  if (m) {
    const mine = m.game_points.filter((g) => g.team === us);
    if (mine.length) tiles.push({ value: `${mine.filter((g) => g.converted).length}/${mine.length}`, label: "game & match points converted",
      tone: mine.filter((g) => g.converted).length / mine.length < 0.5 ? "bad" : "good" });
    const col = m.lead_collapses.find((c) => c.team === us);
    if (col) tiles.push({ value: `${col.lost_points} of ${col.of_points}`, label: `points lost after leading by ${col.peak_lead}`, tone: "bad" });
    const best = (team) => m.runs.filter((r) => r.team === team).reduce((a, r) => Math.max(a, r.length), 0);
    if (best(us)) tiles.push({ value: `${best(us)}`, label: `best scoring run (${name(us)})`, tone: "good" });
    if (tiles.length < 3 && best(them)) tiles.push({ value: `${best(them)}`, label: `best run conceded`, tone: "bad" });
  }
  return { us, them, hook, hookLine, tiles: tiles.slice(0, 3), spark: !!(doc.score && doc.score.points && doc.score.points.length) };
}

// One sparkline across all games (lead after every point); thin separators between games.
function sparkline(doc, us, them) {
  const pts = doc.score.points, W = 320, H = 54;
  const leads = pts.map((p) => p.score_after[us] - p.score_after[them]);
  const max = Math.max(4, ...leads.map(Math.abs));
  const x = (i) => 2 + (i / Math.max(1, pts.length - 1)) * (W - 4), y = (v) => H / 2 - (v / max) * (H / 2 - 3);
  const d = leads.map((v, i) => `${i ? "L" : "M"}${x(i).toFixed(1)},${y(v).toFixed(1)}`).join(" ");
  const seps = pts.map((p, i) => (i && p.game !== pts[i - 1].game ? h("svg:line", { x1: x(i), x2: x(i), y1: 0, y2: H, class: "sep" }) : null));
  return h("div", { class: "spark" },
    h("svg:svg", { viewBox: `0 0 ${W} ${H}`, role: "img", "aria-label": "Lead after every point across the match" },
      h("svg:line", { x1: 0, x2: W, y1: H / 2, y2: H / 2, class: "axis" }), seps, h("svg:path", { d, class: "us" })),
    h("div", { class: "row small faint" }, h("span", {}, `${doc.teams[us].label} ahead ↑`), h("span", { class: "push" }), h("span", {}, "lead after every point")));
}

function printAll() {
  document.querySelectorAll("details.fold").forEach((d) => { d.dataset.wasOpen = d.open ? "1" : ""; d.open = true; });
  window.print();
  setTimeout(() => document.querySelectorAll("details.fold").forEach((d) => { d.open = !!d.dataset.wasOpen; }), 500);
}

async function shareSnapshot(doc, snap) {
  const { drawSnapshot } = await import("./snapshot.js");
  const blob = await drawSnapshot(doc, snap);
  const file = new File([blob], "shuttleai-snapshot.png", { type: "image/png" });
  if (navigator.canShare && navigator.canShare({ files: [file] })) {
    try { await navigator.share({ files: [file], title: "Match snapshot · shuttleAI" }); return; } catch { /* cancelled: fall back */ }
  }
  const a = h("a", { href: URL.createObjectURL(blob), download: "shuttleai-snapshot.png" });
  document.body.append(a); a.click(); a.remove();
}

const EV = { observed: "● OBSERVED", inferred: "◐ INFERRED", interpretation: "INTERPRETATION", rec: "DO THIS" };

function gamesWon(s, k) { return s.games.filter((g) => g.winner === k).length; }

function swatch(k) { return h("span", { class: `swatch ${k === "O" ? "o" : ""}`, style: `background:var(--${k === "T" ? "us" : "them"})` }); }

function confChip(c) {
  if (!c) return null;
  const lv = c.level;
  return h("span", { class: `chip ${lv === "Low" ? "low" : ""}`, title: c.reason, "aria-label": `Confidence ${lv}. ${c.reason}` },
    h("span", { class: "bars", "aria-hidden": "true" },
      h("i", { style: "height:5px" }), h("i", { class: lv === "Low" ? "off" : "", style: "height:8px" }), h("i", { class: lv === "High" ? "" : "off", style: "height:11px" })),
    lv);
}

function coverageNotes(doc) {
  const c = doc.coverage;
  if (!c || !c.notes || !c.notes.length) return null;
  return h("div", { class: "col" }, c.notes.map((n) => h("div", { class: "note" }, n)));
}

// Lead (our points minus theirs) after every point, one small chart per game. Game points are dots: green converted, red missed.
function leadChart(doc, us, them) {
  const pts = doc.score.points;
  const games = [...new Set(pts.map((p) => p.game))];
  const W = 300, H = 90, pad = 4;
  const charts = games.map((g) => {
    const gp = pts.filter((p) => p.game === g);
    const leads = gp.map((p) => p.score_after[us] - p.score_after[them]);
    const max = Math.max(4, ...leads.map(Math.abs));
    const x = (i) => pad + (i / Math.max(1, gp.length - 1)) * (W - 2 * pad);
    const y = (v) => H / 2 - (v / max) * (H / 2 - pad);
    const path = leads.map((v, i) => `${i ? "L" : "M"}${x(i).toFixed(1)},${y(v).toFixed(1)}`).join(" ");
    const marks = (doc.momentum ? doc.momentum.game_points : []).filter((m) => m.game === g).map((m) => {
      const i = gp.findIndex((p) => p.score_after.T === m.at_score.T && p.score_after.O === m.at_score.O);
      if (i < 0) return null;
      const good = (m.team === us) === m.converted;
      return h("svg:circle", { cx: x(i), cy: y(leads[i]), r: 3.5, class: good ? "gp-won" : "gp-lost" });
    });
    const fin = gp[gp.length - 1].score_after;
    return h("div", { class: "col", style: "gap:2px" },
      h("div", { class: "row small" }, h("b", {}, `Game ${g}`), h("span", { class: "mono muted" }, `${fin[us]}–${fin[them]}`)),
      h("svg:svg", { viewBox: `0 0 ${W} ${H}`, role: "img", "aria-label": `Game ${g} lead after each point` },
        h("svg:line", { x1: 0, x2: W, y1: H / 2, y2: H / 2, class: "axis" }),
        h("svg:path", { d: path, class: "us" }), marks));
  });
  return h("section", { class: "card chart" }, h("h2", {}, "Lead after every point"),
    h("div", { class: "hint" }, "Above the line: your team ahead. Dots: game points (green = went your way, red = didn't)."),
    charts);
}

function closing(m, us, them, name) {
  const mine = m.game_points.filter((g) => g.team === us), theirs = m.game_points.filter((g) => g.team === them);
  const conv = (a) => a.filter((g) => g.converted).length;
  return h("section", { class: "card" }, h("h2", {}, "Closing out games"),
    h("div", { class: "grid2" },
      h("div", { class: "stat" }, h("b", {}, `${conv(mine)} / ${mine.length}`), h("span", { class: "muted small" }, `game & match points converted by ${name(us)}`)),
      h("div", { class: "stat" }, h("b", {}, `${theirs.length - conv(theirs)} / ${theirs.length}`), h("span", { class: "muted small" }, `opponent game points saved by ${name(us)}`))));
}

function quality(doc) {
  const q = doc.quality || {};
  const recon = (doc.score && doc.score.reconciliation) || [];
  const agree = recon.filter((r) => r.agree).length;
  return h("section", { class: "card" }, h("h2", {}, "How sure are we?"),
    h("div", { class: "row" }, confChip(q.clarity), h("span", { class: "muted small" }, q.clarity ? q.clarity.reason : "")),
    recon.length ? h("div", { class: "small muted" }, `Scores rebuilt point by point match the final score in ${agree} of ${recon.length} games.`) : null,
    h("div", { class: "small faint" }, "Everything in this preview comes from the on-screen scoreboard. Player and shuttle tracking are in the full report."));
}
