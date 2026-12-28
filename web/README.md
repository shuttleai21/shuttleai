# web — public site (plain HTML/JS, no build step)
Served by Render static site `shuttleai-workspace` straight from this folder (see ../render.yaml).
- `index.html` · `styles.css` (tokens from archive/prototype) · `app.js` (upload → progress) · `teaser.js` (renders the
  contract's teaser document; null sections are skipped) · `lib.js` (DOM helper, no innerHTML) · `config.js` (public settings).
- Local: `python3 -m http.server 5173 -d web`, set `API_URL` in config.js to a local API.
- E2E (mocked API, phone viewport): `node scripts/web_e2e.js <short video.mp4>` (needs Playwright).
