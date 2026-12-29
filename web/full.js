// Full Coach Report sections (contract items 7-15). Null sections are skipped. All numbers come
// from the document; nothing is computed here except layout.
import { voteBar, problemLink } from "./events.js";
import { h, mmss } from "./lib.js";

const COL = { T: "var(--us)", O: "var(--them)" };

export function renderFull(doc, { file, overlayUrl } = {}) {
  const us = doc.coached || "T";
  const label = (k) => doc.teams[k].label;
  const out = [];
  const player = file ? overlayPlayer(doc, file, overlayUrl) : null;
  if (player) out.push(player.el);
  else out.push(card("Overlay video", h("div", { class: "hint" }, "Open this report in the tab you uploaded from to watch every rally with player labels and the shuttle path. We don't keep your video.")));

  if (doc.rallies && doc.rallies.length) out.push(timeline(doc, us, player));
  if (doc.players && doc.players.length) out.push(cards(doc), headToHead(doc, label));
  if (doc.heatmaps) out.push(heatmaps(doc));
  if (doc.players && doc.players.some((p) => p.shot_mix)) out.push(shotMix(doc));
  if (doc.targeting) out.push(targeting(doc, label));
  const fullIns = (doc.insights || []).filter((i) => i.tier === "full");
  if (fullIns.length) out.push(card("Patterns from the tracking", fullIns.map((i) => h("article", { class: "insight" },
    h("div", { class: "row" }, i.priority ? h("span", { class: "tag-crit" }, "PRIORITY") : null, conf(i.conf)), h("h2", {}, i.title),
    i.evidence.map((e) => h("div", { class: "ev" }, h("span", { class: `ev-tag ev-${e.kind}` }, e.kind.toUpperCase()), h("span", {}, e.text))),
    voteBar(i.id, "full")))));
  if (doc.plan && doc.plan.length) out.push(plan(doc));
  out.push(stagesCard(doc), h("div", {}, problemLink("full_report")));
  return out;
}

function card(title, ...kids) { return h("section", { class: "card" }, h("h2", {}, title), kids); }

function conf(c) {
  return c ? h("span", { class: `chip ${c.level === "Low" ? "low" : ""}`, title: c.reason }, c.level) : null;
}

// ---- overlay player: the user's own file + boxes and shuttle trail drawn on a canvas
function overlayPlayer(doc, file, overlayUrl) {
  const v = h("video", { controls: true, playsinline: true, preload: "metadata" });
  v.src = URL.createObjectURL(file);
  const cv = h("canvas", { class: "overlay-canvas" });
  const status = h("div", { class: "hint" }, overlayUrl ? "Loading tracks…" : "Tracks unavailable for this report.");
  const wrap = h("div", { class: "overlay-wrap" }, v, cv);
  let data = null, boxes = [];
  if (overlayUrl) fetch(overlayUrl).then((r) => r.json()).then((d) => {
    data = d; status.textContent = "Player labels and shuttle path from the tracking. Tap a rally below to jump to it.";
    boxes = d.players.flatMap((p) => p.f.map((f) => ({ t: f[0], id: p.id, team: p.team, b: f.slice(1) })));
    boxes.sort((a, b) => a.t - b.t);
  }).catch(() => { status.textContent = "Couldn't load tracks (they're kept for 24 hours)."; });
  const W = doc.source.width, H = doc.source.height;
  function draw() {
    const r = v.getBoundingClientRect();
    cv.width = r.width * devicePixelRatio; cv.height = r.height * devicePixelRatio;
    const g = cv.getContext("2d"), sx = cv.width / W, sy = cv.height / H, t = v.currentTime;
    g.clearRect(0, 0, cv.width, cv.height);
    if (data) {
      // nearest box per player within half a sampling step (players are sampled at 5-10 fps)
      const best = {};
      for (const b of boxes) {
        if (b.t < t - 0.15) continue;
        if (b.t > t + 0.15) break;
        const k = b.id + b.team, d = Math.abs(b.t - t);
        if (!best[k] || d < best[k].d) best[k] = { ...b, d };
      }
      const near = Object.values(best);
      g.lineWidth = 2 * devicePixelRatio; g.font = `${12 * devicePixelRatio}px ui-monospace, monospace`;
      for (const b of near) {
        g.strokeStyle = b.team === "T" ? "#6aabf7" : "#eba24e"; g.fillStyle = g.strokeStyle;
        g.strokeRect(b.b[0] * sx, b.b[1] * sy, (b.b[2] - b.b[0]) * sx, (b.b[3] - b.b[1]) * sy);
        g.fillText(b.id, b.b[0] * sx, b.b[1] * sy - 4 * devicePixelRatio);
      }
      const trail = data.shuttle.filter((p) => p[0] <= t && p[0] > t - 0.5);
      g.fillStyle = "#fff";
      trail.forEach((p, i) => { g.globalAlpha = (i + 1) / trail.length; g.beginPath(); g.arc(p[1] * sx, p[2] * sy, 3 * devicePixelRatio, 0, 7); g.fill(); });
      g.globalAlpha = 1;
    }
    requestAnimationFrame(draw);
  }
  requestAnimationFrame(draw);
  return { el: card("Every rally, tracked", wrap, status), seek: (t) => { v.currentTime = t; v.play().catch(() => {}); wrap.scrollIntoView({ behavior: "smooth" }); } };
}

// ---- rally timeline
function timeline(doc, us, player) {
  const rs = doc.rallies;
  const max = Math.max(1, ...rs.map((r) => r.shots || 0));
  const won = rs.filter((r) => r.winner === us).length;
  const rows = rs.map((r) => h("button", { class: `rally ${r.excluded ? "ex" : ""}`, type: "button", title: r.excluded || `${r.shots ?? "?"} shots`,
    onclick: () => player && r.t_start ? player.seek(Math.max(0, r.t_start - 1)) : null },
    h("span", { class: "mono faint" }, `G${r.game}`),
    h("span", { class: "rbar" }, h("i", { style: `width:${r.excluded ? 4 : Math.max(4, 100 * (r.shots || 0) / max)}%;background:${COL[r.winner] || "var(--line-4)"}` })),
    h("span", { class: "mono small" }, r.excluded ? "–" : String(r.shots ?? "?"))));
  return card(`Rally timeline · ${won} of ${rs.length} won`, h("div", { class: "hint" }, "Bar length = shots; colour = who won the point. Tap to watch."), h("div", { class: "rallies" }, rows));
}

// ---- player cards + head to head
function cards(doc) {
  return card("Player cards", h("div", { class: "pcards" }, doc.players.map((p) => h("div", { class: "pcard" },
    h("div", { class: "row" }, h("span", { class: `swatch ${p.team === "O" ? "o" : ""}`, style: `background:${COL[p.team]}` }), h("b", {}, p.id), conf(p.conf)),
    stat("Distance", p.distance_m != null ? `${Math.round(p.distance_m)} m` : "–"),
    stat("Top speed", p.top_speed_kmh != null ? `${p.top_speed_kmh} km/h` : "–"),
    stat("Shots", p.shots ?? "–"),
    stat("Court covered", p.coverage_pct != null ? `${p.coverage_pct}%` : "–")))),
    h("div", { class: "hint" }, "Partners in identical shirts can swap labels between rallies; team totals are reliable."));
}
function stat(k, v) { return h("div", { class: "row small" }, h("span", { class: "muted" }, k), h("span", { class: "push mono" }, v)); }

function headToHead(doc, label) {
  const sum = (team, k) => doc.players.filter((p) => p.team === team).reduce((a, p) => a + (p[k] || 0), 0);
  const rows = [["Shots (tracked rallies)", "shots"], ["Distance, m (tracked rallies)", "distance_m"]].map(([n, k]) =>
    h("tr", {}, h("td", { class: "mono" }, Math.round(sum("T", k))), h("td", { class: "muted small" }, n), h("td", { class: "mono" }, Math.round(sum("O", k)))));
  const pts = (doc.score && doc.score.points) || [];
  rows.unshift(h("tr", {}, h("td", { class: "mono" }, pts.filter((p) => p.winner === "T").length), h("td", { class: "muted small" }, "Points won"),
    h("td", { class: "mono" }, pts.filter((p) => p.winner === "O").length)));
  return card("Head to head", h("table", { class: "h2h" }, h("tr", {}, h("th", {}, label("T")), h("th", {}), h("th", {}, label("O"))), rows));
}

// ---- heatmaps on a court diagram (metres -> SVG), one player at a time
function heatmaps(doc) {
  const hm = doc.heatmaps, ids = [...new Set(hm.positions.map((c) => c.player))].sort();
  const box = h("div", {});
  const sel = h("div", { class: "seg" }, ids.map((id, i) => h("button", { type: "button", class: i ? "" : "on", onclick: (e) => {
    sel.querySelectorAll("button").forEach((b) => b.classList.remove("on")); e.target.classList.add("on"); show(id); } }, id)));
  const S = 30, W = 6.1 * S, Hh = 13.4 * S, P = 10;
  function courtSvg(kids) {
    const L = (x0, y0, x1, y1) => h("svg:line", { x1: P + x0 * S, y1: P + y0 * S, x2: P + x1 * S, y2: P + y1 * S, class: "cl" });
    return h("svg:svg", { viewBox: `0 0 ${W + 2 * P} ${Hh + 2 * P}`, class: "court" },
      h("svg:rect", { x: P, y: P, width: W, height: Hh, class: "cf" }),
      [0.46, 5.64].map((x) => L(x, 0, x, 13.4)), [0.76, 4.72, 8.68, 12.64].map((y) => L(0, y, 6.1, y)),
      L(3.05, 0, 3.05, 4.72), L(3.05, 8.68, 3.05, 13.4), h("svg:line", { x1: P, x2: P + W, y1: P + 6.7 * S, y2: P + 6.7 * S, class: "net" }), kids);
  }
  function show(id) {
    const cells = hm.positions.filter((c) => c.player === id), mx = Math.max(...cells.map((c) => c.w));
    const ends = hm.rally_ends || [];
    box.replaceChildren(courtSvg([
      cells.map((c) => h("svg:rect", { x: P + (c.x - 0.25) * S, y: P + (c.y - 0.25) * S, width: 0.5 * S, height: 0.5 * S, fill: id[0] === "T" ? "#6aabf7" : "#eba24e", "fill-opacity": (0.15 + 0.85 * c.w / mx).toFixed(2) })),
      ends.map((e) => h("svg:circle", { cx: P + e.x * S, cy: P + e.y * S, r: 4, fill: e.winner === "T" ? "#3fcf9a" : "#e5484d" })),
    ]));
  }
  if (ids.length) show(ids[0]);
  return card("Where they played", h("div", { class: "hint" }, "Shaded: where the player stood (far end at the top). Dots: where rallies ended — green won by your team, red lost."), sel, box);
}

function shotMix(doc) {
  const kinds = ["serve", "net", "lift", "overhead", "smash", "drive", "other"];
  return card("Shot mix", h("div", { class: "hint" }, "Coarse types from height, court position and flight time (Low–Medium confidence)."),
    doc.players.filter((p) => p.shot_mix).map((p) => {
      const tot = Object.values(p.shot_mix).reduce((a, b) => a + b, 0) || 1;
      return h("div", { class: "col", style: "gap:4px" }, h("div", { class: "row small" }, h("b", {}, p.id), h("span", { class: "faint" }, `${tot} shots`)),
        h("div", { class: "mix" }, kinds.filter((k) => p.shot_mix[k]).map((k) => h("i", { title: `${k}: ${p.shot_mix[k]}`, class: `k-${k}`, style: `width:${100 * p.shot_mix[k] / tot}%` }, k))));
    }));
}

function targeting(doc, label) {
  const t = doc.targeting;
  return card("Who we hit to", h("div", { class: "row" }, conf(t.conf)),
    h("p", {}, `${label(t.by)} sent ${Math.round(100 * t.share)}% of shots to ${t.target} (even split would be ${Math.round(100 * t.expected)}%), over ${t.n} shots.`),
    h("p", { class: "muted small" }, `Rallies where ${t.target} took most of the shots: lost ${Math.round(100 * t.loss_when_targeted)}%; other rallies: lost ${Math.round(100 * t.loss_otherwise)}%.`));
}

function plan(doc) {
  const name = { train: "TRAIN", tell: "TELL THE PLAYER", next_match: "NEXT MATCH" };
  return card("Next-match plan", doc.plan.map((p) => h("div", { class: "plan-item" },
    h("span", { class: "ev-tag ev-rec" }, name[p.kind] || p.kind.toUpperCase()), h("b", {}, p.title),
    p.say ? h("div", { class: "small" }, `Say: “${p.say}”`) : null,
    p.drill ? h("div", { class: "small muted" }, `Drill: ${p.drill}`) : null,
    h("div", { class: "small faint" }, `Why: ${p.why}`))));
}

function stagesCard(doc) {
  const st = (doc.quality && doc.quality.stages) || {};
  return h("details", { class: "card fold" }, h("summary", {}, "How this report was made"),
    h("div", { class: "col" }, Object.entries(st).map(([k, v]) => h("div", { class: "row small" },
      h("b", { class: "mono" }, k), h("span", { class: `chip ${v.status === "ok" ? "" : "low"}` }, v.status),
      h("span", { class: "muted" }, v.metric || ""), h("span", { class: "push faint mono" }, v.seconds != null ? `${v.seconds}s` : "")))));
}
