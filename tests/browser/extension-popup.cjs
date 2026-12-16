// Disposable HTTPS loopback fixture only (agent-connect-fixture.py): FIXTURE_JSON, CHROME, EXTENSION
// (the built extension/dist/chrome folder), NODE_PATH; optional SHOTS directory.
// Google is simulated; no real account is used.
// Loads the extension in Chromium (new headless mode) and opens its popup as a page. The test copy of
// the manifest holds the fixture's address and <all_urls> as host permissions: the browser's own prompt
// and the toolbar click that grants activeTab cannot be done from here. The popup captures its own tab, as the real popup captures the page.
const assert = require('node:assert/strict');
const crypto = require('node:crypto');
const fs = require('node:fs');
const http = require('node:http');
const os = require('node:os');
const path = require('node:path');
const { chromium } = require('playwright-core');
const fixture = JSON.parse(fs.readFileSync(process.env.FIXTURE_JSON));
const base = new URL(fixture.base);
assert.equal(base.hostname, '127.0.0.1');
const at = route => new URL(route, base).href;
const ID = 'ndianfncllmhgafjpfoigihmghbjdoaj';
const POPUP = `chrome-extension://${ID}/popup.html`;
const b64url = buf => buf.toString('base64').replace(/\+/g, '-').replace(/\//g, '_').replace(/=+$/, '');
// Names are new on every run: the fixture's store keeps agents of earlier runs.
const suffix = crypto.randomBytes(3).toString('hex');
const claudeName = `Claude-${suffix}`, codexName = `Codex-${suffix}`;
// Width, theme and Text size: the 320 px popup and the 360 px one, both themes, and enlarged text.
const combos = [[320, 'light', 'default'], [360, 'light', 'default'], [320, 'dark', 'default'], [360, 'dark', 'default'], [320, 'light', 'larger']];
const shots = state => process.env.SHOTS && path.join(process.env.SHOTS, `popup-${state}.png`);

// Sign in as the simulated person and approve a connection; returns the key it gets.
async function consent(ctx, p, redirect, button, agent) {
  const verifier = b64url(crypto.randomBytes(48));
  const state = b64url(crypto.randomBytes(12));
  const url = new URL('/oauth/authorize', base);
  for (const [k, v] of Object.entries({response_type: 'code', client_id: agent ? 'artifacts-cli' : 'artifacts-extension', redirect_uri: redirect, state,
    code_challenge: b64url(crypto.createHash('sha256').update(verifier).digest()), code_challenge_method: 'S256'})) url.searchParams.set(k, v);
  const arrived = new Promise(resolve => {
    if (agent) loopback.once('callback', resolve);
    else p.context().route(`${new URL(redirect).origin}/**`, route => { resolve(route.request().url()); return route.fulfill({status: 200, body: 'ok'}); });
  });
  await p.goto(url.href);
  const google = p.getByRole('button', {name: 'Sign in with Google', exact: true});
  if (await google.count()) await google.click();
  if (agent) await p.getByLabel('Agent name', {exact: true}).fill(agent);
  await p.getByRole('button', {name: button, exact: true}).click();
  const back = new URL(await arrived);
  const token = await ctx.request.post(at('/oauth/token'), {form: {grant_type: 'authorization_code', code: back.searchParams.get('code'),
    redirect_uri: redirect, client_id: agent ? 'artifacts-cli' : 'artifacts-extension', code_verifier: verifier}});
  return (await token.json()).access_token;
}

let request, preview; // the browser context's, which accepts the fixture's certificate
// The agent's own loopback address, as artifacts_cli.py login listens on.
const loopback = http.createServer((req, res) => { loopback.emit('callback', new URL(req.url, 'http://127.0.0.1').href); res.end('ok'); });
const api = (key, method, route, extra = {}) => request.fetch(at(route), {method, ...extra, headers: {Authorization: `Bearer ${key}`, ...extra.headers}});
const files = async key => (await (await api(key, 'GET', '/api/v1/artifacts')).json());

// The visible control is 32 px tall and reaches 44 px by hit testing; fields are 40 px; all times the Text
// scale (--ts: 1.15 by default, 1.3 enlarged).
async function hitTargets(p, label) {
  const bad = await p.evaluate(() => {
    const ts = Number(getComputedStyle(document.documentElement).getPropertyValue('--ts'));
    return [...document.querySelectorAll('.btn, .seg .opt:not(:disabled)')].filter(el => {
      el.scrollIntoView({block: 'center'});
      const r = el.getBoundingClientRect(), x = r.left + r.width / 2, reach = (44 * ts - r.height) / 2;
      return !(el.contains(document.elementFromPoint(x, r.top - reach + 1)) && el.contains(document.elementFromPoint(x, r.bottom + reach - 1)));
    }).map(el => el.textContent.trim() || el.getAttribute('aria-label'));
  });
  assert.deepEqual(bad, [], `${label}: controls reach 44 px`);
  const fields = await p.evaluate(() => [Number(getComputedStyle(document.documentElement).getPropertyValue('--ts')),
    ...[...document.querySelectorAll('input:not([readonly]), select')].map(el => el.getBoundingClientRect().height)]);
  assert(fields.slice(1).every(h => Math.abs(h - 40 * fields[0]) < 1.5), `${label}: field heights ${fields}`);
}

async function noSideways(p, label) {
  assert(await p.evaluate(() => document.documentElement.scrollWidth <= innerWidth), `${label}: no sideways scroll`);
}

async function shoot(p, state, label) {
  const file = shots(`${state}-${label}`);
  if (!file) return;
  await p.addStyleTag({content: '.pop { max-height: none !important; }'}); // the whole screen, not the 600 px window
  // Headless Chromium captures the popup's own tab; the pictures show the page it stands for instead.
  const picture = await preview?.screenshot({type: 'png'});
  if (picture) await p.locator('img[alt="Screenshot preview"]').evaluateAll((all, b64) => all.forEach(i => { i.src = 'data:image/png;base64,' + b64; }), picture.toString('base64'));
  await p.locator('#app').screenshot({path: file});
}

// Tab from the first control and list what takes focus, until it leaves the popup.
async function tabOrder(p) {
  // A focusable marker before the first control: Tab starts from there, whatever has focus now.
  await p.evaluate(() => { const m = document.createElement('i'); m.tabIndex = 0; m.id = 'start'; document.body.prepend(m); m.focus(); });
  const seen = [];
  for (let i = 0; i < 12; i++) {
    await p.keyboard.press('Tab');
    const now = await p.evaluate(() => {
      const a = document.activeElement;
      return a === document.body ? null : (a.getAttribute('aria-label') || a.id || a.textContent.trim()) + (a.matches(':focus-visible') ? '' : ' (no ring)');
    });
    if (now === null || seen.includes(now)) break;
    seen.push(now);
  }
  await p.evaluate(() => document.getElementById('start').remove());
  return seen;
}

(async () => {
  const dir = fs.mkdtempSync(path.join(os.tmpdir(), 'ext-popup-'));
  const ext = path.join(dir, 'extension');
  fs.cpSync(process.env.EXTENSION, ext, {recursive: true});
  const manifest = JSON.parse(fs.readFileSync(path.join(ext, 'manifest.json')));
  manifest.host_permissions = [`${base.origin}/*`, '<all_urls>']; // <all_urls> stands in for activeTab, which only a click on the toolbar button grants
  fs.writeFileSync(path.join(ext, 'manifest.json'), JSON.stringify(manifest));
  const ctx = await chromium.launchPersistentContext(path.join(dir, 'profile'), {executablePath: process.env.CHROME, headless: true,
    ignoreHTTPSErrors: true, args: [`--disable-extensions-except=${ext}`, `--load-extension=${ext}`, '--ignore-certificate-errors', '--headless=new']});
  request = ctx.request;
  await new Promise(resolve => loopback.listen(0, '127.0.0.1', resolve));
  const stopped = [];
  try {
    let [sw] = ctx.serviceWorkers();
    sw ||= await ctx.waitForEvent('serviceworker');
    assert.equal(new URL(sw.url()).host, ID, 'the manifest key pins the extension ID');
    await ctx.grantPermissions(['clipboard-read', 'clipboard-write'], {origin: `chrome-extension://${ID}`}).catch(() => {});

    // The person's account: two agents with a project each, and the extension's account key.
    const web = await ctx.newPage();
    const claude = await consent(ctx, web, `http://127.0.0.1:${loopback.address().port}/callback`, 'Connect agent', claudeName);
    const codex = await consent(ctx, web, `http://127.0.0.1:${loopback.address().port}/callback`, 'Connect agent', codexName);
    const connectExtension = () => consent(ctx, web, 'https://ndianfncllmhgafjpfoigihmghbjdoaj.chromiumapp.org/cb', 'Connect extension');
    const made = await api(claude, 'POST', '/api/v1/projects', {data: {title: 'Product launch'}});
    const project = (await made.json()).id;
    // The other agent has a project of the same title: the list tells them apart.
    await api(codex, 'POST', '/api/v1/projects', {data: {title: 'Product launch'}});
    const hours = (await (await api(claude, 'GET', '/api/v1/me')).json()).limits.ttl_seconds / 3600;
    const kept = `${hours} ${hours === 1 ? 'hour' : 'hours'}`;
    // The fixture keeps the projects of earlier runs, which carry other names.
    const options = async p => (await p.locator('#project option').allInnerTexts())
      .filter(t => !t.includes(' · ') || t.includes(suffix));
    // The page the popup captures: another window, as the toolbar button's tab is not the popup's own.
    const target = await sw.evaluate(async url => {
      const w = await chrome.windows.create({url, focused: true});
      return {id: w.tabs[0].id, windowId: w.id};
    }, at(`/p/${project}`));
    await sw.evaluate(id => new Promise(done => { const look = () => chrome.tabs.get(id).then(t => t.status === 'complete' ? done() : setTimeout(look, 100)); look(); }), target.id);
    preview = ctx.pages().find(pg => pg.url().includes(`/p/${project}`));
    target.title = await sw.evaluate(id => chrome.tabs.get(id).then(t => t.title), target.id);
    target.url = at(`/p/${project}`); // a page of this server without the account page's tag
    let view = [360, 'light', 'default']; // width, theme and Text size of the popups opened now
    const popup = async (data = {}, init) => {
      const [width, scheme, text] = view;
      await seed(data);
      const p = await ctx.newPage();
      await p.setViewportSize({width, height: 700});
      await p.emulateMedia({colorScheme: scheme});
      await p.addInitScript(t => { chrome.tabs.query = async () => [t]; }, target);
      if (init) await p.addInitScript(init);
      p.setDefaultTimeout(6500);
      p.on('pageerror', e => stopped.push(e.message));
      p.on('console', m => { if (m.type() === 'error' && !/Failed to load resource/.test(m.text())) console.log('popup console:', m.text()); });
      await p.goto(POPUP);
      if (text === 'larger') await p.evaluate(() => { document.documentElement.dataset.textSize = 'larger'; });
      return p;
    };

    const seed = async data => { await sw.evaluate(d => chrome.storage.local.clear().then(() => chrome.storage.local.set(d)), data); };

    for (const [width, scheme, text] of combos) {
      const label = `${width}-${scheme}-${text}`;
      view = [width, scheme, text];
      const key = await connectExtension(); // Disconnect below revokes it
      // Not connected: the server field, a check before anything is sent, and the keyboard.
      let p = await popup();
      await p.getByRole('heading', {name: 'Connect to a server', exact: true}).waitFor();
      await shoot(p, 'first-run', label);
      await noSideways(p, label);
      await hitTargets(p, `first run ${label}`);
      assert.deepEqual(await tabOrder(p), ['server', 'Connect']);
      await p.getByLabel('Server', {exact: true}).fill('http://example.com'); // http is for localhost only
      await p.keyboard.press('Enter');
      assert.equal(await p.locator('#server-note').innerText(), 'Enter the server address, like art.example.org.');
      assert.equal(await p.locator('#server').getAttribute('aria-invalid'), 'true');
      await shoot(p, 'first-run-error', label);
      const bad = await popup(); // not a usable address: the same note, nothing sent
      for (const value of ['art.example:abc', '*.example.org', 'https://a*b.example.org']) {
        await bad.getByLabel('Server', {exact: true}).fill(value);
        await bad.keyboard.press('Enter');
        assert.equal(await bad.locator('#server-note').innerText(), 'Enter the server address, like art.example.org.', value);
      }
      await bad.close();
      const typed = await popup();
      await typed.getByLabel('Server', {exact: true}).fill('example.org');
      await typed.keyboard.press('Enter');
      await typed.waitForFunction(() => chrome.storage.local.get('server').then(s => s.server === 'https://example.org'));
      await typed.close();

      // A server without accounts answers 404 at /oauth/authorize.
      await ctx.route(at('/oauth/authorize'), route => route.request().url() === at('/oauth/authorize') ? route.fulfill({status: 404, body: 'not found'}) : route.continue());
      await p.getByLabel('Server', {exact: true}).fill(base.origin.replace('https://', 'HTTPS://')); // the scheme in any case
      await p.keyboard.press('Enter');
      await p.getByRole('heading', {name: 'This server has no accounts', exact: true}).waitFor();
      await shoot(p, 'no-accounts', label);
      await hitTargets(p, `no accounts ${label}`);
      await ctx.unroute(at('/oauth/authorize'));
      await p.close();

      // Connected: agents, projects, the capture and the publish.
      p = await popup({server: base.origin, key, refresh: key, last: {agent: claudeName, [claudeName]: project}});
      await p.getByRole('heading', {name: 'Publish screenshot', exact: true}).waitFor();
      await p.locator('#project option').nth(0).waitFor({state: 'attached'});
      await p.locator('img[alt="Screenshot preview"]').waitFor();
      await noSideways(p, label);
      const agents = await p.locator('#agent option').allInnerTexts();
      assert(agents.includes(claudeName) && agents.includes(codexName), agents.join());
      assert.equal(await p.locator('#agent').inputValue(), claudeName, 'the last agent is preselected');
      assert.deepEqual(await options(p), ['Product launch', `Product launch · ${codexName}`, 'No project'], 'another agent\'s project names its owner');
      assert.equal(await p.locator('#project').inputValue(), project, 'the last project is preselected');
      const full = p.getByRole('radio', {name: 'Full page', exact: true});
      assert(await full.isDisabled(), 'Full page is disabled in Chrome');
      assert.match(await p.locator('#full-cap').innerText(), /^Chrome allows Full page only with debugging access/);
      assert.equal(await full.getAttribute('aria-describedby'), 'full-cap');
      await shoot(p, 'capture', label);
      await hitTargets(p, `capture ${label}`);
      await p.locator('#agent').selectOption(codexName);
      await p.waitForFunction(() => document.querySelector('#project-note')?.textContent);
      assert.deepEqual(await options(p), [`Product launch · ${claudeName}`, 'Product launch', 'No project'], 'agents of one account share its projects');
      assert.equal(await p.locator('#project-note').innerText(), `Without a project the file is kept ${kept}.`);
      assert.deepEqual(await p.evaluate(() => [null, undefined, 3600].map(s => Server.kept(s))), ['until deleted', 'for a limited time', '1 hour']);
      await shoot(p, 'capture-no-project', label);
      // Until the chosen agent's projects are here, nothing is published into the other one's.
      const publishButton = p.getByRole('button', {name: 'Publish', exact: true});
      let answer;
      const held = new Promise(done => { answer = done; });
      const hold = async route => { await held; await route.continue(); };
      await ctx.route(at('/api/v1/projects'), hold);
      await p.locator('#agent').selectOption(claudeName);
      assert(await publishButton.isDisabled() && await p.locator('#project').isDisabled(), 'the form waits for the projects');
      // Typing goes on where it was when they come.
      await p.locator('#title').fill('');
      await p.keyboard.type('Cheout');
      for (let i = 0; i < 3; i++) await p.keyboard.press('ArrowLeft');
      answer();
      await p.waitForFunction(id => document.querySelector('#project')?.value === id, project);
      await p.keyboard.type('ck');
      assert.equal(await p.locator('#title').inputValue(), 'Checkout');
      assert.equal(await p.locator('#agent').inputValue(), claudeName, 'the typing does not choose another agent');
      await p.locator('#title').fill(target.title);
      assert(await publishButton.isEnabled() && await p.locator('#project').isEnabled());
      await ctx.unroute(at('/api/v1/projects'), hold);
      // No connection: the error, and it is gone once the popup reads the server again.
      const offline = route => route.abort('failed');
      await ctx.route(at('/api/v1/projects'), offline);
      await p.locator('#agent').selectOption(codexName);
      await p.locator('.pub-error').waitFor();
      assert.equal(await p.locator('.pub-error').innerText(), 'Could not reach the server. Check the connection and try again.');
      assert.deepEqual(await p.locator('#project option').allInnerTexts(), ['No project']);
      await ctx.unroute(at('/api/v1/projects'), offline);
      await p.getByRole('button', {name: 'Settings', exact: true}).click();
      await p.locator('[data-go="capture"]').first().click();
      await p.waitForFunction(id => document.querySelector('#project')?.value === id, project);
      assert.equal(await p.locator('.pub-error').count(), 0);
      assert.deepEqual(await tabOrder(p), ['Settings', 'Visible area', 'Add to series', 'agent', 'project', 'title', 'Publish']);
      // While it reads the agents again the form waits: a choice made now would be replaced.
      let open;
      const opening = new Promise(done => { open = done; });
      const holdAgents = async route => { await opening; await route.continue(); };
      await ctx.route(at('/api/v1/account/agents'), holdAgents);
      await p.getByRole('button', {name: 'Settings', exact: true}).click();
      await p.locator('[data-go="capture"]').first().click();
      assert(await p.locator('#agent').isDisabled() && await p.locator('#project').isDisabled() && await publishButton.isDisabled(), 'the form waits for the agents');
      await p.locator('#title').selectText(); // as Tab into the field does: what is typed next takes its place
      open();
      await p.waitForFunction(id => document.querySelector('#project')?.value === id && !document.querySelector('#agent').disabled, project);
      await p.keyboard.type('New');
      assert.equal(await p.locator('#title').inputValue(), 'New');
      await p.locator('#title').fill(target.title);
      await ctx.unroute(at('/api/v1/account/agents'), holdAgents);
      // Another agent after a failure: no error and Publish again, not a Retry of the other choice.
      const lost = route => route.request().method() === 'POST' ? route.abort('failed') : route.continue();
      await ctx.route(at('/api/v1/artifacts'), lost);
      await publishButton.click();
      await p.getByRole('button', {name: 'Retry', exact: true}).waitFor();
      await ctx.unroute(at('/api/v1/artifacts'), lost);
      await p.locator('#agent').selectOption(codexName);
      await p.waitForFunction(() => !document.querySelector('#project').disabled);
      assert.equal(await p.locator('.pub-error').count(), 0);
      assert(await publishButton.isEnabled());
      // The key was revoked meanwhile: connect again, not a connection to check.
      const gone = route => route.fulfill({status: route.request().url() === at('/oauth/token') ? 400 : 401, json: {error: 'invalid_grant'}});
      await ctx.route(at('/api/v1/projects'), gone);
      await ctx.route(at('/oauth/token'), gone);
      await p.locator('#agent').selectOption(claudeName);
      await p.getByRole('heading', {name: 'Connect again', exact: true}).waitFor();
      await ctx.unroute(at('/api/v1/projects'), gone);
      await ctx.unroute(at('/oauth/token'), gone);
      await p.close();
      p = await popup({server: base.origin, key, refresh: key, last: {agent: claudeName, [claudeName]: project}});
      await p.locator('img[alt="Screenshot preview"]').waitFor();
      await p.waitForFunction(id => document.querySelector('#project:enabled')?.value === id, project);

      // Firefox, stubbed: without access to all sites Full page says it asks once, and a refusal keeps Visible area.
      const ff = await popup({server: base.origin, key, refresh: key, last: {agent: claudeName}}, () => {
        chrome.runtime.getBrowserInfo = async () => ({name: 'Firefox'});
        chrome.permissions.request = async asked => { (window.asked ??= []).push(asked); return false; };
      });
      await ff.locator('img[alt="Screenshot preview"]').waitFor();
      const ffFull = ff.getByRole('radio', {name: 'Full page', exact: true});
      assert.match(await ff.locator('#full-cap').innerText(), /^Full page asks once for access to all sites/);
      await ffFull.click();
      assert.deepEqual(await ff.evaluate(() => window.asked), [{origins: ['<all_urls>']}], 'the first Full page asks for all sites');
      assert.equal(await ff.getByRole('radio', {name: 'Visible area', exact: true}).getAttribute('aria-checked'), 'true', 'a refusal keeps Visible area');
      await ff.close();

      // A failed publish whose answer is lost: the file exists, the popup shows the red line and Retry,
      // and Retry with the same key creates no second file.
      const keys = [];
      await ctx.route(at('/api/v1/artifacts'), async route => {
        if (route.request().method() !== 'POST') return route.continue();
        keys.push(route.request().headers()['idempotency-key']);
        if (keys.length === 1) { await route.fetch(); return route.abort('failed'); }
        return route.continue();
      });
      const before = (await files(claude)).length;
      assert.equal(await p.locator('#title').inputValue(), target.title, 'the title starts as the page title');
      // A refusal a Retry would only repeat: its own next step, no Retry, and the next Publish is a new request.
      const refuse = route => route.request().method() === 'POST'
        ? route.fulfill({status: 507, json: {error: 'quota_exceeded', message: 'full', agent: codexName}}) : route.continue();
      await ctx.route(at('/api/v1/artifacts'), refuse);
      await p.getByRole('button', {name: 'Publish', exact: true}).click();
      await p.locator('.pub-error').waitFor();
      assert.equal(await p.locator('.pub-error').innerText(), `Could not publish the screenshot. The space of ${codexName} is full: delete some of its files and try again.`);
      assert.equal(await p.getByRole('button', {name: 'Retry', exact: true}).count(), 0);
      await shoot(p, 'publish-refused', label);
      await ctx.unroute(at('/api/v1/artifacts'), refuse);
      await p.getByLabel('Title', {exact: true}).fill('Pricing – Acme');
      await p.getByRole('button', {name: 'Publish', exact: true}).focus();
      await p.keyboard.press('Enter');
      const line = p.locator('.pub-error');
      await line.waitFor();
      assert.equal(await line.innerText(), 'Could not publish the screenshot. Check the connection and try again.');
      assert.equal(await line.evaluate(el => getComputedStyle(el).color), await p.evaluate(() => {
        const t = document.createElement('i'); t.style.color = 'var(--red)'; document.body.append(t);
        const c = getComputedStyle(t).color; t.remove(); return c;
      }), 'the line is --red');
      assert.equal(await p.getByRole('button', {name: 'Publish', exact: true}).count(), 0, 'Retry takes the place of Publish');
      assert.equal(await p.locator('#title').inputValue(), 'Pricing – Acme', 'the choices stay');
      assert(await p.locator('img[alt="Screenshot preview"]').isVisible(), 'the image stays');
      assert.equal((await files(claude)).length, before + 1, 'the first request made the file');
      await shoot(p, 'publish-error', label);
      await hitTargets(p, `error ${label}`);
      const retry = p.getByRole('button', {name: 'Retry', exact: true});
      await retry.focus();
      await p.keyboard.press('Enter');
      await p.getByRole('heading', {name: 'Published', exact: true}).waitFor();
      assert.equal(keys.length, 2);
      assert.equal(keys[0], keys[1], 'Retry reuses the key');
      const mine = await files(claude);
      assert.equal(mine.length, before + 1, 'no second file');
      const made2 = mine.find(a => a.title === 'Pricing – Acme');
      assert.match(made2.name, /^Pricing . Acme \d{4}-\d\d-\d\d \d\d-\d\d\.png$/);
      assert.equal(made2.type, 'png');
      assert.equal(made2.project, project);
      assert.deepEqual((await files(codex)).filter(a => !a.agent), [], 'the other agent has nothing of its own');
      assert.equal(await p.locator('#link').inputValue(), made2.url);
      assert.equal(await p.getByRole('link', {name: /^Open/}).getAttribute('href'), made2.url);
      await p.getByRole('button', {name: 'Copy link', exact: true}).click();
      await p.locator('.set-note:not(:empty)').waitFor();
      assert.match(await p.locator('.set-note').innerText(), /^(Link copied\.|Could not copy)/);
      await shoot(p, 'published', label);
      await hitTargets(p, `published ${label}`);
      await ctx.unroute(at('/api/v1/artifacts'));
      await api(claude, 'DELETE', `/api/v1/artifacts/${made2.id}`);
      await p.close();

      // No project: the second agent, plain upload.
      p = await popup({server: base.origin, key, refresh: key, last: {agent: codexName}});
      await p.locator('img[alt="Screenshot preview"]').waitFor();
      await p.getByRole('button', {name: 'Publish', exact: true}).click();
      await p.getByRole('heading', {name: 'Published', exact: true}).waitFor();
      assert.match(await p.locator('p.st').innerText(), new RegExp(`^${codexName} · No project, kept ${kept}$`));
      const own = (await files(codex)).filter(a => !a.agent);
      assert.equal(own.length, 1);
      assert.equal(own[0].project, null);
      await api(codex, 'DELETE', `/api/v1/artifacts/${own[0].id}`);
      await p.close();

      // Into another agent's project: the file is that agent's, and the window says so.
      p = await popup({server: base.origin, key, refresh: key, last: {agent: codexName, [codexName]: project}});
      await p.locator('img[alt="Screenshot preview"]').waitFor();
      assert.equal(await p.locator('#project').inputValue(), project);
      await p.getByRole('button', {name: 'Publish', exact: true}).click();
      await p.getByRole('heading', {name: 'Published', exact: true}).waitFor();
      assert.equal(await p.locator('p.st').innerText(), `${claudeName} · Product launch`);
      const theirs = (await files(claude)).filter(a => !a.agent);
      assert.equal(theirs.length, 1, 'the project\'s agent owns the file');
      await api(claude, 'DELETE', `/api/v1/artifacts/${theirs[0].id}`);
      await p.close();

      // Settings: server, account, Disconnect revokes at once.
      p = await popup({server: base.origin, key, refresh: key});
      await p.getByRole('button', {name: 'Settings', exact: true}).click();
      await p.getByRole('heading', {name: 'Settings', exact: true}).waitFor();
      assert.equal(await p.locator('.st').first().innerText(), '127.0.0.1:' + base.port);
      await shoot(p, 'settings', label);
      await hitTargets(p, `settings ${label}`);
      await p.getByRole('button', {name: 'Change server', exact: true}).click();
      await p.locator('#server2').waitFor();
      await shoot(p, 'settings-change', label);
      await p.getByRole('button', {name: 'Cancel', exact: true}).click();
      await p.getByRole('button', {name: /^Disconnect from/}).click();
      await p.getByRole('heading', {name: 'Connect to a server', exact: true}).waitFor();
      await p.getByText('Disconnected.', {exact: true}).waitFor();
      assert.deepEqual(await sw.evaluate(() => chrome.storage.local.get(['key', 'refresh'])), {});
      // The popup revokes after it shows Disconnected: give the request a moment to land.
      const revoked = async () => (await api(key, 'GET', '/api/v1/account/agents')).status();
      for (let i = 0; i < 20 && await revoked() !== 401; i++) await new Promise(r => setTimeout(r, 100));
      assert.equal(await revoked(), 401, 'the key is revoked on the server');
      await p.close();
      console.log(`${label}: not connected, no accounts, capture, failed publish and retry, publish, settings and Disconnect OK`);
    }
    // A key that was revoked: the popup tries to refresh once, then asks to connect again.
    const label = '360-light-default';
    view = [360, 'light', 'default'];
    let p = await popup({server: base.origin, key: 'gone', refresh: 'gone'});
    await p.getByRole('heading', {name: 'Connect again', exact: true}).waitFor();
    await shoot(p, 'revoked', label);
    await p.close();

    // The server already in the field (after Disconnect or an earlier attempt) is sent as shown, untyped.
    await ctx.route(at('/oauth/authorize'), route => route.request().url() === at('/oauth/authorize') ? route.fulfill({status: 404, body: 'not found'}) : route.continue());
    p = await popup({server: base.origin});
    assert.equal(await p.getByLabel('Server', {exact: true}).inputValue(), base.origin);
    await p.getByRole('button', {name: 'Connect', exact: true}).click();
    await p.getByRole('heading', {name: 'This server has no accounts', exact: true}).waitFor();
    await ctx.unroute(at('/oauth/authorize'));
    await p.close();
    console.log('a server shown in the field connects without typing OK');

    // Opened on this server's account page with no server saved, the popup fills it in from the page.
    const account = await sw.evaluate(async url => {
      const w = await chrome.windows.create({url, focused: true});
      const id = w.tabs[0].id;
      await new Promise(done => { const look = () => chrome.tabs.get(id).then(t => t.status === 'complete' ? done() : setTimeout(look, 100)); look(); });
      return {id, windowId: w.id, url: (await chrome.tabs.get(id)).url};
    }, at('/account'));
    assert.equal(new URL(account.url).pathname, '/account', 'the account page, signed in');
    p = await popup({}, `chrome.tabs.query = async () => [${JSON.stringify(account)}];`);
    await p.getByRole('heading', {name: 'Connect to a server', exact: true}).waitFor();
    assert.equal(await p.getByLabel('Server', {exact: true}).inputValue(), base.origin, 'the account page names its server');
    await p.close();
    p = await popup({}); // on another page (the project), nothing to fill in
    await p.getByRole('heading', {name: 'Connect to a server', exact: true}).waitFor();
    assert.equal(await p.getByLabel('Server', {exact: true}).inputValue(), '');
    await p.close();
    await sw.evaluate(id => chrome.tabs.remove(id), account.id);
    console.log('the account page fills in its server OK');

    // The real sign-in: Connect opens the browser's sign-in window (launchWebAuthFlow), the person approves,
    // and the key reaches storage.local.
    p = await popup({});
    await p.getByLabel('Server', {exact: true}).fill(base.origin);
    const win = ctx.waitForEvent('page', {timeout: 15000});
    await p.keyboard.press('Enter');
    await p.getByRole('heading', {name: 'Connecting…', exact: true}).waitFor();
    await shoot(p, 'connecting', label);
    const auth = await win.catch(() => null);
    if (!auth) console.log('real sign-in: the sign-in window did not open in this headless Chromium');
    else {
      await auth.getByRole('button', {name: 'Connect extension', exact: true}).click();
      await p.getByRole('heading', {name: 'Settings', exact: true}).waitFor({timeout: 15000});
      await p.getByText('Connected', {exact: true}).waitFor();
      const stored = await sw.evaluate(() => chrome.storage.local.get(['server', 'key', 'refresh']));
      assert.equal(stored.server, base.origin);
      assert.equal((await api(stored.key, 'GET', '/api/v1/account/agents')).status(), 200, 'the key from the sign-in works');
      console.log('real sign-in: launchWebAuthFlow, consent and token exchange OK');
      await shoot(p, 'settings-connected', label);
    }
    await p.close();

    // A Retry in another minute is the same request: the file name is made once, with the key. The clock
    // here moves a minute on each new Date(); a name made again would be refused (409).
    {
      const r = await popup({server: base.origin, key: await connectExtension(), last: {agent: codexName}}, () => {
        const Real = Date; let calls = 0;
        globalThis.Date = class extends Real { constructor(...a) { super(...(a.length ? a : [Real.now() + 61000 * calls++])); } static now() { return Real.now(); } };
      });
      await r.locator('img[alt="Screenshot preview"]').waitFor();
      const sent = [];
      await ctx.route(at('/api/v1/artifacts'), async route => {
        if (route.request().method() !== 'POST') return route.continue();
        sent.push(route.request().postDataBuffer().toString('latin1').match(/filename="([^"]*)"/)[1]);
        if (sent.length === 1) { await route.fetch(); return route.abort('failed'); }
        return route.continue();
      });
      await r.getByRole('button', {name: 'Publish', exact: true}).click();
      await r.getByRole('button', {name: 'Retry', exact: true}).click();
      await r.getByRole('heading', {name: 'Published', exact: true}).waitFor();
      await ctx.unroute(at('/api/v1/artifacts'));
      assert.equal(sent.length, 2);
      assert.equal(sent[0], sent[1], 'Retry sends the same file name');
      await r.close();
    }

    // Publishing: the busy state while the upload is on its way.
    p = await popup({server: base.origin, key: await connectExtension(), last: {agent: codexName}});
    await p.locator('img[alt="Screenshot preview"]').waitFor();
    let release;
    await ctx.route(at('/api/v1/artifacts'), async route => { await new Promise(resolve => { release = resolve; }); await route.continue(); });
    await p.getByRole('button', {name: 'Publish', exact: true}).click();
    await p.locator('button[aria-busy="true"]').waitFor();
    assert.equal(await p.getByRole('button', {name: 'Settings', exact: true}).isDisabled(), true);
    await shoot(p, 'publishing', label);
    await hitTargets(p, 'publishing');
    while (!release) await new Promise(r => setTimeout(r, 20)); // the button turns busy before the request arrives
    release();
    await p.getByRole('heading', {name: 'Published', exact: true}).waitFor();
    await ctx.unroute(at('/api/v1/artifacts'));
    for (const a of await files(codex)) await api(codex, 'DELETE', `/api/v1/artifacts/${a.id}`);
    await p.close();
    await web.close();
    assert.deepEqual(stopped, []);
  } finally { await ctx.close(); loopback.close(); }
})().catch(e => { console.error(e); process.exit(1); });
