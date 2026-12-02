// Disposable HTTPS loopback fixture only (agent-connect-fixture.py): FIXTURE_JSON, CHROME,
// NODE_PATH; optional SHOTS directory. Google is simulated; no real account is used.
// Plays the credential helper: a loopback listener, PKCE, the code exchange.
const assert = require('node:assert/strict');
const crypto = require('node:crypto');
const fs = require('node:fs');
const http = require('node:http');
const path = require('node:path');
const { chromium } = require('playwright-core');
const fixture = JSON.parse(fs.readFileSync(process.env.FIXTURE_JSON));
const base = new URL(fixture.base);
assert.equal(base.protocol, 'https:');
assert.equal(base.hostname, '127.0.0.1');
const at = route => new URL(route, base).href;
const b64url = buf => buf.toString('base64').replace(/\+/g, '-').replace(/\//g, '_').replace(/=+$/, '');

function helper() {
  const answers = [];
  const server = http.createServer((req, res) => {
    const url = new URL(req.url, 'http://127.0.0.1');
    if (url.pathname === '/callback') answers.push(Object.fromEntries(url.searchParams));
    res.writeHead(url.pathname === '/callback' ? 200 : 404, {'Content-Type': 'text/plain'});
    res.end('helper');
  });
  return new Promise(resolve => server.listen(0, '127.0.0.1', () => resolve({
    server, answers, redirect: `http://127.0.0.1:${server.address().port}/callback`})));
}

function request(redirect) {
  const verifier = b64url(crypto.randomBytes(48));
  const challenge = b64url(crypto.createHash('sha256').update(verifier).digest());
  const state = b64url(crypto.randomBytes(12));
  const url = new URL('/oauth/authorize', base);
  for (const [k, v] of Object.entries({response_type: 'code', client_id: 'artifacts-cli', redirect_uri: redirect,
    state, code_challenge: challenge, code_challenge_method: 'S256'})) url.searchParams.set(k, v);
  return {url: url.href, verifier, state};
}

async function shot(p, label) {
  assert(await p.evaluate(() => document.documentElement.scrollWidth <= innerWidth), `${label}: no sideways scroll`);
  if (process.env.SHOTS) await p.screenshot({fullPage: true, path: path.join(process.env.SHOTS, `agent-connect-${label}.png`)});
}

async function geometry(locator) {
  return locator.evaluate(el => {
    const r = el.getBoundingClientRect(), s = getComputedStyle(el);
    return {h: r.height, w: r.width, font: s.fontSize, radius: s.borderTopLeftRadius, right: r.right};
  });
}

(async () => {
  const browser = await chromium.launch({executablePath: process.env.CHROME});
  const widths = (process.env.WIDTHS || '380,1280').split(',').map(Number);
  let n = 0;
  try {
    for (const width of widths) for (const colorScheme of ['light', 'dark']) for (const size of ['normal', 'larger']) {
      const label = `${width}-${colorScheme}-${size}`;
      const scale = size === 'larger' ? 1.3 : 1;
      const ctx = await browser.newContext({viewport: {width, height: 800}, colorScheme, isMobile: width < 900,
        hasTouch: width < 900, ignoreHTTPSErrors: true});
      await ctx.addInitScript(({origin, size}) => {
        if (window === window.top && location.origin === origin) localStorage.setItem('agent-artifacts:text-size', size);
      }, {origin: base.origin, size});
      const p = await ctx.newPage();
      p.setDefaultTimeout(6500);
      const errors = [];
      p.on('pageerror', e => errors.push(e.message));
      const h = await helper();
      try {
        const first = request(h.redirect);
        await p.goto(first.url);
        await p.getByRole('button', {name: 'Sign in with Google', exact: true}).click();
        await p.getByRole('heading', {name: 'Connect an agent?', exact: true}).waitFor();
        assert.equal(new URL(p.url()).pathname, '/account/agents/connect');
        await p.getByText('person@company.example', {exact: true}).waitFor();
        const field = p.getByLabel('Agent name', {exact: true});
        const fieldBox = await geometry(field);
        assert(Math.abs(fieldBox.h - 40 * scale) < 1, JSON.stringify(fieldBox));
        assert.equal(fieldBox.font, '16px');
        assert.equal(fieldBox.radius, '10px');
        const connect = p.getByRole('button', {name: 'Connect agent', exact: true});
        const buttonBox = await geometry(connect);
        assert(buttonBox.h >= 32 * scale - 1, JSON.stringify(buttonBox));
        await shot(p, label);

        // Keyboard only: name, then Connect agent, then Cancel. The first run also
        // submits a bad name: the page keeps it and the helper gets nothing.
        const name = `fixture-${label}`;
        await field.focus();
        await field.fill(n === 0 ? 'bad name!' : name);
        await p.keyboard.press('Tab');
        assert(await connect.evaluate(el => el === document.activeElement), `${label}: Tab reaches Connect agent`);
        await p.keyboard.press('Tab');
        assert.equal(await p.evaluate(() => document.activeElement.textContent), 'Cancel');
        if (n === 0) {
          await connect.press('Enter');
          await p.getByRole('status').waitFor();
          assert.equal(await field.inputValue(), 'bad name!');
          assert(await field.evaluate(el => el === document.activeElement), 'focus returns to the name');
          assert.equal(h.answers.length, 0);
          await shot(p, `${label}-error`);
          await field.fill(name);
        }
        await connect.focus();
        await p.keyboard.press('Enter');
        await p.waitForURL(url => url.href.startsWith(h.redirect));
        assert.equal(h.answers.length, 1);
        const answer = h.answers[0];
        assert.equal(answer.state, first.state);
        const token = await ctx.request.post(at('/oauth/token'), {form: {grant_type: 'authorization_code',
          code: answer.code, redirect_uri: h.redirect, client_id: 'artifacts-cli', code_verifier: first.verifier}});
        assert.equal(token.status(), 200);
        const body = await token.json();
        assert.equal(body.agent, name);
        const me = await ctx.request.get(at('/api/v1/me'), {headers: {Authorization: `Bearer ${body.access_token}`}});
        assert.equal((await me.json()).name, name);

        // Cancel goes back to the helper with access_denied; nothing is created.
        const second = request(h.redirect);
        await p.goto(second.url);
        await p.getByRole('heading', {name: 'Connect an agent?', exact: true}).waitFor();
        await p.getByRole('link', {name: 'Cancel', exact: true}).click();
        await p.waitForURL(url => url.href.startsWith(h.redirect));
        assert.deepEqual(h.answers[1], {error: 'access_denied', state: second.state});
        assert.deepEqual(errors, []);
      } finally {
        h.server.close();
        await ctx.close();
      }
      n++;
    }
  } finally {
    await browser.close();
  }
  console.log(`agent-connect: ${n} combinations passed`);
})().catch(e => { console.error(e); process.exit(1); });
