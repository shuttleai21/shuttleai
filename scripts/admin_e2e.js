const { chromium } = require('playwright');
const http = require('http'), fs = require('fs'), path = require('path');
const ROOT = path.resolve(__dirname, '..'), WEB = path.join(ROOT, 'web'), OUT = path.join(ROOT, 'eval', 'admin_e2e');
fs.mkdirSync(OUT, { recursive: true });
const jid = process.argv[2];
const CSP = (fs.readFileSync(path.join(ROOT, 'render.yaml'), 'utf8').match(/Content-Security-Policy\n\s*value: "([^"]+)"/) || [])[1]
  .replace("connect-src 'self'", "connect-src 'self' http://localhost:8765");
const types = { '.html': 'text/html', '.js': 'text/javascript', '.css': 'text/css' };
const srv = http.createServer((q, r) => {
  const u = q.url.split('?')[0], f = path.join(WEB, u === '/' ? 'index.html' : u);
  if (u === '/config.js') { r.writeHead(200, { 'content-type': 'text/javascript' }); return r.end('window.SHUTTLEAI={API_URL:"http://localhost:8765",TURNSTILE_SITE_KEY:""};'); }
  fs.readFile(f, (e, d) => { if (e) { r.writeHead(404); return r.end(); } r.writeHead(200, { 'content-type': types[path.extname(f)] || 'application/octet-stream', 'content-security-policy': CSP }); r.end(d); });
});
(async () => {
  await new Promise((ok) => srv.listen(5174, ok));
  const browser = await chromium.launch();
  const page = await (await browser.newContext({ viewport: { width: 1280, height: 900 } })).newPage();
  const errors = []; page.on('pageerror', (e) => errors.push(e.message)); page.on('console', (m) => m.type() === 'error' && errors.push(m.text()));
  // 1. report page: view, vote down with a comment, scroll to the end, open a fold
  await page.goto(`http://localhost:5174/#/job/${jid}`);
  await page.waitForSelector('#snapshot', { timeout: 20000 });
  const votes = await page.locator('.votes').count();
  await page.locator('.votes button[aria-label="Not useful or wrong"]').first().click();
  await page.fill('.vote-why textarea', 'this was game 2');
  await page.click('.vote-why button');
  await page.locator('.votes button[aria-label="Useful"]').nth(1).click().catch(() => {});
  await page.click('summary:has-text("Lead after every point")');
  await page.evaluate(() => window.scrollTo(0, document.body.scrollHeight));
  await page.waitForTimeout(800);
  await page.screenshot({ path: OUT + '/1-report-votes.png', fullPage: false });
  // 2. "Something wrong?" -> feedback form prefilled with the job
  await page.click('summary:has-text("How sure are we")');
  await page.click('text=Something wrong with this analysis?');
  await page.waitForSelector('text=Feedback');
  const prefilled = await page.$eval('select', (s) => s.value);
  await page.fill('textarea', 'Game 3 score looks off by one');
  await page.fill('input[type=email]', 'coach@example.com');
  await page.screenshot({ path: OUT + '/2-feedback.png', fullPage: true });
  await page.click('button:has-text("Send")');
  await page.waitForSelector('text=Thank you', { timeout: 10000 });
  // 3. privacy request without email is refused client-side
  await page.goto('http://localhost:5174/#/feedback?purpose=privacy');
  await page.waitForSelector('text=Feedback');
  await page.fill('textarea', 'Please delete my upload');
  await page.click('button:has-text("Send")');
  const privacyNeedsEmail = await page.locator('.err:has-text("Add your email")').count();
  // 4. admin
  await page.goto('http://localhost:5174/admin.html');
  await page.locator('input[type=password]').pressSequentially('wrong'); await page.click('text=Open');
  await page.waitForSelector('.err:has-text("Wrong admin token")');
  await page.locator('input[type=password]').pressSequentially('adm1n'); await page.keyboard.press('Enter');
  await page.waitForSelector('text=Funnel', { timeout: 10000 });
  await page.screenshot({ path: OUT + '/3-admin-overview.png', fullPage: true });
  const funnel = await page.$$eval('section:has(h2:text("Funnel")) tr', (rs) => rs.slice(1).map((r) => [...r.cells].slice(0, 2).map((c) => c.textContent)));
  const voteRows = await page.$$eval('section:has(h2:has-text("Insight feedback")) tr', (rs) => rs.slice(1).map((r) => r.textContent));
  await page.click('button:has-text("Inbox")');
  await page.waitForSelector('text=Feedback inbox');
  const inbox = await page.$$eval('article.card', (a) => a.map((x) => x.textContent.slice(0, 120)));
  await page.click('button:has-text("closed")');
  await page.waitForTimeout(500);
  const closed = await page.locator('.pill.closed').count();
  await page.screenshot({ path: OUT + '/4-admin-inbox.png', fullPage: true });
  await page.click('button:has-text("Jobs")');
  await page.screenshot({ path: OUT + '/5-admin-jobs.png', fullPage: true });
  await page.click('button:has-text("Export")');
  const dl = page.waitForEvent('download'); await page.click('text=Live: jobs CSV');
  const csvPath = OUT + '/jobs.csv'; await (await dl).saveAs(csvPath);
  console.log(JSON.stringify({ votesRendered: votes, prefilled, privacyNeedsEmail, funnel, voteRows, inbox, closed,
    csvHeader: fs.readFileSync(csvPath, 'utf8').split('\n')[0].slice(0, 300), errors }, null, 1));
  await browser.close(); srv.close();
})().catch((e) => { console.error(e); process.exit(1); });
