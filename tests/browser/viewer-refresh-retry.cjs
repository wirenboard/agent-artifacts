// Use the JSON from tests/browser/version-history-fixture.py.
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const { chromium } = require('playwright-core');
const fixture = JSON.parse(fs.readFileSync(process.env.FIXTURE_JSON));
const origin = 'https://app.example';
const staticDir = path.join(__dirname, '../../src/agent_artifacts/static');
const read = record => Buffer.from(record.body, 'base64');
const latest = fixture.latest.split('/').at(-1);
const previous = fixture.old.split('/').at(-1);
const oldPage = read(fixture.records[fixture.stable]).toString().replaceAll(latest, previous);

(async () => {
  const browser = await chromium.launch({ executablePath: process.env.CHROME || '/usr/bin/google-chrome' });
  try {
    for (const width of [320, 1280]) for (const colorScheme of ['light', 'dark']) for (const size of ['normal', 'large', 'larger']) {
      const touch = width < 900;
      const context = await browser.newContext({ viewport: { width, height: 800 }, colorScheme,
        isMobile: touch, hasTouch: touch });
      try {
        await context.addInitScript(({ size, origin }) => {
          if (window === top && self.origin === origin) localStorage.setItem('agent-artifacts:text-size', size);
        }, { size, origin });
        let attempts = 0;
        const errors = [];
        const page = await context.newPage();
        page.on('pageerror', error => errors.push(error.message));
        await page.route('**/*', async route => {
          const request = route.request();
          const url = new URL(request.url());
          assert.equal(url.origin, origin);
          if (url.pathname.startsWith('/static/')) {
            return route.fulfill({ path: path.join(staticDir, path.basename(url.pathname)) });
          }
          const record = fixture.records[url.pathname];
          if (url.pathname === fixture.stable) {
            if (request.isNavigationRequest()) return route.fulfill({headers: record.headers, body: oldPage});
            attempts++;
            if (attempts === 1) return route.abort('connectionreset');
            if (attempts === 2) return route.fulfill({status:503, headers:{'Retry-After':'1'}, body:'Unavailable'});
          }
          if (record) return route.fulfill({headers:record.headers, body:read(record)});
          return route.abort();
        });
        await page.goto(origin + fixture.stable);
        const heading = page.frameLocator('#frame').locator('#spot');
        await heading.waitFor();
        assert.equal(await heading.textContent(), 'Old version');
        const use = control => touch ? control.tap() : control.press('Enter');
        const sheet = page.locator('#comments');
        if (touch) {
          await use(page.locator('#strip-text'));
          const grip = page.locator('#sheet-grip');
          const {x, y, width, height} = await grip.boundingBox();
          const cdp = await context.newCDPSession(page);
          const target = {x: x + width / 2, y: y + height / 2};
          await cdp.send('Input.dispatchTouchEvent', {type:'touchStart', touchPoints:[target]});
          for (const next of [target.y / 2, 90]) {
            await cdp.send('Input.dispatchTouchEvent', {type:'touchMove', touchPoints:[{...target, y:next}]});
          }
          await cdp.send('Input.dispatchTouchEvent', {type:'touchEnd', touchPoints:[]});
          await page.locator('#comments[data-pos="f"]').waitFor();
        } else await use(page.locator('#comments-toggle'));
        const pos = await sheet.getAttribute('data-pos');
        const [failed] = await Promise.all([
          page.waitForEvent('requestfailed', r => r.url() === origin + fixture.stable),
          use(page.getByRole('button', { name: 'Show', exact: true })),
        ]);
        assert.match(failed.failure().errorText, /ERR_CONNECTION_RESET/);
        assert.equal(await heading.textContent(), 'Old version');
        const busy = await page.waitForResponse(r => r.url() === origin + fixture.stable && r.status() === 503);
        assert.equal(busy.headers()['retry-after'], '1');
        assert.equal(await heading.textContent(), 'Old version');
        assert.equal(await page.locator('#toast.error').isVisible(), false);
        await heading.filter({hasText:'New version'}).waitFor({state:'attached'});
        assert.equal(attempts, 3);
        assert.equal(await sheet.getAttribute('data-pos'), pos);
        if (touch) await use(page.locator('#sheet-grip'));
        await heading.filter({hasText:'New version'}).waitFor();
        assert.equal(await page.getByRole('button', { name: 'Show', exact: true }).count(), 0);
        assert.equal(await page.locator('#toast.error').isVisible(), false);
        assert.deepEqual(errors, []);
        console.log(`${width} ${colorScheme} ${size}: connection reset and 503 retried without a toast, comments panel stayed open`);
      } finally { await context.close(); }
    }
  } finally { await browser.close(); }
})().catch(error => { console.error(error); process.exitCode = 1; });
