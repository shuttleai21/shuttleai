// E2E: serve web/, mock the API + R2, walk upload -> progress -> teaser on a phone viewport.
const { chromium, devices } = require('playwright');
const http = require('http'), fs = require('fs'), path = require('path');
const ROOT = path.resolve(__dirname, '..'), WEB = path.join(ROOT, 'web'), OUT = path.join(ROOT, 'eval', 'web_e2e');
fs.mkdirSync(OUT, { recursive: true });
const REPORT = JSON.parse(fs.readFileSync(path.join(ROOT, 'eval', 'fixtures', 'u11_teaser.json')));
// FULL=1: the coupon unlocks a finished full report (fixture: 60 s of game 1, times relative to the clip)
const FULL = process.env.FULL === '1';
// SLEEPY=1: the API drops every connection for its first 8 s, like a free Render server waking up
// (the browser reports "Failed to fetch"). The site must wait it out, not show an error.
const SLEEPY = !!process.env.SLEEPY; const SLEEP_MS = 1000 * (Number(process.env.SLEEPY) > 1 ? Number(process.env.SLEEPY) : 8);
const FULL_DOC = FULL ? JSON.parse(fs.readFileSync(path.join(ROOT, 'eval', 'fixtures', 'u11_full_380.json'))) : null;
const OVERLAY = FULL ? fs.readFileSync(path.join(ROOT, 'eval', 'fixtures', 'u11_overlay_380.json')) : null;
// Serve with the production Content-Security-Policy from render.yaml so the test catches CSP breakage.
const CSP = (fs.readFileSync(path.join(ROOT, 'render.yaml'), 'utf8').match(/Content-Security-Policy\n\s*value: "([^"]+)"/) || [])[1];
if (!CSP) throw new Error('CSP not found in render.yaml');
const types = { '.html': 'text/html', '.js': 'text/javascript', '.css': 'text/css' };
const srv = http.createServer((q, r) => { const f = path.join(WEB, q.url.split('?')[0] === '/' ? 'index.html' : q.url.split('?')[0]);
  fs.readFile(f, (e, d) => { if (e) { r.writeHead(404); return r.end(); } r.writeHead(200, { 'content-type': types[path.extname(f)] || 'application/octet-stream', 'content-security-policy': CSP.replace("connect-src 'self'", "connect-src 'self' https://r2.test") }); r.end(d); }); });
(async () => {
  await new Promise((ok) => srv.listen(5173, ok));
  const browser = await chromium.launch();
  const ctx = await browser.newContext({ ...devices['iPhone 13'] });
  const page = await ctx.newPage();
  const errors = []; page.on('pageerror', (e) => errors.push(e.message)); page.on('console', (m) => m.type() === 'error' && errors.push(m.text()));
  let polls = 0, started = null, created = null, putBytes = 0, unlocked = false, fullPolls = 0;
  // Stub Turnstile: renders nothing and hands back a token, like a passed check.
  await page.route('https://challenges.cloudflare.com/**', (r) => r.fulfill({ contentType: 'text/javascript',
    body: 'window.turnstile={render:(el,o)=>setTimeout(()=>o.callback("test-token"),300)};' }));
  let awakeAt = 0, dropped = 0;
  await page.route('https://shuttleai-api.onrender.com/**', async (route) => {
    const u = new URL(route.request().url()), m = route.request().method();
    if (SLEEPY && !awakeAt) awakeAt = Date.now() + SLEEP_MS;
    if (SLEEPY && Date.now() < awakeAt) { dropped++; return route.abort('failed'); }
    if (u.pathname === '/health') return route.fulfill({ contentType: 'application/json', body: '{"ok":true}' });
    if (m === 'POST' && u.pathname === '/jobs') { created = JSON.parse(route.request().postData());
      await new Promise((ok) => setTimeout(ok, 2500)); // server waking up
      return route.fulfill({ status: 201, contentType: 'application/json', body: JSON.stringify({ job_id: 'abc123', upload_url: 'https://r2.test/put', upload_method: 'PUT' }) }); }
    if (m === 'POST' && u.pathname === '/jobs/abc123/start') { started = JSON.parse(route.request().postData());
      return route.fulfill({ status: 202, contentType: 'application/json', body: JSON.stringify({ id: 'abc123', status: 'queued' }) }); }
    if (m === 'POST' && u.pathname === '/jobs/abc123/unlock') {
      const code = JSON.parse(route.request().postData()).coupon;
      if (code.toUpperCase() !== 'TESTER') return route.fulfill({ status: 400, contentType: 'application/json', body: JSON.stringify({ error: 'invalid_coupon', message: "That coupon code isn't valid." }) });
      unlocked = true; return route.fulfill({ status: 202, contentType: 'application/json', body: JSON.stringify({ id: 'abc123', status: 'teaser_ready', full_status: 'queued' }) });
    }
    if (u.pathname === '/jobs/abc123' && unlocked) { fullPolls++;
      const st = fullPolls < 2 ? { full_status: 'running' } : FULL ? { full_status: 'ready', full_report: FULL_DOC } : { full_status: 'unavailable', full_error: { code: 'unknown_mode', message: "The full report is still in development. Your coupon wasn't used; try again once it's live." } };
      return route.fulfill({ contentType: 'application/json', body: JSON.stringify({ id: 'abc123', status: 'teaser_ready', report: REPORT, ...st }) }); }
    if (u.pathname === '/jobs/abc123/overlay') return route.fulfill({ contentType: 'application/json', body: OVERLAY || '{}' });
    if (u.pathname === '/jobs/abc123') { polls++;
      const st = polls < 2 ? { id: 'abc123', status: 'queued' } : polls < 4 ? { id: 'abc123', status: 'running' }
        : { id: 'abc123', status: 'teaser_ready', report: REPORT };
      return route.fulfill({ contentType: 'application/json', body: JSON.stringify(st) }); }
    route.fulfill({ status: 404, body: '{}' });
  });
  await page.route('https://r2.test/**', (r) => { putBytes = (r.request().postDataBuffer() || Buffer.alloc(0)).length; r.fulfill({ status: 200, body: '' }); });
  await page.goto('http://localhost:5173/');
  await page.screenshot({ path: OUT + '/1-upload.png', fullPage: true });
  await page.setInputFiles('input[type=file]', process.argv[2]);
  await page.waitForSelector('.frame-pick canvas', { state: 'visible', timeout: 20000 }).catch(() => errors.push('frame preview not shown'));
  await page.waitForTimeout(1500);
  await page.click('text=Top row');
  const cbox = await page.locator('.frame-pick canvas').boundingBox();
  await page.mouse.click(cbox.x + cbox.width * 0.45, cbox.y + cbox.height * 0.5);  // tap one of "our" players
  await page.fill('input[aria-label="Game 3 our score"]', '15'); await page.fill('input[aria-label="Game 3 their score"]', '17');
  await page.selectOption('select', '15');
  await page.fill('input[aria-label="Game 3 our score"]', '15'); await page.fill('input[aria-label="Game 3 their score"]', '17');
  await page.fill('input[aria-label="Your team\'s name"]', 'Teal <b>pair</b>');
  await page.check('input[type=checkbox]');
  await page.screenshot({ path: OUT + '/2-filled.png', fullPage: true });
  await page.click('text=Analyse match');
  await page.waitForTimeout(1200);
  await page.screenshot({ path: OUT + '/2b-connecting.png' });
  const wakeNote = await page.$eval('.progress', (e) => e.textContent).catch(() => '');
  let SLOW_SEEN = false;
  if (SLEEPY) { await page.waitForTimeout(9000); SLOW_SEEN = /waking up/.test(await page.$eval('.progress', (e) => e.textContent).catch(() => '')); }
  const seen = [];
  const sample = setInterval(async () => { try { seen.push(await page.$eval('.progress b', (b) => parseInt(b.textContent))); } catch {} }, 400);
  await page.waitForSelector('.steps li.now:has-text("Reading the scoreboard")', { timeout: 90000 });
  const wakeNote2 = await page.$eval(".progress", (e) => e.textContent).catch(() => "");
  await page.waitForTimeout(1500);
  await page.screenshot({ path: OUT + '/2c-running.png' });
  await page.waitForSelector('#snapshot', { timeout: 30000 });
  clearInterval(sample);
  const monotonic = seen.every((v, i) => i === 0 || v >= seen[i - 1]);
  await page.waitForTimeout(800);
  await page.screenshot({ path: OUT + '/3-snapshot-fold.png' });            // what a phone shows first
  await page.screenshot({ path: OUT + '/3-teaser.png', fullPage: true });
  const dl = page.waitForEvent('download', { timeout: 10000 }).catch(() => null);
  await page.click('text=Save image');
  const d = await dl; let pngBytes = 0;
  if (d) { const pth = OUT + '/snapshot.png'; await d.saveAs(pth); pngBytes = fs.statSync(pth).size; }
  await page.click('text=Unlock the full report');
  await page.locator('input[aria-label="Coupon code"]').pressSequentially('wrong'); await page.click('button:has-text("Unlock")');
  await page.waitForSelector('.err:has-text("isn\'t valid")', { timeout: 5000 });
  await page.fill('input[aria-label="Coupon code"]', '');
  await page.locator('input[aria-label="Coupon code"]').pressSequentially('tester'); await page.keyboard.press('Enter');
  if (FULL) {
    await page.waitForSelector('text=Full Coach Report', { timeout: 20000 });
    await page.waitForTimeout(1500);
    await page.evaluate(() => { const v = document.querySelector('.overlay-wrap video'); v.currentTime = 19.5; });
    await page.waitForTimeout(1500);
    await page.screenshot({ path: OUT + '/5-full.png', fullPage: true });
    const fullInfo = await page.evaluate(() => ({ cards: document.querySelectorAll('.pcard').length, rallies: document.querySelectorAll('.rally').length,
      courts: document.querySelectorAll('svg.court').length, plan: document.querySelectorAll('.plan-item').length,
      painted: (() => { const c = document.querySelector('.overlay-canvas'); const d = c.getContext('2d').getImageData(0, 0, c.width, c.height).data; let n = 0; for (let i = 3; i < d.length; i += 4) if (d[i]) n++; return n; })() }));
    console.error('FULL ' + JSON.stringify(fullInfo));
  } else {
  await page.waitForSelector('text=still in development', { timeout: 20000 });
  await page.screenshot({ path: OUT + '/4-coupon.png', fullPage: false });
  }
  const couponFlow = { pngBytes, fullPolls, unavailableShown: true };
  const xss = await page.evaluate(() => document.querySelectorAll('b').length);
  console.log(JSON.stringify({ sleepy: SLEEPY ? { dropped, wakeNoteShown: /waking up/.test(wakeNote), slowNoteSeen: SLOW_SEEN } : null, tap: started && started.our_tap, couponFlow, progress: { samples: seen.length, first: seen[0], last: seen[seen.length - 1], monotonic }, created, started, putBytes, polls, hash: await page.evaluate(() => location.hash), errors,
    hasVideo: await page.locator('video').count(), folds: await page.$$eval('details.fold > summary', (a) => a.map((x) => x.textContent)), hook: await page.$eval('.hook', (e) => e.textContent), tiles: await page.$$eval('.tile', (a) => a.map((x) => x.textContent)) }, null, 1));
  await browser.close(); srv.close();
})().catch((e) => { console.error(e); process.exit(1); });
