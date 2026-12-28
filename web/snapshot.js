// Share image (1080x1350 PNG) drawn on a canvas from the report's own numbers. No video frames, no names
// beyond the team labels the uploader typed.
export async function drawSnapshot(doc, snap) {
  const W = 1080, H = 1350, P = 80;
  const c = document.createElement("canvas");
  c.width = W; c.height = H;
  const g = c.getContext("2d");
  const css = (v) => getComputedStyle(document.documentElement).getPropertyValue(v).trim() || "#fff";
  const C = { bg: "#0f1113", card: "#171a1d", line: "#2a2f35", fg: "#e8eaed", muted: "#9aa3ad", faint: "#6b7580",
    us: css("--us"), bad: "#f08a8d", good: "#3fcf9a" };
  const sans = "system-ui, -apple-system, 'Segoe UI', sans-serif", mono = "ui-monospace, Menlo, monospace";
  await document.fonts?.ready;

  g.fillStyle = C.bg; g.fillRect(0, 0, W, H);
  g.fillStyle = C.fg; g.font = `600 40px ${mono}`; g.fillText("shuttle", P, 120);
  const w = g.measureText("shuttle").width;
  g.fillStyle = C.us; g.fillText("AI", P + w, 120);
  g.fillStyle = C.faint; g.font = `500 26px ${mono}`; g.fillText("MATCH SNAPSHOT", P, 175);

  const us = snap.us, them = snap.them, s = doc.score;
  let y = 250;
  if (s) {
    const winner = s.winner ? `${doc.teams[s.winner].label} won ${count(s, s.winner)}–${count(s, s.winner === "T" ? "O" : "T")}` : "Result incomplete";
    g.fillStyle = C.fg; g.font = `600 48px ${sans}`; y = wrap(g, winner, P, y, W - 2 * P, 58);
    g.fillStyle = C.muted; g.font = `500 34px ${mono}`;
    g.fillText(s.games.map((x) => `${x[us]}–${x[them]}`).join("   "), P, y + 10); y += 80;
  }
  if (snap.hook) {
    g.fillStyle = C.fg; g.font = `700 64px ${sans}`; y = wrap(g, snap.hook.title, P, y + 20, W - 2 * P, 76);
    if (snap.hookLine) { g.fillStyle = C.muted; g.font = `400 32px ${sans}`; y = wrap(g, snap.hookLine, P, y + 10, W - 2 * P, 44); }
  }
  // tiles
  y += 40;
  const n = Math.max(1, snap.tiles.length), gap = 24, tw = (W - 2 * P - gap * (n - 1)) / n, th = 210;
  snap.tiles.forEach((t, i) => {
    const x = P + i * (tw + gap);
    round(g, x, y, tw, th, 18, C.card, C.line);
    g.fillStyle = t.tone === "bad" ? C.bad : t.tone === "good" ? C.good : C.fg;
    g.font = `700 64px ${mono}`; g.fillText(t.value, x + 24, y + 88);
    g.fillStyle = C.muted; g.font = `400 26px ${sans}`; wrap(g, t.label, x + 24, y + 130, tw - 48, 32);
  });
  y += th + 50;
  // sparkline
  if (s && s.points && s.points.length) {
    const pts = s.points, leads = pts.map((p) => p.score_after[us] - p.score_after[them]);
    const max = Math.max(4, ...leads.map(Math.abs)), sh = 200, sw = W - 2 * P;
    const X = (i) => P + (i / Math.max(1, pts.length - 1)) * sw, Y = (v) => y + sh / 2 - (v / max) * (sh / 2 - 8);
    g.strokeStyle = C.line; g.lineWidth = 2; g.beginPath(); g.moveTo(P, y + sh / 2); g.lineTo(P + sw, y + sh / 2); g.stroke();
    pts.forEach((p, i) => { if (i && p.game !== pts[i - 1].game) { g.beginPath(); g.moveTo(X(i), y); g.lineTo(X(i), y + sh); g.stroke(); } });
    g.strokeStyle = C.us; g.lineWidth = 5; g.lineJoin = "round"; g.beginPath();
    leads.forEach((v, i) => (i ? g.lineTo(X(i), Y(v)) : g.moveTo(X(i), Y(v)))); g.stroke();
    g.fillStyle = C.faint; g.font = `400 24px ${sans}`;
    g.fillText(`Lead after every point · ${doc.teams[us].label} ahead above the line`, P, y + sh + 40);
  }
  g.fillStyle = C.faint; g.font = `400 24px ${sans}`;
  g.fillText("Read from the on-screen scoreboard · shuttleAI", P, H - 60);
  return new Promise((ok) => c.toBlob(ok, "image/png"));
}

function count(s, k) { return s.games.filter((g) => g.winner === k).length; }

function wrap(g, text, x, y, maxW, lh) {
  const words = String(text).split(/\s+/);
  let line = "";
  for (const w of words) {
    const t = line ? `${line} ${w}` : w;
    if (g.measureText(t).width > maxW && line) { g.fillText(line, x, y); y += lh; line = w; } else line = t;
  }
  if (line) { g.fillText(line, x, y); y += lh; }
  return y;
}

function round(g, x, y, w, h, r, fill, stroke) {
  g.beginPath(); g.moveTo(x + r, y); g.arcTo(x + w, y, x + w, y + h, r); g.arcTo(x + w, y + h, x, y + h, r);
  g.arcTo(x, y + h, x, y, r); g.arcTo(x, y, x + w, y, r); g.closePath();
  g.fillStyle = fill; g.fill(); g.strokeStyle = stroke; g.lineWidth = 2; g.stroke();
}
