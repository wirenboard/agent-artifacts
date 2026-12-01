// Synthetic Workspace viewer. Set FIXTURE_JSON from version-history-fixture.py
// and STATIC_DIR to this worktree's src/agent_artifacts/static.
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const { chromium } = require('playwright-core');
const fixture = JSON.parse(fs.readFileSync(process.env.FIXTURE_JSON));
const origin = 'https://app.example';

async function exercise(browser, width, colorScheme, size, mode) {
  const mobile = width === 320;
  const context = await browser.newContext({
    viewport: {width, height: 760}, colorScheme, isMobile: mobile, hasTouch: mobile,
  });
  const errors = [];
  let loads = 0;
  let loginReturn;
  const hasInput = mode === 'unsigned-input' || mode === 'unsigned-review';
  const review = mode === 'unsigned-review';
  let fault = hasInput ? null : mode;
  try {
    await context.addInitScript(({size, origin}) => {
      if (self === top && self.origin === origin) localStorage.setItem('agent-artifacts:text-size', size);
    }, {size, origin});
    await context.route('**/*', route => {
      const url = new URL(route.request().url());
      assert.equal(url.origin, origin);
      if (url.pathname === '/auth/login') {
        loginReturn = url.searchParams.get('return');
        return route.fulfill({contentType: 'text/html', body: '<h1>Sign in</h1>'});
      }
      if (url.pathname === fixture.stable) loads++;
      const reviewCall = ['/comments', '/drafts', '/review'].map(path => fixture.stable + path).includes(url.pathname);
      if (fault && reviewCall) {
        const error = fault === 'stale' ? 'workspace_session_changed' : 'unauthorized';
        return route.fulfill({status: fault === 'stale' ? 409 : 401, json: {error}});
      }
      const record = fixture.records[url.pathname];
      if (record) {
        let body = Buffer.from(record.body, 'base64');
        const headers = {...record.headers};
        if (review && url.pathname === fixture.stable) {
          body = body.toString().replace('<aside id="comments"', '<aside id="comments" data-review-state="closable"');
        }
        if (review && url.pathname === fixture.stable + '/comments') headers['x-review-state'] = 'closable';
        return route.fulfill({headers, body});
      }
      if (url.pathname.startsWith('/static/')) {
        return route.fulfill({path: path.join(process.env.STATIC_DIR, path.basename(url.pathname))});
      }
      return route.fulfill({status: 404});
    });
    const page = await context.newPage();
    page.on('pageerror', failure => errors.push(failure.message));
    await page.goto(origin + fixture.stable + (mode === 'stale' ? '#example' : ''));
    const field = page.getByRole('textbox', {name: review ? 'General comment, optional' : 'Comment', exact: true});
    if (review) {
      await page.locator('#sheet-strip .strip-text').tap();
      await page.getByRole('button', {name: /^Review drafts/}).tap();
      await field.fill('Keep this comment');
      fault = 'unsigned';
      await page.getByRole('button', {name: 'Send comments', exact: true}).tap();
    } else if (hasInput) {
      await page.locator('#sheet-strip .strip-text').tap();
      await page.getByRole('button', {name: 'Add comment', exact: true}).tap();
      if (await page.locator('#comments').getAttribute('data-pos') === 'strip') {
        await page.locator('#sheet-strip .strip-text').tap();
      }
      await page.getByRole('button', {name: '+ About the whole file', exact: true}).tap();
      await field.fill('Keep this comment');
      fault = 'unsigned';
      await page.locator('#sheet-foot .send').tap();
    }
    const notice = page.locator('#toast.on.session-notice');
    await notice.waitFor();
    assert.equal(await notice.evaluate(el => el.classList.contains('error')), false);
    const link = notice.getByRole('link');
    const text = mode === 'stale' ? 'Your sign-in changed.' : 'You’re signed out.';
    assert.equal(await notice.locator('#toast-text').textContent(),
      hasInput ? text + ' Copy any unsent text.' : text);
    assert.equal(await link.textContent(), mode === 'stale' ? 'Reload page' : 'Sign in');
    const geometry = await link.evaluate(el => {
      const style = getComputedStyle(el), hit = getComputedStyle(el, '::before'), rect = el.getBoundingClientRect();
      return {color: style.color, messageColor: getComputedStyle(document.getElementById('toast-text')).color,
        decoration: style.textDecorationLine, height: parseFloat(style.height),
        top: parseFloat(hit.top), bottom: parseFloat(hit.bottom), fits: rect.left >= 0 && rect.right <= innerWidth};
    });
    assert(geometry.fits && geometry.height - geometry.top - geometry.bottom >= 44);
    assert.equal(geometry.color, geometry.messageColor);
    assert.equal(geometry.decoration, 'underline');
    await page.clock.install();
    await page.clock.fastForward(11000);
    assert(await notice.isVisible());
    if (process.env.SHOTS && mode === 'unsigned' &&
        (mobile && colorScheme === 'dark' && size === 'larger' || !mobile && colorScheme === 'light' && size === 'normal')) {
      await page.screenshot({path: path.join(process.env.SHOTS, `notice-${width}-${colorScheme}.png`)});
    }
    if (!mobile) {
      await page.keyboard.press('Tab');
      await link.focus();
      assert(await link.evaluate(el => el === document.activeElement && el.matches(':focus-visible')));
    }
    if (mode === 'stale') {
      fault = null;
      await page.keyboard.press('Enter');
      await page.waitForFunction(() => !document.querySelector('#toast').classList.contains('on'));
      assert.equal(loads, 2);
    } else if (hasInput) {
      const popup = context.waitForEvent('page');
      await link.tap();
      await (await popup).getByRole('heading', {name: 'Sign in', exact: true}).waitFor();
      assert.equal(await field.inputValue(), 'Keep this comment');
      assert.equal(loginReturn, fixture.stable);
    } else {
      if (mobile) await link.tap();
      else await page.keyboard.press('Enter');
      await page.getByRole('heading', {name: 'Sign in', exact: true}).waitFor();
      assert.equal(loginReturn, fixture.stable);
    }
    assert.deepEqual(errors, []);
    console.log(`${width} ${colorScheme} ${size} ${mode}: notice, focus and action OK`);
  } finally { await context.close(); }
}

(async () => {
  const browser = await chromium.launch({executablePath: process.env.CHROME || '/usr/bin/google-chrome'});
  try {
    for (const width of [320, 1280]) for (const color of ['light', 'dark']) {
      for (const size of ['normal', 'larger']) await exercise(browser, width, color, size, 'unsigned');
    }
    await exercise(browser, 1280, 'dark', 'larger', 'stale');
    await exercise(browser, 320, 'dark', 'larger', 'unsigned-input');
    await exercise(browser, 320, 'light', 'larger', 'unsigned-review');
  } finally { await browser.close(); }
})().catch(err => { console.error(err); process.exitCode = 1; });
