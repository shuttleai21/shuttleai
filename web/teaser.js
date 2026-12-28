// Renders a teaser document (contract/match_analysis.schema.json v2.0). Sections that are null are skipped,
// never faked. Items: 1 result · 2 lead chart · 3 game-point conversion · 4 runs/collapses · 5 clip · 6 locked · 16 data quality (short).
import { h, mmss } from "./lib.js";

export function renderTeaser(doc, { file } = {}) {
  const T = doc.teams.T, O = doc.teams.O, us = doc.coached || "T", them = us === "T" ? "O" : "T";
  const name = (k) => doc.teams[k].label;
  const out = [];

  // 1 · result
  const s = doc.score;
  if (s) {
    const won = s.winner === us, verdict = s.winner ? `${name(s.winner)} won ${gamesWon(s, s.winner)}–${gamesWon(s, s.winner === "T" ? "O" : "T")}` : "Result incomplete";
    out.push(h("section", { class: "card result" },
      h("div", { class: "eyebrow" }, "Result"),
      h("div", { class: "who" }, verdict),
      h("div", { class: "games" }, s.games.map((g) => h("span", { class: `game ${g.winner === us ? "won" : g.winner ? "lost" : ""}` },
        `G${g.game} ${g[us]}–${g[them]}`))),
      h("div", { class: "row small muted" }, swatch(us), name(us), h("span", { class: "faint" }, "vs"), swatch(them), name(them),
        won ? null : null),
      coverageNotes(doc)));
  }

  // insights (teaser tier) with evidence
  const ins = (doc.insights || []).filter((i) => i.tier === "teaser");
  if (ins.length) {
    out.push(h("section", { class: "col" }, h("div", { class: "eyebrow" }, "What the scoreboard says"),
      ins.map((i) => h("article", { class: `card insight ${i.priority ? "priority" : ""}` },
        h("div", { class: "row" }, i.priority ? h("span", { class: "tag-crit" }, "PRIORITY") : null, confChip(i.conf)),
        h("h2", {}, i.title),
        h("div", { class: "col" }, i.evidence.map((e) => h("div", { class: "ev" },
          h("span", { class: `ev-tag ev-${e.kind}` }, EV[e.kind] || e.kind.toUpperCase()), h("span", {}, e.text)))),
        i.anchors && i.anchors.length ? h("div", { class: "small faint mono" }, "At ", i.anchors.map(mmss).join(" · ")) : null))));
  }

  // 2 · lead chart, 3 · game-point conversion
  if (s && s.points && s.points.length) out.push(leadChart(doc, us, them));
  const m = doc.momentum;
  if (m) out.push(closing(m, us, them, name));

  // 4 · runs and collapses
  if (m && (m.runs.length || m.lead_collapses.length)) {
    out.push(h("section", { class: "card" }, h("h2", {}, "Momentum swings"),
      h("div", { class: "col" },
        m.runs.slice().sort((a, b) => b.length - a.length).slice(0, 4).map((r) => h("div", { class: "row" },
          swatch(r.team), h("b", {}, `${r.length}-point run`), h("span", { class: "muted" }, `by ${name(r.team)} in game ${r.game}, from ${r.from_score[r.team]}–${r.from_score[r.team === "T" ? "O" : "T"]}`),
          r.t_start != null ? h("span", { class: "faint mono small" }, mmss(r.t_start)) : null)),
        m.lead_collapses.map((c) => h("div", { class: "row" }, h("span", { class: "tag-crit" }, "LEAD LOST"),
          h("span", {}, `${name(c.team)} led by ${c.peak_lead} in game ${c.game}; ${name(c.team === "T" ? "O" : "T")} won ${c.lost_points} of the next ${c.of_points}.`))))));
  }

  // 5 · the clip that cost the most
  const clip = (doc.clips || [])[0];
  if (clip) {
    const block = h("section", { class: "card" }, h("h2", {}, "The rally that cost the most"),
      h("div", { class: "muted" }, `${clip.reason} · ${mmss(clip.t_start)}–${mmss(clip.t_end)} in your video`));
    if (file) {
      const v = h("video", { controls: true, playsinline: true, preload: "metadata" });
      v.src = `${URL.createObjectURL(file)}#t=${clip.t_start},${clip.t_end}`;
      block.append(v);
    } else {
      block.append(h("div", { class: "hint" }, "Open your video at this time to watch it. (Clips play here only in the tab you uploaded from; we don't keep your video.)"));
    }
    out.push(block);
  }

  // 16 (short) · data quality
  out.push(quality(doc));

  // 6 · locked
  if (doc.locked && doc.locked.length) {
    out.push(h("section", { class: "card locked" }, h("h2", {}, "In the full report"),
      h("ul", {}, doc.locked.map((l) => h("li", {}, l.description))),
      h("button", { class: "btn btn-primary btn-lg", disabled: true }, "Unlock full report · coming soon"),
      h("div", { class: "hint" }, "The full report needs player and shuttle tracking on a GPU; it opens with payments shortly.")));
  }
  out.push(h("a", { class: "btn", href: "#/", style: "display:inline-flex;align-items:center;justify-content:center;text-decoration:none" }, "Analyse another match"));
  return out;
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
