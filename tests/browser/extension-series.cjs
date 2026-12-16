// Disposable HTTPS loopback fixture only (agent-connect-fixture.py): FIXTURE_JSON, CHROME, EXTENSION
// (the built extension/dist/chrome folder), NODE_PATH; optional SHOTS directory.
// Google is simulated; no real account is used. A small site on another loopback port stands in for
// the interface a person walks through.
// The series in Chromium (new headless mode): the background script's addFrame and addLater stand in
// for the shortcut and the page's context menu, which a test cannot press; they give it the same tab.
// The test copy of the manifest holds <all_urls> for the capture, as extension-popup.cjs explains.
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
const b64url = buf => buf.toString('base64').replace(/\+/g, '-').replace(/\//g, '_').replace(/=+$/, '');
const suffix = crypto.randomBytes(3).toString('hex');
const shots = name => process.env.SHOTS && path.join(process.env.SHOTS, `series-${name}.png`);

// The interface walked through: three pages, one address with a query and a # part.
const pages = {
  '/deals': '<title>Deals</title><h1>Deals</h1><p>Northwind · Contoso · Fabrikam</p>',
  '/deals/412': '<title>Deal #412</title><h1>Deal #412</h1><button>Move to stage</button>',
  '/deals/412/stage': '<title>Deal #412 · stage</title><h1>Deal #412</h1><ul><li>Lead</li><li>Won</li></ul>',
};
const site = http.createServer((req, res) => {
  res.setHeader('content-type', 'text/html; charset=utf-8');
  res.end(`<!doctype html><body style="margin:0;padding:24px;font:16px system-ui;background:#f2f2f7">${pages[new URL(req.url, 'http://x').pathname] ?? 'not found'}`);
});

// Sign in as the simulated person and approve a connection; returns the key it gets.
const loopback = http.createServer((req, res) => { loopback.emit('callback', new URL(req.url, 'http://127.0.0.1').href); res.end('ok'); });
async function consent(ctx, p, redirect, button, agent) {
  const verifier = b64url(crypto.randomBytes(48)), state = b64url(crypto.randomBytes(12));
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

// As in extension-popup.cjs: controls reach 44 px by hit testing, fields are 40 px, times the Text scale.
async function hitTargets(p, label) {
  const bad = await p.evaluate(() => [...document.querySelectorAll('.btn:not(:disabled)')].filter(el => el.checkVisibility()).filter(el => {
    el.scrollIntoView({block: 'center'});
    const ts = Number(getComputedStyle(document.documentElement).getPropertyValue('--ts'));
    const r = el.getBoundingClientRect(), x = r.left + r.width / 2, reach = (44 * ts - r.height) / 2;
    return !(el.contains(document.elementFromPoint(x, r.top - reach + 1)) && el.contains(document.elementFromPoint(x, r.bottom + reach - 1)));
  }).map(el => el.getAttribute('aria-label') || el.textContent.trim()));
  assert.deepEqual(bad, [], `${label}: controls reach 44 px`);
  const fields = await p.evaluate(() => [Number(getComputedStyle(document.documentElement).getPropertyValue('--ts')),
    ...[...document.querySelectorAll('input:not([readonly]), select')].map(el => el.getBoundingClientRect().height)]);
  assert(fields.slice(1).every(h => Math.abs(h - 40 * fields[0]) < 1.5), `${label}: field heights ${fields}`);
  // A caption's placeholder is --muted, not the browser's grey, which is faint on a dark field.
  const hint = await p.evaluate(() => {
    const cap = document.querySelector('.frame-cap'), probe = document.createElement('i');
    probe.style.color = 'var(--muted)'; document.body.append(probe);
    const want = getComputedStyle(probe).color; probe.remove();
    return cap ? [getComputedStyle(cap, '::placeholder').color, want] : null;
  });
  if (hint) assert.equal(hint[0], hint[1], `${label}: caption placeholder colour`);
}
const noSideways = async (p, label) => assert(await p.evaluate(() => document.documentElement.scrollWidth <= innerWidth), `${label}: no sideways scroll`);
async function tabOrder(p, n) {
  await p.evaluate(() => { const m = document.createElement('i'); m.tabIndex = 0; m.id = 'start'; document.body.prepend(m); m.focus(); });
  const seen = [];
  for (let i = 0; i < n; i++) {
    await p.keyboard.press('Tab');
    seen.push(await p.evaluate(() => { const a = document.activeElement; return a.getAttribute('aria-label') || a.id || a.textContent.trim(); }));
  }
  await p.evaluate(() => document.getElementById('start').remove());
  return seen;
}
const order = p => p.locator('.frame-where').allInnerTexts();

(async () => {
  const dir = fs.mkdtempSync(path.join(os.tmpdir(), 'ext-series-'));
  const ext = path.join(dir, 'extension');
  fs.cpSync(process.env.EXTENSION, ext, {recursive: true});
  const manifest = JSON.parse(fs.readFileSync(path.join(ext, 'manifest.json')));
  assert.deepEqual(manifest.commands['add-frame'].suggested_key, {default: 'Alt+Shift+S'});
  assert(manifest.permissions.includes('contextMenus'));
  manifest.host_permissions = [`${base.origin}/*`, '<all_urls>'];
  fs.writeFileSync(path.join(ext, 'manifest.json'), JSON.stringify(manifest));
  const ctx = await chromium.launchPersistentContext(path.join(dir, 'profile'), {executablePath: process.env.CHROME, headless: true,
    ignoreHTTPSErrors: true, args: [`--disable-extensions-except=${ext}`, `--load-extension=${ext}`, '--ignore-certificate-errors', '--headless=new']});
  await new Promise(r => loopback.listen(0, '127.0.0.1', r));
  await new Promise(r => site.listen(0, '127.0.0.1', r));
  const stopped = [];
  const watch = p => { p.on('pageerror', e => stopped.push(e.message)); p.setDefaultTimeout(8000); return p; };
  try {
    let [sw] = ctx.serviceWorkers();
    sw ||= await ctx.waitForEvent('serviceworker');
    await ctx.grantPermissions(['clipboard-read', 'clipboard-write'], {origin: `chrome-extension://${ID}`}).catch(() => {});
    const web = await ctx.newPage();
    const agent = `Claude-${suffix}`;
    const claude = await consent(ctx, web, `http://127.0.0.1:${loopback.address().port}/callback`, 'Connect agent', agent);
    const key = await consent(ctx, web, 'https://ndianfncllmhgafjpfoigihmghbjdoaj.chromiumapp.org/cb', 'Connect extension');
    const api = (method, route, extra = {}) => ctx.request.fetch(at(route), {method, ...extra, headers: {Authorization: `Bearer ${claude}`, ...extra.headers}});
    const project = (await (await api('POST', '/api/v1/projects', {data: {title: 'CRM redesign'}})).json()).id;
    // The account's other agent has a project of the same title.
    const other = `Codex-${suffix}`;
    const codex = await consent(ctx, web, `http://127.0.0.1:${loopback.address().port}/callback`, 'Connect agent', other);
    const shared = (await (await api('POST', '/api/v1/projects', {data: {title: 'CRM redesign'}, headers: {Authorization: `Bearer ${codex}`}})).json()).id;
    await sw.evaluate(d => chrome.storage.local.set(d), {server: base.origin, key, refresh: key, last: {agent, [agent]: project}});
    await web.close();

    // The page walked through, in a window of its own, as the shortcut and the menu see it.
    const crm = `http://127.0.0.1:${site.address().port}`;
    const target = await sw.evaluate(async url => { const w = await chrome.windows.create({url, focused: true}); return w.tabs[0].id; }, crm + '/deals');
    const go = async route => {
      await sw.evaluate(([id, url]) => chrome.tabs.update(id, {url}), [target, crm + route]);
      return sw.evaluate(id => new Promise(done => { const look = () => chrome.tabs.get(id).then(t => t.status === 'complete' && !t.pendingUrl ? done(t) : setTimeout(look, 50)); look(); }), target);
    };
    const add = async route => { const tab = await go(route); const done = await sw.evaluate(t => addFrame(t), tab); await new Promise(r => setTimeout(r, 600)); return done; };
    const badge = () => sw.evaluate(() => chrome.action.getBadgeText({}));
    const count = () => sw.evaluate(() => chrome.storage.local.get('series').then(s => s.series?.count ?? 0));

    // The popup without a series: the screenshot, with Add to series under the preview.
    const popup = async () => {
      const p = watch(await ctx.newPage());
      await p.setViewportSize({width: 360, height: 640});
      const tab = await sw.evaluate(id => chrome.tabs.get(id), target);
      await p.addInitScript(t => { chrome.tabs.query = async () => [t]; }, tab);
      await p.goto(`chrome-extension://${ID}/popup.html`);
      return p;
    };
    await go('/deals?q=secret#tab=2');
    let p = await popup();
    await p.locator('img[alt="Screenshot preview"]').waitFor();
    await p.getByRole('button', {name: 'Add to series', exact: true}).click();
    await p.getByRole('heading', {name: 'Series · 1 frame', exact: true}).waitFor();
    assert.equal(await badge(), '1');
    const first = await sw.evaluate(() => Series.frames());
    assert.equal(first[0].url, `${crm}/deals`, 'the address is kept without its query and # part');
    assert.equal(first[0].title, 'Deals');
    await p.getByRole('button', {name: 'Add frame', exact: true}).click();
    await p.getByRole('heading', {name: 'Series · 2 frames', exact: true}).waitFor();
    assert.deepEqual(await p.locator('.thumbs img').evaluateAll(all => all.map(i => i.alt)), ['Frame 1', 'Frame 2']);
    assert.match(await p.locator('.cap').last().innerText(), /^Kept in this browser until published\. 2 frames · [\d.]+ KB$/);
    assert.deepEqual(await tabOrder(p, 4), ['Settings', 'Add frame', 'Add frame in 3 seconds', 'Review and publish']);
    await hitTargets(p, 'popup series');
    if (shots('popup')) await p.locator('#app').screenshot({path: shots('popup')});
    // A frame added elsewhere (the shortcut) shows in the open popup at once.
    await sw.evaluate(async () => { const f = (await Series.frames())[1]; await Series.remove([f.id]); });
    await p.getByRole('heading', {name: 'Series · 1 frame', exact: true}).waitFor();
    await p.close();

    // The shortcut and the menu: frames of the visible area, a blinking count; In 3 s counts 3-2-1 first.
    assert.equal((await add('/deals/412')).ok, true);
    assert.equal(await badge(), '2');
    const later = sw.evaluate(async id => addLater(await chrome.tabs.get(id)), target);
    await new Promise(r => setTimeout(r, 300));
    assert.equal(await badge(), '3', 'the countdown starts at 3');
    await go('/deals/412/stage'); // the person opens what the frame should show
    assert.deepEqual(await later, {ok: true});
    assert.equal(await count(), 3);
    assert.equal((await sw.evaluate(() => Series.frames()))[2].title, 'Deal #412 · stage', 'the frame is what was on screen after the count');

    // The series tab, from Review and publish.
    p = await popup();
    await p.getByRole('heading', {name: 'Series · 3 frames', exact: true}).waitFor();
    const opened = ctx.waitForEvent('page');
    await p.getByRole('button', {name: 'Review and publish', exact: true}).click();
    const tab = watch(await opened);
    await tab.waitForURL(`chrome-extension://${ID}/series.html`);
    await tab.setViewportSize({width: 1280, height: 900});
    await tab.locator('#project:enabled').waitFor();
    assert.deepEqual(await order(tab), [`Deals · ${crm}/deals`, `Deal #412 · ${crm}/deals/412`, `Deal #412 · stage · ${crm}/deals/412/stage`]);
    assert.equal(await tab.locator('#title').inputValue(), 'Deals', 'the title starts as the first page\'s');
    assert.equal(await tab.locator('#agent').inputValue(), agent);
    assert.equal(await tab.locator('#project').inputValue(), project);
    // Agents of earlier runs on the same server have such a project too.
    const options = (await tab.locator('#project option').allInnerTexts()).filter(t => !t.includes(' · ') || t.endsWith(other));
    assert.deepEqual(options, ['CRM redesign', `CRM redesign · ${other}`, 'No project']);
    await tab.locator('#project').selectOption('');
    assert.equal(await tab.locator('#project-note').innerText(), 'Without a project the file is kept 48 hours.');
    await tab.locator('#project').selectOption(project);
    assert.match(await tab.locator('#sizes').innerText(), /^3 frames · [\d.]+ KB of 25\.0 MB$/);
    assert.deepEqual(await tabOrder(tab, 8), ['title', 'agent', 'project', 'Publish series', 'Clear series',
      'Caption of frame 1', 'Move frame 1 down', 'Remove frame 1']);

    // Captions are kept as they are typed.
    await tab.getByLabel('Caption of frame 3').fill('Stage menu open');
    const caption = () => tab.evaluate(async () => (await Series.frames())[2].caption);
    for (let i = 0; i < 40 && await caption() !== 'Stage menu open'; i++) await tab.waitForTimeout(50);
    await tab.reload();
    await tab.locator('#project:enabled').waitFor();
    assert.equal(await tab.getByLabel('Caption of frame 3').inputValue(), 'Stage menu open');
    // Until the account is read the form is there and waits: the extension is connected.
    const holding = async route => {
      let go;
      const held = new Promise(done => { go = done; });
      const hold = async r => { await held; await r.continue(); };
      await ctx.route(at(route), hold);
      return async () => { go(); await tab.locator('#project:enabled').waitFor(); await ctx.unroute(at(route), hold); };
    };
    let answer = await holding('/api/v1/account/agents');
    await tab.reload();
    const publish = tab.getByRole('button', {name: 'Publish series', exact: true});
    await publish.waitFor();
    for (const field of [publish, tab.locator('#agent'), tab.locator('#project')]) assert(await field.isDisabled(), 'the form waits for the account');
    await tab.locator('#title').selectText(); // as Tab into the field does: what is typed next takes its place
    await answer();
    await tab.keyboard.type('New');
    assert.equal(await tab.locator('#title').inputValue(), 'New');
    await tab.locator('#title').fill('Deals');
    // Typing goes on where it was when the chosen agent's projects come late.
    answer = await holding('/api/v1/projects');
    await tab.locator('#agent').selectOption(other);
    assert(await publish.isDisabled() && await tab.locator('#project').isDisabled(), 'the form waits for the projects');
    await tab.getByLabel('Caption of frame 1').click();
    await tab.keyboard.type('Cls');
    await answer();
    await tab.keyboard.type('!');
    assert.equal(await tab.getByLabel('Caption of frame 1').inputValue(), 'Cls!');
    assert.equal(await tab.locator('#agent').inputValue(), other, 'the typing does not choose another agent');
    await tab.getByLabel('Caption of frame 1').fill('');
    assert.deepEqual((await tab.locator('#project option').allInnerTexts()).filter(t => !t.includes(' · ') || t.endsWith(agent)),
      [`CRM redesign · ${agent}`, 'CRM redesign', 'No project'], 'the projects as the other agent sees them');
    // No connection: the error. A key that was revoked: connect again.
    const offline = route => route.abort('failed');
    await ctx.route(at('/api/v1/projects'), offline);
    await tab.locator('#agent').selectOption(agent);
    await tab.locator('.pub-error').waitFor();
    assert.equal(await tab.locator('.pub-error').innerText(), 'Could not reach the server. Check the connection and try again.');
    await ctx.unroute(at('/api/v1/projects'), offline);
    const revoked = route => route.fulfill({status: route.request().url() === at('/oauth/token') ? 400 : 401, json: {error: 'invalid_grant'}});
    await ctx.route(at('/api/v1/projects'), revoked);
    await ctx.route(at('/oauth/token'), revoked);
    await tab.locator('#agent').selectOption(other);
    await tab.getByRole('heading', {name: 'Connect again', exact: true}).waitFor();
    await ctx.unroute(at('/api/v1/projects'), revoked);
    await ctx.unroute(at('/oauth/token'), revoked);
    await sw.evaluate(d => chrome.storage.local.set(d), {key, refresh: key}); // connected again: the form is back
    await tab.waitForFunction(id => document.querySelector('#project:enabled')?.value === id, project);
    assert.equal(await tab.locator('.pub-error').count(), 0);

    // Arrows move a frame, and focus stays on the moved frame's arrow.
    const where = await order(tab);
    await tab.getByLabel('Move frame 1 down').click();
    await tab.waitForFunction(w => document.querySelector('.frame-where').innerText === w, where[1]);
    assert.deepEqual(await order(tab), [where[1], where[0], where[2]]);
    assert.equal(await tab.evaluate(() => document.activeElement.getAttribute('aria-label')), 'Move frame 2 down');
    await tab.keyboard.press('Shift+Tab'); await tab.keyboard.press('Enter'); // Move frame 2 up
    await tab.waitForFunction(w => document.querySelector('.frame-where').innerText === w, where[0]);
    assert.equal(await tab.evaluate(() => document.activeElement.getAttribute('aria-label')), 'Move frame 1 down', 'the first frame has no up arrow');
    // Dragging a picture onto the top half of another frame puts it before that one.
    await tab.setViewportSize({width: 1280, height: 2400}); // both frames on screen: the mouse cannot scroll while it drags
    // Step by step: dragTo sends no drag events in an extension page.
    const from = await tab.locator('.frame-img').nth(2).boundingBox(), to = await tab.locator('.frame-img').nth(0).boundingBox();
    await tab.mouse.move(from.x + 50, from.y + 50); await tab.mouse.down();
    await tab.mouse.move(from.x + 60, from.y + 40, {steps: 5}); await tab.mouse.move(to.x + 40, to.y + 10, {steps: 10}); await tab.mouse.up();
    await tab.waitForFunction(w => document.querySelector('.frame-where').innerText === w, where[2]);
    assert.deepEqual(await order(tab), [where[2], where[0], where[1]]);
    await tab.setViewportSize({width: 1280, height: 900});
    await tab.getByLabel('Move frame 1 down').click(); await tab.getByLabel('Move frame 2 down').click();
    await tab.waitForFunction(w => document.querySelectorAll('.frame-where')[2]?.innerText === w, where[2]);
    assert.deepEqual(await order(tab), where);

    // ✕ and Clear series act at once, with Undo.
    // Focus goes to the next frame's ✕, to Undo, and back to what Undo brought back.
    const focused = () => tab.evaluate(() => document.activeElement.getAttribute('aria-label') || document.activeElement.textContent.trim());
    await tab.getByLabel('Remove frame 2').click();
    await tab.getByText('Frame 2 removed', {exact: true}).waitFor();
    assert.equal(await tab.locator('.frame').count(), 2);
    assert.equal(await badge(), '2');
    assert.equal(await focused(), 'Remove frame 2', 'focus moves to the next frame\'s ✕');
    if (shots('removed')) await tab.screenshot({path: shots('removed')});
    await tab.getByRole('button', {name: 'Undo', exact: true}).click();
    await tab.waitForFunction(() => document.querySelectorAll('.frame').length === 3);
    assert.deepEqual(await order(tab), where, 'Undo puts the frame back in its place');
    assert.equal(await focused(), 'Remove frame 2', 'focus is on the frame Undo brought back');
    await tab.getByRole('button', {name: 'Clear series', exact: true}).click();
    await tab.getByText('Series cleared · 3 frames', {exact: true}).waitFor();
    await tab.getByRole('heading', {name: 'No frames yet', exact: true}).waitFor();
    assert.equal(await badge(), '');
    assert.equal(await focused(), 'Undo', 'with nothing left, focus is on Undo');
    await tab.getByRole('button', {name: 'Undo', exact: true}).click();
    await tab.waitForFunction(() => document.querySelectorAll('.frame').length === 3);
    assert.deepEqual(await order(tab), where);
    assert.equal(await focused(), 'Clear series');
    assert.equal(await tab.getByLabel('Caption of frame 3').inputValue(), 'Stage menu open');

    // Widths, themes and Text size.
    for (const [w, scheme, text] of [[1280, 'light', 'default'], [1280, 'dark', 'default'], [390, 'light', 'default'], [390, 'dark', 'larger']]) {
      const label = `${w}-${scheme}-${text}`;
      await tab.setViewportSize({width: w, height: 844});
      await tab.emulateMedia({colorScheme: scheme});
      await tab.evaluate(t => { if (t === 'larger') document.documentElement.dataset.textSize = 'larger'; else delete document.documentElement.dataset.textSize; }, text);
      await noSideways(tab, label);
      await hitTargets(tab, `series tab ${label}`);
      if (shots(label)) await tab.screenshot({path: shots(label), fullPage: w < 700});
    }
    await tab.setViewportSize({width: 1280, height: 900});
    await tab.emulateMedia({colorScheme: 'light'});
    await tab.evaluate(() => delete document.documentElement.dataset.textSize);

    // Disconnected and connected again elsewhere: the tab reads what is saved, not what it had.
    const saved = await sw.evaluate(() => chrome.storage.local.get(['key', 'refresh']));
    await sw.evaluate(() => chrome.storage.local.remove(['key', 'refresh']));
    await tab.getByRole('heading', {name: 'Connect to publish', exact: true}).waitFor();
    await sw.evaluate(d => chrome.storage.local.set(d), saved);
    await tab.getByRole('button', {name: 'Publish series', exact: true}).waitFor();

    // Over the server's file limit Publish series is off and the line says so.
    await ctx.route(at('/api/v1/me'), async route => {
      const answer = await (await route.fetch()).json();
      return route.fulfill({json: {...answer, limits: {...answer.limits, max_file_bytes: 1000}}});
    });
    await tab.reload();
    await tab.locator('#project:enabled').waitFor();
    assert(await tab.getByRole('button', {name: 'Publish series', exact: true}).isDisabled());
    assert.match(await tab.locator('#sizes').innerText(), /^Over the 1000 B limit for one file: remove frames to publish\. 3 frames · [\d.]+ KB of 1000 B$/);
    await ctx.unroute(at('/api/v1/me'));
    await tab.reload();
    await tab.locator('#project:enabled').waitFor();

    // Publishing, routed: a refusal (1), a failure on the way that reaches no server (2), a lost answer
    // (3) and its Retry (4), during which a frame is added elsewhere.
    const keys = [], error = () => tab.locator('.pub-error').innerText();
    const late = () => sw.evaluate(async () => {
      const c = new OffscreenCanvas(64, 40); c.getContext('2d').fillRect(8, 8, 20, 20);
      await Series.add({image: await c.convertToBlob({type: 'image/png'}), title: 'Late', url: 'https://crm.example.com/late'});
    });
    await ctx.route(at('/api/v1/artifacts'), async route => {
      if (route.request().method() !== 'POST') return route.continue();
      keys.push(route.request().headers()['idempotency-key']);
      if (keys.length === 1) return route.fulfill({status: 507, json: {error: 'quota_exceeded', message: 'over quota'}});
      if (keys.length === 2) return route.abort('failed');
      if (keys.length === 3) { await route.fetch(); return route.abort('failed'); }
      await late();
      return route.continue();
    });
    const before = (await (await api('GET', '/api/v1/artifacts')).json()).length;
    await tab.getByLabel('Title', {exact: true}).fill('CRM deals: current screens');
    // A refusal a Retry would only repeat: its own next step, no Retry. The space is the project's agent's.
    await tab.locator('#project').selectOption(shared);
    await tab.getByRole('button', {name: 'Publish series', exact: true}).click();
    await tab.locator('.pub-error').waitFor();
    assert.equal(await error(), `Could not publish the series. The space of ${other} is full: delete some of its files and try again.`);
    assert.equal(await tab.getByRole('button', {name: 'Retry', exact: true}).count(), 0);
    await tab.locator('#project').selectOption(project);
    // A failure on the way: the red line and Retry, the series kept.
    await tab.getByRole('button', {name: 'Publish series', exact: true}).click();
    await tab.getByRole('button', {name: 'Retry', exact: true}).waitFor();
    assert.equal(await error(), 'Could not publish the series. Check the connection and try again.');
    assert.equal(await tab.locator('.frame').count(), 3, 'the series stays');
    assert.notEqual(keys[1], keys[0], 'a refused upload\'s file is built again, with a new key');
    // A caption changed after it: Retry gives way to Publish series, a new file with the caption.
    await tab.getByLabel('Caption of frame 1').fill('Deals list');
    await tab.getByLabel('Caption of frame 1').blur();
    await tab.getByRole('button', {name: 'Publish series', exact: true}).click();
    await tab.getByRole('button', {name: 'Retry', exact: true}).waitFor();
    assert.notEqual(keys[2], keys[1], 'a changed series is a new request');
    // The lost answer: Retry in another minute is the same request (the name is kept, not made again).
    await tab.waitForTimeout(61000 - (Date.now() % 60000));
    await tab.getByRole('button', {name: 'Retry', exact: true}).click();
    await tab.getByRole('heading', {name: 'Published', exact: true}).waitFor({timeout: 15000});
    await ctx.unroute(at('/api/v1/artifacts'));
    assert.equal(await tab.locator('.published .st').innerText(), `${agent} · CRM redesign`);
    assert.equal(keys.length, 4);
    assert.equal(keys[3], keys[2], 'Retry sends the same Idempotency-Key');
    const list = await (await api('GET', '/api/v1/artifacts')).json();
    assert.equal(list.length, before + 1, 'one file, not two');
    assert.equal(await tab.locator('#link').inputValue(), list.find(a => !a.agent && a.title === 'CRM deals: current screens').url);
    // The frame added while publishing is not in the file and stays, with Published above the form.
    await tab.waitForFunction(() => document.querySelectorAll('.frame').length === 1);
    assert.deepEqual(await order(tab), ['Late · https://crm.example.com/late']);
    assert.equal(await badge(), '1', 'publishing removes only the frames it sent');
    assert.match(await tab.locator('.published .cap').innerText(), /1 frame added while publishing stays for a new series\.$/);
    assert(await tab.getByRole('button', {name: 'Publish series', exact: true}).isEnabled());
    await hitTargets(tab, 'published, a frame left');
    if (shots('published-left')) await tab.screenshot({path: shots('published-left')});
    await tab.getByRole('button', {name: 'Clear series', exact: true}).click();
    await tab.locator('.series.done').waitFor();
    assert.equal(await badge(), '');
    if (shots('published')) await tab.screenshot({path: shots('published')});
    await hitTargets(tab, 'published');

    // The file: three frames named Frame N, their data for an agent, no query in an address.
    const file = list.find(a => !a.agent && a.title === 'CRM deals: current screens');
    const html = await (await api('GET', `/api/v1/artifacts/${file.id}/content`)).text();
    assert.deepEqual([...html.matchAll(/<img alt="(Frame \d)" style="display:block" src="data:image\/png;base64,/g)].map(m => m[1]), ['Frame 1', 'Frame 2', 'Frame 3']);
    const data = JSON.parse(html.match(/<script type="application\/json" id="series">(.*?)<\/script>/s)[1]);
    assert.deepEqual(data.frames.map(f => f.url), where.map(w => w.split(' · ').pop()));
    assert.equal(data.frames[2].caption, 'Stage menu open');
    assert.equal(data.frames[0].caption, 'Deals list');
    assert(html.includes('<b>1. Deals list</b>') && !html.includes('Late'));
    assert(!html.includes('secret'), 'no query in the file');

    // A pin on a frame names it: the comment's anchor is the image.
    const viewer = watch(await ctx.newPage());
    await viewer.setViewportSize({width: 1366, height: 900});
    await viewer.goto(file.url);
    const frame = viewer.frameLocator('main iframe');
    await frame.locator('img[alt="Frame 2"]').waitFor();
    await viewer.keyboard.press('c');
    await frame.locator('img[alt="Frame 2"]').click({position: {x: 60, y: 40}});
    await viewer.getByRole('textbox', {name: 'Comment', exact: true}).fill('Why is the filter reset?');
    let submitted;
    await viewer.route('**/drafts', async route => {
      if (route.request().method() !== 'POST') return route.continue();
      submitted = route.request().postDataJSON();
      return route.fulfill({status: 500, body: '{}'});
    });
    await viewer.getByRole('button', {name: 'Add', exact: true}).click();
    for (let i = 0; i < 50 && !submitted; i++) await viewer.waitForTimeout(100);
    assert.equal(submitted?.anchor?.type, 'element');
    assert.equal(submitted.anchor.text, 'Frame 2');
    await viewer.close();

    // A series holds 100 frames: the 101st is refused with "!" on the icon, and an Undo past 100 brings
    // back what fits and says what did not.
    await sw.evaluate(async () => {
      const c = new OffscreenCanvas(32, 20); c.getContext('2d').fillRect(2, 2, 8, 8);
      const image = await c.convertToBlob({type: 'image/png'});
      for (let i = 0; i < Series.MAX_FRAMES; i++) await Series.add({image, title: `Screen ${i + 1}`, url: 'https://crm.example.com/x'});
    });
    await tab.waitForFunction(() => document.querySelectorAll('.frame').length === 100, null, {timeout: 30000});
    const full = sw.evaluate(async id => addFrame(await chrome.tabs.get(id)), target);
    await new Promise(r => setTimeout(r, 300));
    assert.equal(await badge(), '!');
    assert.deepEqual(await full, {ok: false, why: 'full'});
    assert.equal(await badge(), '100');
    await tab.getByLabel('Remove frame 100').click();
    await tab.getByText('Frame 100 removed', {exact: true}).waitFor();
    await late();
    await tab.getByRole('button', {name: 'Undo', exact: true}).click();
    await tab.getByText('A series holds at most 100 frames: 1 frame not brought back.', {exact: true}).waitFor();
    assert.equal(await count(), 100);
    await sw.evaluate(() => Series.clear());
    await tab.getByRole('heading', {name: 'No frames yet', exact: true}).waitFor();

    // The popup without a series is the screenshot popup again.
    p = await popup();
    await p.getByRole('heading', {name: 'Publish screenshot', exact: true}).waitFor();
    await p.close();
    await tab.close();
    assert.deepEqual(stopped, []);
    console.log('extension series: OK');
  } finally { await ctx.close(); loopback.close(); site.close(); }
})().catch(e => { console.error(e); process.exit(1); });
