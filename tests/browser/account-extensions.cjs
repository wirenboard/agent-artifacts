// Disposable HTTPS loopback fixture only (agent-connect-fixture.py): FIXTURE_JSON, CHROME,
// NODE_PATH; optional SHOTS directory and WIDTHS (default 320,1280). Start the fixture with and
// without AA_EXTENSION_URL=https://get.example/ext and set EXTENSION_URL to the same value (or leave
// it unset) to check both states of Set up the extension and of the hidden section.
// Google is simulated; no real account is used.
// Plays the extension: sign-in at /oauth/authorize with its Chrome redirect address (the
// request to that address is answered here), the code exchange, then /account.
const assert = require('node:assert/strict');
const crypto = require('node:crypto');
const fs = require('node:fs');
const path = require('node:path');
const { chromium } = require('playwright-core');
const fixture = JSON.parse(fs.readFileSync(process.env.FIXTURE_JSON));
const base = new URL(fixture.base);
assert.equal(base.hostname, '127.0.0.1');
const at = route => new URL(route, base).href;
const b64url = buf => buf.toString('base64').replace(/\+/g, '-').replace(/\//g, '_').replace(/=+$/, '');
const SCALE = {normal: 1, larger: 1.3};
const REDIRECT = 'https://ndianfncllmhgafjpfoigihmghbjdoaj.chromiumapp.org/cb';
const link = process.env.EXTENSION_URL;
const widths = (process.env.WIDTHS || '320,1280').split(',').map(Number);

async function shot(p, label) {
  assert(await p.evaluate(() => document.documentElement.scrollWidth <= innerWidth), `${label}: no sideways scroll`);
  if (process.env.SHOTS) await p.screenshot({fullPage: true, path: path.join(process.env.SHOTS, `extension-${label}.png`)});
}

// The row's button as the account's other rows draw it: 32 px before Text scaling,
// reaching 44 px by hit testing, and with the keyboard's outline when focused.
async function rowButton(button, scale) {
  await button.scrollIntoViewIfNeeded();
  const box = await button.evaluate((el, scale) => {
    const r = el.getBoundingClientRect(), x = r.left + r.width / 2, y = r.top + r.height / 2;
    return {h: r.height, hit: [[x, r.top - 6 * scale], [x, r.bottom + 6 * scale]]
      .every(([px, py]) => el.contains(document.elementFromPoint(px, py)))};
  }, scale);
  assert(Math.abs(box.h - 32 * scale) < 1 && box.hit, JSON.stringify(box));
  await button.focus();
  const focus = await button.evaluate(el => ({outline: getComputedStyle(el).outlineStyle, active: el === document.activeElement}));
  assert(focus.active && focus.outline === 'solid', JSON.stringify(focus));
}

async function connect(ctx, p, label, scale) {
  const verifier = b64url(crypto.randomBytes(48));
  const state = b64url(crypto.randomBytes(12));
  const url = new URL('/oauth/authorize', base);
  for (const [k, v] of Object.entries({response_type: 'code', client_id: 'artifacts-extension', redirect_uri: REDIRECT, state,
    code_challenge: b64url(crypto.createHash('sha256').update(verifier).digest()), code_challenge_method: 'S256'})) {
    url.searchParams.set(k, v);
  }
  // The form may go to the extension's origin: its CSP allows it, so this request is made.
  const arrived = new Promise(resolve => ctx.route('https://*.chromiumapp.org/**', route => {
    resolve(route.request().url());
    return route.fulfill({status: 200, contentType: 'text/plain', body: 'extension'});
  }));
  await p.goto(url.href);
  await p.getByRole('button', {name: 'Sign in with Google', exact: true}).click();
  await p.getByRole('heading', {name: 'Connect the extension?', exact: true}).waitFor();
  assert.equal(await p.getByLabel('Agent name').count(), 0);
  assert(await p.getByText('person@company.example', {exact: true}).isVisible());
  const action = p.getByRole('button', {name: 'Connect extension', exact: true});
  assert(await action.evaluate(el => el.getBoundingClientRect().height) >= 32 * scale - 1);
  await shot(p, `consent-${label}`);
  await action.focus();
  await p.keyboard.press('Enter');
  const back = new URL(await arrived);
  assert.equal(back.origin + back.pathname, REDIRECT);
  assert.equal(back.searchParams.get('state'), state);
  const token = await ctx.request.post(at('/oauth/token'), {form: {grant_type: 'authorization_code',
    code: back.searchParams.get('code'), redirect_uri: REDIRECT, client_id: 'artifacts-extension', code_verifier: verifier}});
  const body = await token.json();
  assert.equal(body.account_key, true);
  assert.equal(body.agent, undefined);
  return body.access_token;
}

(async () => {
  const browser = await chromium.launch({executablePath: process.env.CHROME});
  try {
    for (const width of widths) for (const colorScheme of ['light', 'dark']) for (const size of Object.keys(SCALE)) {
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
      try {
        const key = await connect(ctx, p, label, scale);
        await p.goto(at('/account'));
        const getLink = p.getByRole('link', {name: 'Get the extension', exact: true});
        const section = p.locator('section[aria-labelledby="account-extensions"]');
        await section.getByRole('heading', {name: 'Extensions', exact: true}).waitFor();
        const setup = p.locator('#extension-setup');
        if (link) {
          // Set up the extension follows the list, folded while an extension is connected.
          assert.equal(await setup.evaluate(d => d.open), false, 'folded with an extension connected');
          assert(await setup.evaluate(el => el.getBoundingClientRect().top > el.closest('section').querySelector('ul > li').getBoundingClientRect().bottom), 'the steps follow the list');
          await setup.locator('summary').focus(); // by keyboard: a mouse click would drop the focus ring checked below
          await p.keyboard.press('Enter');
          assert.equal(await setup.evaluate(d => d.open), true, 'Enter on the summary opens the steps');
          assert.equal(await getLink.getAttribute('href'), link);
          assert.equal(await getLink.getAttribute('target'), '_blank');
          assert.match(await getLink.getAttribute('rel'), /noopener/);
          assert.equal(await p.locator('#extension-server').inputValue(), base.host);
          await p.getByRole('button', {name: 'Copy server', exact: true}).waitFor();
          await setup.locator('summary').focus();
          await p.keyboard.press('Enter'); // folded again for the row checks and the screenshot
        } else assert.equal(await setup.count(), 0);
        assert.match(await section.locator('.account-item').innerText(), /^Agent Artifacts for Chrome\s+Connected /);
        const order = await p.evaluate(() => [...document.querySelectorAll('h2.sec')].map(h => h.textContent.trim()));
        assert(order.indexOf('Agent keys') + 1 === order.indexOf('Extensions'), order.join());
        await shot(p, `account-${label}`);
        const disconnect = p.getByRole('button', {name: 'Disconnect Agent Artifacts for Chrome', exact: true});
        await rowButton(disconnect, scale);
        const rowBox = await section.locator('ul > li').evaluate(el => {
          const r = el.getBoundingClientRect(), b = el.querySelector('button').getBoundingClientRect();
          return b.right <= r.right + 1 && innerWidth >= document.documentElement.scrollWidth;
        });
        assert(rowBox, 'the action stays inside the row');

        // Keyboard: Enter on the focused Disconnect revokes at once, no confirmation.
        await p.keyboard.press('Enter');
        await p.waitForURL(at('/account?disconnected=1'));
        const toast = p.getByText('Extension disconnected.', {exact: true});
        await toast.waitFor();
        const place = await toast.evaluate(el => {
          const box = el.closest('.toast-box').getBoundingClientRect();
          return {center: (box.left + box.right) / 2, width: innerWidth, bottom: box.bottom,
            heading: document.querySelector('.account-page h1').getBoundingClientRect().top};
        });
        assert(Math.abs(place.center - place.width / 2) < 2 && place.bottom <= place.heading, JSON.stringify(place));
        if (link) {
          assert.equal(await section.locator('p.empty').innerText(), 'No extensions connected.');
          assert.equal(await setup.evaluate(d => d.open), true, 'open with no extension connected');
          assert.equal(await getLink.getAttribute('href'), link);
        } else assert.equal(await section.count(), 0);
        assert.equal(await p.getByRole('button', {name: /^Disconnect/}).count(), 0);
        await shot(p, `disconnected-${label}`);
        const refreshed = await ctx.request.post(at('/oauth/token'), {form: {grant_type: 'refresh_token', refresh_token: key}});
        assert.equal((await refreshed.json()).error, 'invalid_grant');
        await toast.waitFor({state: 'hidden'});
        assert.deepEqual(errors, []);
        console.log(`${label}: consent, account key, Extensions row and keyboard Disconnect OK`);
      } finally { await ctx.close(); }
    }
  } finally { await browser.close(); }
})().catch(e => { console.error(e); process.exitCode = 1; });
