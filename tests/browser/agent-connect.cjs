// Disposable HTTPS loopback fixture only (agent-connect-fixture.py): FIXTURE_JSON, CHROME,
// NODE_PATH; optional SHOTS directory, WIDTHS and SIZES (normal, large: the default, larger;
// storing "large" is the same as none).
// Google is simulated; no real account is used.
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
const SCALE = {normal: 1, large: 1.15, larger: 1.3};
const PATTERN = String.raw`\s*[A-Za-z0-9_\-][A-Za-z0-9_.\-\s]*`;
const HINT = 'Use up to 64 Latin letters, numbers, dots, hyphens or underscores. Spaces become hyphens.';
const REFUSED = `This agent name cannot be used. ${HINT}`;
const run = crypto.randomBytes(3).toString('hex');  // names stay new when the fixture is reused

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

// The browser's own check: the rule as a pattern, spaces allowed.
async function browserRule(field) {
  assert.equal(await field.getAttribute('pattern'), PATTERN);
  assert.equal(await field.getAttribute('title'), HINT);
  assert.equal(await field.getAttribute('maxlength'), '64');
  for (const [value, valid] of [['Claude Code Work', true], [' x.y_z ', true], ['bad name!', false],
    ['Агент', false], ['.hidden', false]]) {
    await field.fill(value);
    assert.equal(await field.evaluate(el => el.validity.valid), valid, value);
  }
}

// A refused name's note under the field: tied to it, as wide, 4 px under it,
// a calm --tint plate with --fg text at 4.5:1 or more on the page, and the
// field marked and focused. CONTRAST=1 prints the measured ratio.
async function fieldNote(p, scale, text, label) {
  await p.locator('#agent-name-note', {hasText: text}).waitFor();
  const note = await p.evaluate(() => {
    const field = document.getElementById('agent-name'), note = document.getElementById('agent-name-note');
    const f = field.getBoundingClientRect(), n = note.getBoundingClientRect(), s = getComputedStyle(note);
    const probe = document.body.appendChild(document.createElement('div'));
    probe.style.background = 'var(--tint)';
    probe.style.color = 'var(--fg)';
    const want = getComputedStyle(probe), bg = want.backgroundColor, fg = want.color;
    probe.remove();
    // The plate as drawn: the translucent tint over the page, then the text on it.
    const paint = (...colours) => {
      const ctx = document.createElement('canvas').getContext('2d', {willReadFrequently: true});
      for (const colour of colours) { ctx.fillStyle = colour; ctx.fillRect(0, 0, 1, 1); }
      return [...ctx.getImageData(0, 0, 1, 1).data].slice(0, 3);
    };
    const plate = paint(getComputedStyle(document.body).backgroundColor, s.backgroundColor), ink = paint(s.color);
    const lum = rgb => rgb.map(v => v / 255).map(v => v <= 0.04045 ? v / 12.92 : ((v + 0.055) / 1.055) ** 2.4)
      .reduce((sum, v, i) => sum + v * [0.2126, 0.7152, 0.0722][i], 0);
    const [hi, lo] = [lum(plate), lum(ink)].sort((a, b) => b - a);
    const contrast = Math.round((hi + 0.05) / (lo + 0.05) * 100) / 100;
    const hex = rgb => rgb.map(v => v.toString(16).padStart(2, '0')).join('');
    const action = field.form.querySelector('button[type="submit"]').getBoundingClientRect();
    return {gap: n.top - f.bottom, dw: n.width - f.width, dx: n.left - f.left, under: action.top - n.bottom,
      bg: s.backgroundColor === bg, fg: s.color === fg, radius: s.borderTopLeftRadius, font: s.fontSize,
      visible: !note.hidden && n.height > 0, text: note.textContent, narrow: innerWidth <= 640,
      describedby: field.getAttribute('aria-describedby'), invalid: field.getAttribute('aria-invalid'),
      focused: document.activeElement === field,
      plate: hex(plate), ink: hex(ink), contrast};
  });
  if (process.env.CONTRAST) console.log(`${label}: field note #${note.ink} on #${note.plate}, ${note.contrast}:1`);
  const detail = JSON.stringify(note);
  assert(note.visible && note.text === text, detail);
  assert(Math.abs(note.gap - 4 * scale) < 1 && Math.abs(note.dw) < 1 && Math.abs(note.dx) < 1, detail);
  assert(note.under >= 0, detail);
  assert(note.bg && note.fg && note.radius === '10px' && note.font === (note.narrow ? '15px' : '14px'), detail);
  assert(note.describedby === 'agent-name-note' && note.invalid === 'true' && note.focused, detail);
  assert(note.contrast >= 4.5, detail);
}

// Keyboard focus is drawn: the button's 2 px outline (Text's zoom snaps it to
// whole device pixels, so 1.74 at 1.15), the field's ring.
async function focusShown(locator, label) {
  const focus = await locator.evaluate(el => {
    const s = getComputedStyle(el);
    return {active: el === document.activeElement, outline: s.outlineStyle, width: parseFloat(s.outlineWidth),
      ring: s.boxShadow};
  });
  assert(focus.active && (focus.outline === 'solid' && focus.width >= 1.5 || focus.ring !== 'none'),
    `${label}: ${JSON.stringify(focus)}`);
}

(async () => {
  const browser = await chromium.launch({executablePath: process.env.CHROME});
  const widths = (process.env.WIDTHS || '380,1280').split(',').map(Number);
  const sizes = (process.env.SIZES || 'normal,large,larger').split(',');
  assert(sizes.every(size => size in SCALE));
  let n = 0;
  try {
    for (const width of widths) for (const colorScheme of ['light', 'dark']) for (const size of sizes) {
      const label = `${width}-${colorScheme}-${size}`;
      const scale = SCALE[size];
      const ctx = await browser.newContext({viewport: {width, height: 800}, colorScheme, isMobile: width < 900,
        hasTouch: width < 900, ignoreHTTPSErrors: true});
      await ctx.addInitScript(({origin, size}) => {
        if (window === window.top && location.origin === origin) localStorage.setItem('agent-artifacts:text-size', size);
      }, {origin: base.origin, size});
      const p = await ctx.newPage();
      p.setDefaultTimeout(6500);
      const errors = [];
      p.on('pageerror', e => errors.push(e.message));
      p.on('console', m => { if (/pattern/i.test(m.text())) errors.push(m.text()); });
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
        assert.equal(await p.locator('#agent-name-note').isVisible(), false);
        assert.equal(await field.getAttribute('aria-invalid'), null);
        await shot(p, label);
        await browserRule(field);

        // The browser stops a name with other characters: nothing is sent.
        await field.fill('bad name!');
        await connect.press('Enter');
        await p.waitForTimeout(200);
        assert.equal(new URL(p.url()).pathname, '/account/agents/connect');
        assert(await field.evaluate(el => el === document.activeElement && el.validity.patternMismatch));
        assert.equal(h.answers.length, 0);

        // A browser that does not check: the server's note under the field.
        await p.locator('form.account-form').evaluate(form => { form.noValidate = true; });
        await field.fill('Агент Claude');
        await connect.press('Enter');
        await fieldNote(p, scale, REFUSED, label);
        assert.equal(await field.inputValue(), 'Агент-Claude');
        await focusShown(field, `${label}: the name`);
        assert.equal(h.answers.length, 0);
        await shot(p, `${label}-error`);

        // Keyboard only: name, then Connect agent, then Cancel.
        await p.keyboard.press('Tab');
        await focusShown(connect, `${label}: Tab to Connect agent`);
        await p.waitForTimeout(250);  // the field's focus ring fades out
        await shot(p, `${label}-error-button-focus`);
        await p.keyboard.press('Tab');
        assert.equal(await p.evaluate(() => document.activeElement.textContent), 'Cancel');

        // Runs of spaces and hyphens become one hyphen; the helper gets that name.
        const name = `Fixture - ${run}  ${label}`, issuedName = `Fixture-${run}-${label}`;
        await field.fill(name);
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
        assert.equal(body.agent, issuedName);
        const me = await ctx.request.get(at('/api/v1/me'), {headers: {Authorization: `Bearer ${body.access_token}`}});
        assert.equal((await me.json()).name, issuedName);

        // Cancel goes back to the helper with access_denied; nothing is created.
        const second = request(h.redirect);
        await p.goto(second.url);
        await p.getByRole('heading', {name: 'Connect an agent?', exact: true}).waitFor();
        await p.getByRole('link', {name: 'Cancel', exact: true}).click();
        await p.waitForURL(url => url.href.startsWith(h.redirect));
        assert.deepEqual(h.answers[1], {error: 'access_denied', state: second.state});

        // Create key, with its script: the same rule and the same note.
        await p.goto(at('/account'));
        await p.getByText('Add an agent', {exact: true}).click();
        const keyName = p.getByLabel('Agent name', {exact: true});
        const create = p.getByRole('button', {name: 'Create key', exact: true});
        await browserRule(keyName);
        await keyName.fill(name);  // taken: the agent just connected
        await create.click();
        await fieldNote(p, scale, 'This agent name is not available. Check Agent keys or choose another name.', label);
        assert.equal(await keyName.inputValue(), issuedName);  // the name as the server checked it
        assert.equal(await p.locator('[data-key-status]').isVisible(), false);
        await p.locator('form[data-account-issue]').evaluate(form => { form.noValidate = true; });
        await keyName.fill('Агент');
        await create.click();
        await fieldNote(p, scale, REFUSED, label);
        await shot(p, `${label}-create-key-error`);
        // A refusal not about the name (a full account): the panel's status line; the name note goes.
        const full = 'This account already has the maximum number of agents.';
        await p.route('**/account/agents/key', route => route.fulfill({status: 409, contentType: 'application/json',
          body: JSON.stringify({message: full})}));
        await keyName.fill(`Worker ${run} ${label}`);
        await create.click();
        await p.locator('[data-key-status]', {hasText: full}).waitFor();
        assert.equal(await p.locator('#agent-name-note').isVisible(), false);
        assert.equal(await keyName.getAttribute('aria-invalid'), null);
        assert.equal(await keyName.getAttribute('aria-describedby'), null);
        await p.unroute('**/account/agents/key');
        await keyName.fill(`Worker ${run} ${label}`);
        await create.click();
        await p.getByRole('button', {name: 'Copy setup', exact: true}).waitFor();
        assert.equal(await p.locator('[data-issued-name]').textContent(), `Worker-${run}-${label}`);
        assert.equal(await p.locator('#agent-name-note').isVisible(), false);
        assert.equal(await keyName.getAttribute('aria-invalid'), null);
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
