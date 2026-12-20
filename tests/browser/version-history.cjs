// Browser check for the synthetic Workspace/Drive fixture. Set FIXTURE_JSON
// and either STATIC_DIR (recorded responses) or LIVE_ORIGIN (loopback ASGI).
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const { chromium } = require('playwright-core');
const fixture = JSON.parse(fs.readFileSync(process.env.FIXTURE_JSON));
const origin = process.env.LIVE_ORIGIN || 'https://app.example';
const live = !!process.env.LIVE_ORIGIN;
assert(!live || /^http:\/\/127\.0\.0\.1:\d+$/.test(origin), 'Use a loopback fixture, not a live host');
const css = process.env.STATIC_DIR;

async function checkMarker(frame, count, { dot }) {
  await frame.waitForFunction(count => {
    const tag = window.historyTestPinRoot?.querySelector('.pin[data-key="c1"] .pin-history-tag');
    return tag?.textContent === `v1 +${count}` && !!tag.dataset.side;
  }, count);
  const mark = await frame.evaluate(() => {
    const pin = window.historyTestPinRoot.querySelector('.pin[data-key="c1"]');
    const tag = pin.querySelector('.pin-history-tag'), badge = pin.querySelector('.bdg');
    const r = tag.getBoundingClientRect(), b = pin.getBoundingClientRect(), unread = badge?.getBoundingClientRect();
    const spot = document.getElementById('spot').getBoundingClientRect();
    return { side: tag.dataset.side, width: b.width,
      inFrame: r.left >= 0 && r.right <= innerWidth && r.top >= 0 && r.bottom <= innerHeight,
      clearOfSpot: r.bottom <= spot.top || r.top >= spot.bottom || r.right <= spot.left || r.left >= spot.right,
      passive: getComputedStyle(tag).pointerEvents === 'none',
      separate: !unread || r.left >= unread.right || r.right <= unread.left,
      hasDot: !!badge, name: pin.getAttribute('aria-label') };
  });
  assert.equal(mark.width, 30);
  assert(mark.inFrame && mark.clearOfSpot && mark.passive && mark.separate, JSON.stringify(mark));
  assert.equal(mark.hasDot, dot);
  assert.match(mark.name, new RegExp(`From version 1 · ${count} later version`));
  return mark;
}

(async () => {
  const browser = await chromium.launch({ executablePath: process.env.CHROME || '/usr/bin/google-chrome' });
  try {
    for (const width of [320, 1280]) for (const colorScheme of ['light', 'dark']) for (const text of ['large', 'larger']) {
      const touch = width === 320;
      const ctx = await browser.newContext({ viewport: { width, height: 880 }, colorScheme, isMobile: touch,
        hasTouch: touch, timezoneId: 'Europe/Moscow' });
      const unexpected = [], errors = [];
      ctx.on('page', p => p.on('pageerror', error => errors.push(error.message)));
      try {
        await ctx.addInitScript(({ size, origin }) => {
          if (window === window.top) {
            // New tabs may start on an opaque about:blank document.
            if (self.origin === origin) localStorage.setItem('agent-artifacts:text-size', size);
            return;
          }
          // The product keeps its closed shadow root. Retain a test reference
          // in this synthetic file so we can check and focus the real pin.
          const attach = Element.prototype.attachShadow;
          Element.prototype.attachShadow = function (options) {
            const root = attach.call(this, options);
            if (options.mode === 'closed') window.historyTestPinRoot = root;
            return root;
          };
        }, { size: text, origin });
        await ctx.route('**/*', async route => {
          const req = route.request(), u = new URL(req.url());
          const key = u.searchParams.has('pane') ? u.pathname + u.search : u.pathname;
          const saved = Object.hasOwn(fixture.records, key) ? fixture.records[key] : null;
          const asset = /^\/static\/[a-z0-9.-]+$/i.test(u.pathname);
          if (u.origin === origin && req.method() === 'GET' && (saved || asset) && live) {
            await route.continue();
          } else if (u.origin === origin && req.method() === 'GET' && saved) {
            await route.fulfill({ status: 200, headers: saved.headers, body: Buffer.from(saved.body, 'base64') });
          } else if (u.origin === origin && req.method() === 'GET' && asset) {
            await route.fulfill({ path: path.join(css, path.basename(u.pathname)) });
          } else if (u.origin === origin && u.pathname === '/favicon.ico') {
            await route.fulfill({ status: 404 });
          } else {
            unexpected.push(`${req.method()} ${u.pathname}`); await route.abort();
          }
        });
        const p = await ctx.newPage(); p.setDefaultTimeout(5000);
        const click = async el => touch ? el.tap() : el.press('Enter');
        assert.equal((await p.goto(origin + fixture.old)).status(), 200);
        assert.match(await p.locator('header .meta').textContent(), /Version 1 · Read only/);
        assert.equal(await p.locator('html').getAttribute('data-text-size'), text);
        assert.equal(await p.locator('#historical-discussion').evaluate(e => e.open), true);
        assert.equal(await p.locator('#history-comment-1').isVisible(), true);
        await click(p.locator('#historical-discussion > summary'));
        assert.equal(await p.locator('#historical-discussion').evaluate(e => e.open), false);
        const frame = p.frameLocator('#frame');
        assert.equal(await frame.locator('#spot').textContent(), 'Old version');
        assert.equal(await frame.locator('body').evaluate(() => self.origin), 'null');
        const child = p.frames().find(f => f !== p.mainFrame() && new URL(f.url()).pathname === fixture.old + '/raw');
        await child.waitForFunction(() => window.historyTestPinRoot?.querySelector('.pin[data-key="c1"]'));
        assert(await child.evaluate(() => !window.historyTestPinRoot.querySelector('.pin-history-tag')));
        if (touch) {
          const box = await p.locator('#frame').boundingBox();
          const [x, y] = await child.evaluate(() => {
            const r = window.historyTestPinRoot.querySelector('.pin[data-key="c1"]').getBoundingClientRect();
            return [r.x + r.width / 2, r.y + r.height / 2];
          });
          await p.touchscreen.tap(box.x + x, box.y + y);
        } else {
          await child.evaluate(() => window.historyTestPinRoot.querySelector('.pin[data-key="c1"]').focus());
          await p.keyboard.press('Enter');
        }
        await p.locator('#historical-discussion[open] #history-comment-1').waitFor();
        assert.equal(await p.locator('#history-comment-1').evaluate(e => e === document.activeElement), true);
        const messages = p.locator('#history-comment-1 > .msg');
        assert.deepEqual(await messages.locator('.text').allTextContents(), ['An old pin', 'A captured reply']);
        const comment = await messages.nth(0).locator('.bd').boundingBox();
        const reply = await messages.nth(1).locator('.bd').boundingBox();
        assert(reply.y >= comment.y + comment.height && Math.abs(comment.width - reply.width) < 1);
        assert.equal(await p.getByText('Later answer not in history').count(), 0);
        assert.equal(await p.locator('#history-comment-2 .historical-spot').isDisabled(), true);
        assert.equal(await p.locator('#place-c2').isVisible(), true);
        assert.equal(await p.locator('#place-c1').isVisible(), false);
        const latest = p.getByRole('link', { name: 'Open latest' });
        await latest.scrollIntoViewIfNeeded();
        const geometry = await latest.evaluate(el => {
          const style = getComputedStyle(el), hit = getComputedStyle(el, '::before');
          const panel = el.closest('.sbody');
          const r = el.getBoundingClientRect(), x = (r.left + r.right) / 2;
          const hitOutside = [r.top - 4, r.bottom + 4].every(y => el.contains(document.elementFromPoint(x, y)));
          return { height: parseFloat(style.height), top: parseFloat(hit.top), bottom: parseFloat(hit.bottom),
            hitOutside, scrollWidth: panel.scrollWidth, clientWidth: panel.clientWidth,
            pageWidth: document.documentElement.scrollWidth, viewport: innerWidth };
        });
        // Compare the visible control and its touch extension separately.
        assert(Math.abs(geometry.height - 32) < .05 && geometry.top === -7 && geometry.bottom === -7 &&
          geometry.hitOutside && geometry.scrollWidth <= geometry.clientWidth + 1 && geometry.pageWidth <= geometry.viewport + 1,
          JSON.stringify({ width, geometry }));
        if (!touch) {
          const color = await latest.evaluate(el => getComputedStyle(el).backgroundColor);
          await latest.hover(); assert.equal(await latest.evaluate(el => getComputedStyle(el).backgroundColor), color);
        }
        if (process.env.SHOTS) await p.screenshot({ path: path.join(process.env.SHOTS, `${width}-${colorScheme}-${text}.png`) });
        const legacyDate = touch && colorScheme === 'dark' && text === 'larger';
        const dateUrl = origin + fixture.stable + '/version-dates';
        const oldId = fixture.old.split('/').at(-1);
        const datesRequest = legacyDate ? p.waitForRequest(dateUrl) : null;
        let releaseDates, dateRequests = 0;
        if (legacyDate) {
          const datesGate = new Promise(resolve => { releaseDates = resolve; });
          await p.route(origin + fixture.stable, route => {
            const saved = fixture.records[fixture.stable];
            const original = Buffer.from(saved.body, 'base64').toString('utf8');
            const edited = original.replace(
              new RegExp(`<time class="st" data-version-time="${oldId}" datetime="[^"]+">[^<]*</time>`),
              `<time class="st" data-version-time="${oldId}" hidden></time>`,
            );
            assert.notEqual(edited, original);
            return route.fulfill({status:200, headers:saved.headers, body:edited});
          }, {times: 1});
          await p.route(dateUrl, async route => {
            assert(route.request().headers()['x-workspace-session']);
            if (++dateRequests === 1) return route.fulfill({status: 503});
            await datesGate;
            await route.fulfill({json: {[oldId]:'2025-01-08T15:40:00Z'}});
          });
        }
        await click(latest); await p.waitForURL(origin + fixture.stable);
        await datesRequest;
        assert.equal(await p.frameLocator('#frame').locator('#spot').textContent(), 'New version');
        const currentFrame = p.frames().find(f => f !== p.mainFrame() && new URL(f.url()).pathname === fixture.latest + '/raw');
        // The pins of the current file come with its comments.
        if (!await p.locator('#sheet-body').isVisible()) {
          await click(touch ? p.locator('#strip-text') : p.locator('#comments-toggle'));
        }
        const currentMark = await checkMarker(currentFrame, 6, { dot: true });
        if (touch) assert.equal(currentMark.side, 'left');
        if (process.env.SHOTS) await p.screenshot({ path: path.join(process.env.SHOTS, `latest-${width}-${colorScheme}-${text}.png`) });
        const toolbar = p.getByRole('button', { name: 'Version history', exact: true });
        const neighbor = touch ? p.locator('#full-button') : p.locator('#comments-toggle');
        const clock = await toolbar.boundingBox(), next = await neighbor.boundingBox();
        assert(clock.x + clock.width + 2 < next.x);
        assert(clock.width >= 32 && clock.width <= 42);
        assert(await p.locator('#viewer-version').evaluate(e => e.tagName === 'SPAN' && e.tabIndex < 0));
        assert.match(await p.locator('#viewer-version').textContent(), /Version 7/);
        if (touch) {
          const compact = p.locator('#viewer-version .version-compact');
          assert(await compact.isVisible());
          assert.equal(await compact.textContent(), '· v7');
          assert((await p.locator('#files-button .pt').boundingBox()).width >= 40);
        }
        const thread = p.locator('#sheet-body .it').filter({ hasText: 'An old pin' });
        await click(thread);
        const area = p.locator('#comments textarea');
        await area.fill('My unsent response stays in this tab.');
        const paneRequests = [];
        p.on('request', request => {
          if (new URL(request.url()).searchParams.has('pane')) paneRequests.push(request.url());
        });
        await click(toolbar);
        const pane = p.locator('#viewer-history');
        const first = pane.getByRole('link', {name: /^Version 1(?: |$)/});
        const second = pane.locator(`a[href="${fixture.second}"]`);
        await first.waitFor();
        if (datesRequest) {
          try {
            assert.equal(await first.locator('time').getAttribute('datetime'), null);
          } finally {
            releaseDates();
          }
          await first.locator('time[datetime="2025-01-08T15:40:00Z"]').waitFor();
          assert.equal(await first.locator('time').textContent(), 'Jan 8, 2025, 18:40');
          assert.equal(dateRequests, 2, 'The viewer retries without choosing a version');
        }
        assert.equal(await pane.locator('.history-list .it').filter({hasText: /\.html/}).count(), 0);
        assert.match(await second.locator('time').textContent(), /\d{2}:\d{2}/);
        assert.deepEqual(paneRequests, [], 'The current viewer already has its version list');
        assert.equal(await toolbar.getAttribute('aria-pressed'), 'true');
        if (!touch) {
          const handle = p.locator('#panel-handle');
          const startWidth = (await pane.boundingBox()).width;
          await handle.press('ArrowLeft');
          assert.equal((await pane.boundingBox()).width, startWidth + 24);
          await handle.press('ArrowRight');
        }
        if (process.env.SHOTS) await p.screenshot({path: path.join(process.env.SHOTS, `list-${width}-${colorScheme}-${text}.png`)});
        const target = pane.locator(`a[href="${fixture.second}"]`);
        const displayed = pane.locator('[aria-current]');
        const status = target.getByRole('status');
        await target.scrollIntoViewIfNeeded();
        const bounds = await target.boundingBox();
        const selectedBackground = await displayed.evaluate(e => getComputedStyle(e).backgroundColor);
        let finishMetadata, finishFile;
        const metadataGate = new Promise(resolve => { finishMetadata = resolve; });
        const fileGate = new Promise(resolve => { finishFile = resolve; });
        let requests = 0;
        const failFirst = width === 320 && colorScheme === 'light' && text === 'large';
        const resume = async route => {
          const url = new URL(route.request().url());
          const saved = fixture.records[url.pathname + url.search];
          await route.fulfill({status: 200, headers: saved.headers, body: Buffer.from(saved.body, 'base64')});
        };
        const paneUrl = origin + fixture.second + '?pane=1';
        await p.route(paneUrl, async route => {
          requests++;
          if (failFirst && requests === 1) return route.fulfill({status: 503});
          await metadataGate;
          await resume(route);
        });
        const rawAttempts = [];
        await p.route(origin + fixture.second + '/raw', async route => {
          rawAttempts.push(route.request());
          await fileGate;
          await resume(route).catch(() => {}); // Retry can cancel the first raw request.
        });
        try {
          if (failFirst) {
            await click(second);
            const retry = pane.getByRole('button', {name: 'Retry'});
            await retry.waitFor();
            assert(await retry.evaluate(e => e === document.activeElement));
            assert(await displayed.evaluate(e => e.classList.contains('cur')));
            assert.equal(await status.count(), 0);
            assert.equal(await area.inputValue(), 'My unsent response stays in this tab.');
            const fileRequest = p.waitForRequest(origin + fixture.second + '/raw');
            await click(retry);
            await fileRequest;
            assert(await target.evaluate(e => e === document.activeElement));
          } else {
            const fileRequest = p.waitForRequest(origin + fixture.second + '/raw');
            await click(second);
            await fileRequest;
          }
          await status.waitFor();
          const rawBeforeRepeat = rawAttempts.length;
          assert.equal(await status.textContent(), 'Loading…');
          assert.equal(await target.getAttribute('aria-disabled'), 'true');
          assert(await displayed.evaluate(e => !e.classList.contains('cur')));
          assert.equal((await target.boundingBox()).height, bounds.height);
          await p.waitForFunction(({href, background}) => {
            const row = [...document.querySelectorAll('#viewer-history .it')].find(e => e.getAttribute('href') === href);
            return getComputedStyle(row).backgroundColor === background;
          }, {href: fixture.second, background: selectedBackground});
          if (touch) {
            const box = await target.boundingBox();
            await p.touchscreen.tap(box.x + 12, box.y + box.height / 2);
          } else await p.keyboard.press('Enter');
          const expected = failFirst ? 2 : 1;
          assert.equal(requests, expected);
          assert(rawBeforeRepeat >= 1, 'The exact file starts while its capture request is still held');
          assert.equal(rawAttempts.length, rawBeforeRepeat, 'Repeating selection must not start a second file read');
          finishMetadata();
          assert(await status.isVisible());
          assert.match(await p.locator('#viewer-version').textContent(), /Version 7/);
          assert.equal(await p.frameLocator('#frame').locator('p').textContent(), 'Exact bytes of version 7');
          if (process.env.SHOTS) await p.screenshot({path: path.join(process.env.SHOTS, `loading-${width}-${colorScheme}-${text}.png`)});
        } finally {
          finishMetadata();
          finishFile();
        }
        await pane.getByRole('heading', {name: 'Comments', exact: true}).waitFor();
        await p.unroute(paneUrl);
        await p.unroute(origin + fixture.second + '/raw');
        assert.equal(await pane.locator('h2').evaluate(e => e === document.activeElement), true);
        assert.equal(p.url(), origin + fixture.stable);
        assert.equal(p.context().pages().length, 1);
        assert.match(await p.locator('#viewer-version').textContent(), /Version 2/);
        assert.equal(await p.frameLocator('#history-frame').locator('p').textContent(), 'Exact bytes of version 2');
        assert.equal(await pane.getByText('Reply captured on version 2').count(), 1);
        assert.equal(await pane.getByText('Later answer not in history').count(), 0);
        assert.equal(await pane.getByRole('textbox').count(), 0);
        assert.equal(await p.locator('#share-download').getAttribute('href'), fixture.second + '/download');
        await checkMarker(p.frames().find(f => new URL(f.url()).pathname === fixture.second + '/raw'), 1, {dot: false});
        if (process.env.SHOTS) await p.screenshot({path: path.join(process.env.SHOTS, `capture-${width}-${colorScheme}-${text}.png`)});
        await click(pane.getByRole('button', {name: 'Open latest'}));
        await area.waitFor();
        assert.equal(await area.inputValue(), 'My unsent response stays in this tab.');
        assert.equal(await p.frameLocator('#frame').locator('p').textContent(), 'Exact bytes of version 7');
        assert.match(await p.locator('#viewer-version').textContent(), /Version 7/);
        assert.equal(await p.locator('#share-download').getAttribute('href'), fixture.latest + '/download');
        if (width === 1280 && colorScheme === 'dark' && text === 'larger') {
          let releaseSlowFile;
          const slowFile = new Promise(resolve => { releaseSlowFile = resolve; });
          await p.route(origin + fixture.second + '/raw', async route => {
            await slowFile;
            await route.abort().catch(() => {}); // The next selection already removed this frame.
          }, {times: 1});
          try {
            await click(toolbar);
            await second.waitFor();
            const fileRequest = p.waitForRequest(origin + fixture.second + '/raw');
            await click(second);
            await fileRequest;
            await status.waitFor();
            await click(first);
            await pane.getByRole('heading', {name: 'Comments', exact: true}).waitFor();
            assert.match(await p.locator('#viewer-version').textContent(), /Version 1/);
            assert.equal(await p.frameLocator('#history-frame').locator('p').textContent(), 'Exact old bytes');
            assert.equal(await p.locator('.stage > main').count(), 2);
          } finally {
            releaseSlowFile();
          }
          await click(pane.getByRole('button', {name: 'Open latest'}));
          assert.equal(await area.inputValue(), 'My unsent response stays in this tab.');
        }
        await click(p.getByRole('button', { name: 'Menu', exact: true }));
        const versions = p.getByRole('menuitem', { name: 'Version history', exact: true });
        assert.equal(await versions.getAttribute('href'), fixture.latest);
        const driveItem = p.getByRole('menuitem', {name:'Open in Google Drive',exact:true});
        await driveItem.waitFor();
        assert.match(await driveItem.getAttribute('href'), /^https:\/\/drive\.google\.com\/file\/d\/[^/]+\/view$/);
        assert.equal(await driveItem.getAttribute('target'), '_blank');
        if (process.env.SHOTS && colorScheme === 'dark' && text === 'larger') {
          await p.screenshot({path: path.join(process.env.SHOTS, `drive-menu-${width}.png`)});
        }
        await click(versions);
        await pane.getByRole('heading', {name: 'Versions', exact: true}).waitFor();
        assert.equal(await pane.locator('[aria-current]').getAttribute('href'), fixture.latest);
        assert.equal(await p.context().pages().length, 1);
        if (width === 320 && colorScheme === 'light' && text === 'large') {
          await p.route(paneUrl, route => route.fulfill({status: 401}), {times: 1});
          await second.waitFor();
          await click(second);
          const notice = p.locator('#toast.session-notice');
          await notice.waitFor();
          assert.match(await notice.textContent(), /You’re signed out/);
          assert.equal(await notice.getByRole('link', {name: 'Sign in'}).getAttribute('target'), '_blank');
          assert.equal(await area.inputValue(), 'My unsent response stays in this tab.');
        }
        const another = await ctx.newPage();
        await another.goto(origin + fixture.latest);
        assert.match(await another.locator('header .meta').textContent(), /Version 7 · Read only/);
        assert.equal(await another.getByText('An old pin').count(), 1);
        assert.equal(await another.getByText('Later answer not in history').count(), 0);
        assert.equal(await another.getByText('From version 1 · 6 later versions', { exact: true }).count(), 1);
        const versionList = another.getByRole('region', { name: 'Version list' });
        assert(await versionList.evaluate(e => e.scrollHeight > e.clientHeight && e.tabIndex === 0));
        assert(await another.locator('#history-author-1').evaluate(e => {
          const rect = e.getBoundingClientRect(), sheet = e.closest('.sbody').getBoundingClientRect();
          return rect.bottom <= sheet.bottom && rect.bottom <= innerHeight;
        }));
        await another.frameLocator('#frame').locator('#spot').waitFor();
        await checkMarker(another.frames().find(f => new URL(f.url()).pathname === fixture.latest + '/raw'), 6, { dot: false });
        if (process.env.SHOTS) await another.screenshot({ path: path.join(process.env.SHOTS, `exact-${width}-${colorScheme}-${text}.png`) });
        await click(another.locator(`#version-history a[href="${fixture.second}"]`));
        await another.waitForURL(origin + fixture.second);
        await another.frameLocator('#frame').locator('#spot').waitFor();
        await checkMarker(another.frames().find(f => new URL(f.url()).pathname === fixture.second + '/raw'), 1, { dot: false });
        assert.equal(await another.getByText('Reply captured on version 7').count(), 0);
        if (process.env.SHOTS) await another.screenshot({ path: path.join(process.env.SHOTS, `early-${width}-${colorScheme}-${text}.png`) });
        const imageVersion = fixture.images[1];
        assert.equal((await another.goto(origin + imageVersion)).status(), 200);
        await another.waitForFunction(() => document.getElementById('image')?.naturalWidth === 480);
        const imagePin = another.locator('#pins .pin[data-key="c1"]');
        const imageTag = imagePin.locator('.pin-history-tag');
        await imageTag.waitFor();
        assert.equal(await imageTag.textContent(), 'v1 +1');
        assert.match(await imagePin.getAttribute('aria-label'), /From version 1 · 1 later version/);
        assert(await imageTag.evaluate(e => {
          const note = e.getBoundingClientRect(), box = e.closest('#image-box').getBoundingClientRect();
          return note.left >= box.left && note.right <= box.right && note.top >= box.top && note.bottom <= box.bottom;
        }));
        if (touch) await imagePin.tap(); else await imagePin.press('Enter');
        assert.equal(await another.locator('#history-comment-1').evaluate(e => e === document.activeElement), true);
        if (width === 320 && colorScheme === 'dark' && text === 'larger') {
          const imageLive = imageVersion.split('/versions/')[0];
          await p.goto(origin + imageLive);
          await click(toolbar);
          await click(first);
          await p.locator('#history-image').waitFor();
          assert.equal(await p.locator('#history-image').getAttribute('src'), fixture.images[0] + '/raw');
          await pane.getByText('The image point', {exact: true}).waitFor();
        }
        assert.deepEqual(unexpected, []); assert.deepEqual(errors, []);
        console.log(`${width}px ${colorScheme} ${text}: exact history, compact action, HTML/image pins, v1 +1 / v1 +6, unread dot unchanged`);
      } finally { await ctx.close(); }
    }
  } finally { await browser.close(); }
})().catch(error => { console.error(error); process.exitCode = 1; });
