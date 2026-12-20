// Comments open and closed: pins, placing, typed text, keys, full screen.
// Run against tests/browser/viewer-fixture.py: FIXTURE_JSON, CHROME, NODE_PATH; optional SHOTS.
// Leaves drafts of throwaway browsers on the fixture, so it can run again.
const assert = require('node:assert/strict');
const fs = require('node:fs');
const { chromium } = require('playwright-core');
const fixture = JSON.parse(fs.readFileSync(process.env.FIXTURE_JSON));
assert(['localhost', '127.0.0.1'].includes(new URL(fixture.base).hostname));

(async () => {
  const browser = await chromium.launch({ executablePath: process.env.CHROME });
  const open = async (id, { width = 1280, height = 800, text = null, colorScheme = 'light' } = {}) => {
    const touch = width < 900;
    const context = await browser.newContext({ viewport: { width, height }, colorScheme, hasTouch: touch, isMobile: touch, reducedMotion: 'reduce' });
    if (text) await context.addInitScript(size => { if (window === window.top) localStorage.setItem('agent-artifacts:text-size', size); }, text);
    // The page's pins sit in a closed shadow root; open it for the locators.
    await context.addInitScript(() => {
      const attach = Element.prototype.attachShadow;
      Element.prototype.attachShadow = function (init) { return attach.call(this, { ...init, mode: 'open' }); };
    });
    const p = await context.newPage(), errors = [];
    p.setDefaultTimeout(7000);
    p.on('pageerror', e => errors.push(e.message));
    await p.goto(`${fixture.base}/a/${id}`);
    const page = p.frameLocator('#frame'), image = id === fixture.image || id === fixture.blank;
    const h = {
      p, page, errors, panel: p.locator('#comments'), strip: p.locator('#sheet-strip'), float: p.locator('#float-button'),
      toggle: p.locator('#comments-toggle'), toast: p.locator('#toast.on'), field: p.getByRole('textbox', { name: 'Comment', exact: true }),
      pins: image ? p.locator('#pins .pin') : page.locator('.pin'),
      button: (name, root = p) => root.getByRole('button', { name, exact: true }),
      press: at => (touch ? at.tap() : at.click()),
      // The state the rest of the page goes by, and whether a tap places.
      state: async (isOpen, placing = isOpen) => p.waitForFunction(([a, b]) => document.body.classList.contains('comments-open') === a
        && document.body.classList.contains('commenting') === b, [isOpen, placing]),
      count: async n => { for (let i = 0; i < 40 && await h.pins.count() !== n; i++) await p.waitForTimeout(50); assert.equal(await h.pins.count(), n); },
      spot: async (again = false) => (image ? p.locator('#image')[touch ? 'tap' : 'click']({ position: { x: 20, y: again ? 90 : 20 } })
        : h.press(page.locator(again ? '#count' : 'h1'))),
      hold: async () => {
        const r = await h.float.boundingBox(), cdp = await context.newCDPSession(p);
        await cdp.send('Input.dispatchTouchEvent', { type: 'touchStart', touchPoints: [{ x: r.x + 22, y: r.y + 22 }] });
        await p.waitForTimeout(650);
        await cdp.send('Input.dispatchTouchEvent', { type: 'touchEnd', touchPoints: [] });
        await p.waitForTimeout(400);
      },
      shot: async name => { if (process.env.SHOTS) await p.screenshot({ path: `${process.env.SHOTS}/${name}.png` }); },
      end: async () => { assert.deepEqual(errors, []); await context.close(); },
    };
    if (!image && id !== fixture.pdf) await p.waitForFunction(() => document.querySelector('#frame').contentWindow);
    await p.waitForTimeout(400);
    return h;
  };
  const fits = async (root, box) => {
    const outer = await box.boundingBox();
    for (const b of await root.getByRole('button').all()) {
      if (!(await b.isVisible())) continue;
      const r = await b.boundingBox();
      assert(r.x >= outer.x - 1 && r.x + r.width <= outer.x + outer.width + 1, `${await b.innerText()} fits`);
    }
  };
  try {
    // A phone, nothing commented yet: the strip invites, the sheet says how.
    for (const id of [fixture.empty, fixture.blank]) for (const [width, text, colorScheme] of [[390, null, 'light'], [320, 'larger', 'dark']]) {
      const h = await open(id, { width, text, colorScheme });
      await h.state(false);
      assert.equal(await h.strip.innerText(), 'Add a comment ›');
      await h.strip.locator('#strip-text').tap(); await h.state(true);
      assert.equal(await h.panel.locator('h2').innerText(), 'Tap a spot to comment');
      assert(await h.button('General comment…').isVisible());
      await h.shot(`phone-${width}-empty`);
      await h.spot(); await h.field.waitFor(); await h.count(1);
      await h.p.keyboard.press('Escape'); await h.count(0); await h.state(true); // an empty field goes, the list stays
      await h.spot(); await h.field.fill('First'); await h.button('Add').tap();
      await h.strip.getByText('1 draft · Tap a spot to add more.').waitFor(); await h.state(true); await h.count(1);
      await fits(h.strip, h.strip);
      const line = h.strip.locator('#strip-text');
      assert(await line.evaluate(e => e.scrollWidth <= e.clientWidth + 1 && e.scrollHeight <= e.clientHeight + 1), `${width} ${text}: the hint is not cut`);
      await h.shot(`phone-${width}-more`);
      await h.spot(true); await h.field.fill('Second'); await h.button('Add').tap();
      await h.strip.getByText(/^2 drafts/).waitFor();
      await h.button('Done').tap(); await h.state(false); await h.count(0);
      assert(await h.button('Review drafts').isVisible());
      await h.end();
    }
    console.log('phone, no comments: the strip invites, drafts follow one another, Done clears the file');

    // A phone with comments: closed, the file is the page's own; open, a tap
    // places; over one comment a tap closes it and is not the page's.
    {
      const h = await open(fixture.page, { width: 390 });
      await h.strip.getByText('3 need you').waitFor(); await h.count(0);
      await h.page.locator('#more').tap(); assert.equal(await h.page.locator('#count').innerText(), '2');
      await h.strip.locator('#strip-text').tap(); await h.state(true); await h.count(3);
      assert(await h.panel.getByText('Tap a spot to comment.', { exact: true }).isVisible());
      await h.page.locator('#count').tap(); await h.field.waitFor(); await h.count(4);
      await h.button('Discard').tap(); await h.count(3);
      await h.panel.locator('.it').first().tap(); await h.state(true, false);
      await h.page.locator('#more').tap(); await h.state(false); await h.count(0);
      assert.equal(await h.page.locator('#count').innerText(), '2');
      await h.page.locator('#more').tap(); assert.equal(await h.page.locator('#count').innerText(), '3');
      // A typed reply keeps its comment, and the page gets its taps.
      await h.strip.locator('#strip-text').tap(); await h.panel.locator('.it').first().tap();
      const reply = h.p.getByRole('textbox', { name: 'Reply to the agent' });
      await reply.fill('Half a reply'); await h.page.locator('#count').tap(); await h.state(true, false);
      assert.equal(await reply.inputValue(), 'Half a reply');
      await h.end();
    }
    // Text typed for a new comment outlives closing.
    {
      const h = await open(fixture.page, { width: 390 });
      await h.strip.getByText('3 need you').waitFor();
      await h.strip.locator('#strip-text').tap(); await h.spot(); await h.field.fill('Typed');
      await h.p.keyboard.press('Escape'); await h.state(false);
      await h.strip.locator('#strip-text').tap(); assert.equal(await h.field.inputValue(), 'Typed'); await h.count(4);
      // So do an edit of a draft and a reply, also with Escape.
      await h.button('Add').tap(); await h.strip.getByText(/^1 draft/).waitFor();
      await h.strip.locator('#strip-text').tap(); await h.panel.locator('.it').filter({ hasText: 'Typed' }).tap();
      await h.button('Edit').tap(); const edit = h.p.getByRole('textbox', { name: 'Edit the draft' });
      await edit.fill('Typed better'); await h.p.keyboard.press('Escape'); await h.state(false);
      await h.strip.locator('#strip-text').tap(); assert.equal(await edit.inputValue(), 'Typed better');
      await h.button('Save').tap(); await edit.waitFor({ state: 'detached' });
      await h.p.keyboard.press('Escape'); await h.state(false);
      await h.strip.locator('#strip-text').tap(); await h.panel.locator('.it').filter({ hasText: 'Too small' }).tap();
      const reply = h.p.getByRole('textbox', { name: 'Reply to the agent' });
      await reply.fill('Half'); await h.p.keyboard.press('Escape'); await h.state(false);
      await h.strip.locator('#strip-text').tap(); assert.equal(await reply.inputValue(), 'Half');
      await h.end();
    }
    console.log('phone, comments: closed the page works, open a tap places, one comment lets go, text is kept');

    // Full screen on a phone: the number, the long press, the reminder.
    for (const id of [fixture.page, fixture.image]) {
      const h = await open(id, { width: 390 });
      const badge = at => at.evaluate(e => getComputedStyle(e, '::after').display !== 'none' && e.dataset.need);
      await h.strip.getByText('3 need you').waitFor();
      await h.p.locator('#full-button').tap();
      assert.equal(await h.p.locator('.float-tip-text').innerText(), 'Hold — comments\nDouble-tap — exit full screen');
      await h.button('OK').tap();
      assert(!(await h.panel.isVisible())); assert.equal(await badge(h.float), '3'); await h.count(0);
      await h.shot('phone-full');
      await h.float.tap();
      assert.equal(await badge(h.float), false); assert.equal(await badge(h.p.locator('[data-act=comments] .fan-sq')), '3');
      assert.deepEqual((await h.p.locator('.fan-label:visible').allInnerTexts()).slice(0, 2), ['Show comments', 'Exit full screen']);
      await h.p.keyboard.press('Escape'); await h.p.waitForTimeout(350);
      await h.hold(); await h.state(true); await h.count(3); assert.equal(await badge(h.float), false);
      const box = await h.float.boundingBox(), sheet = await h.panel.boundingBox();
      assert(box.y + box.height <= sheet.y, 'the floating button keeps off the sheet');
      await h.hold(); await h.state(false); await h.count(0); assert(!(await h.toast.isVisible()));
      await h.hold(); await h.spot(); await h.field.fill('In full'); await h.button('Add').tap();
      await h.strip.getByText('1 draft · Tap a spot to add more.').waitFor();
      await h.button('Done').tap(); await h.state(false);
      await h.toast.getByText('1 draft, not sent yet').waitFor(); assert(!(await h.panel.isVisible()));
      await h.shot('phone-full-reminder');
      await h.toast.getByRole('button', { name: 'Review drafts' }).tap();
      await h.panel.getByRole('heading', { name: 'Review drafts · 1' }).waitFor();
      await h.button('Back').tap(); await h.panel.getByRole('heading', { name: 'Comments · 4' }).waitFor();
      // Folding by a tap on the file reminds too; entering and leaving full screen does not.
      await h.p.waitForTimeout(300);
      await h.panel.locator('.it').first().tap(); await h.spot(true); await h.state(false);
      await h.toast.getByText('1 draft, not sent yet').waitFor();
      await h.hold(); await h.state(true); await h.p.waitForTimeout(200); assert(!(await h.toast.isVisible()), 'opening takes the reminder away');
      await h.float.tap(); await h.p.locator('[data-act=exit]').tap(); await h.state(false);
      await h.p.waitForTimeout(200); assert(!(await h.toast.isVisible()));
      await h.end();
    }
    console.log('phone, full screen: number, long press, reminder');

    // A computer: C opens and closes, also from inside the file.
    for (const [id, colorScheme] of [[fixture.page, 'light'], [fixture.image, 'dark']]) {
      const h = await open(id, { colorScheme });
      await h.p.waitForFunction(() => document.querySelector('#comments-toggle').dataset.need === '3'); await h.count(0);
      assert.equal(await h.toggle.getAttribute('aria-label'), 'Comments, 3 need you');
      await h.shot(`desk-${colorScheme}-closed`);
      await h.p.keyboard.press('c'); await h.state(true); await h.count(3);
      assert(await h.panel.getByText('Click a spot to comment.', { exact: true }).isVisible());
      await h.shot(`desk-${colorScheme}-open`);
      await h.p.keyboard.press('Shift+C'); await h.state(false); await h.count(0);
      await h.p.keyboard.press('c'); await h.state(true);
      // One comment: a pin opens it, a click on the file returns to the list.
      await h.pins.first().click(); await h.state(true, false);
      await h.spot(); await h.state(true); await h.count(3); assert(await h.panel.getByRole('heading', { name: 'Comments · 3' }).isVisible());
      assert.equal(await h.panel.locator('.it.cur, .it.on').count(), 0);
      // An empty field goes with Escape, then Escape closes; typed text waits.
      await h.spot(); await h.field.waitFor(); await h.p.keyboard.press('Escape'); await h.count(3); await h.state(true);
      await h.p.keyboard.press('Escape'); await h.state(false);
      await h.p.keyboard.press('c'); await h.spot(); await h.field.fill('Typed'); await h.p.keyboard.press('Escape'); await h.state(false);
      await h.toggle.click(); assert.equal(await h.field.inputValue(), 'Typed');
      await h.field.press('Enter'); await h.panel.getByRole('heading', { name: 'Comments · 4' }).waitFor(); await h.state(true); await h.count(4);
      // Full screen keeps the keys; closing there reminds of the draft.
      await h.toggle.focus(); await h.p.keyboard.press('f'); await h.state(false); assert(!(await h.toast.isVisible()));
      await h.p.keyboard.press('c'); await h.state(true); await h.p.keyboard.press('c'); await h.state(false);
      await h.toast.getByText('1 draft, not sent yet').waitFor();
      await h.toast.getByRole('button', { name: 'Review drafts' }).click();
      await h.panel.getByRole('heading', { name: 'Review drafts · 1' }).waitFor(); await h.state(true);
      await h.p.locator('#float-button').click();
      assert.deepEqual(await h.p.locator('#fan-list kbd:visible').allTextContents(), ['C', 'F']);
      await h.end();
    }
    {
      const h = await open(fixture.page);
      await h.p.waitForFunction(() => document.querySelector('#comments-toggle').dataset.need === '3');
      await h.page.locator('#more').click(); assert.equal(await h.page.locator('#count').innerText(), '2');
      await h.p.keyboard.press('c'); await h.state(true);
      await h.p.keyboard.press('c'); await h.state(false);
      await h.page.locator('#entry').click(); await h.p.keyboard.press('c'); await h.p.waitForTimeout(150); await h.state(false);
      await h.end();
    }
    // A typed reply stays with its comment, wherever the person goes meanwhile.
    for (const width of [1280, 390]) {
      const h = await open(fixture.image, { width });
      const reply = h.p.getByRole('textbox', { name: 'Reply to the agent' });
      const all = width < 900 ? h.panel.locator('.handle .lbl') : h.button('‹ All');
      if (width < 900) await h.strip.locator('#strip-text').tap(); else await h.toggle.click();
      await h.state(true);
      await h.press(h.panel.locator('.it').filter({ hasText: 'Too small' })); await reply.fill('Half a reply');
      await h.press(all); await h.state(true);
      await h.spot(); await h.toast.getByText('Send or clear the reply first').waitFor();
      assert.equal(await reply.inputValue(), 'Half a reply'); assert(!(await h.field.isVisible()));
      // Another comment, by its pin and then its row (a phone's list only lights the row first).
      const other = h.panel.locator('.it').filter({ hasText: 'on by default' });
      await h.press(all); await h.state(true); await h.press(h.pins.nth(1));
      if (width < 900) await h.press(other);
      await h.toast.getByText('Send or clear the reply first').waitFor();
      assert.equal(await reply.inputValue(), 'Half a reply');
      // Accepted meanwhile: the typed text stays in view, to be sent or cleared.
      await h.press(h.button('✓ Accept')); await h.panel.getByRole('button', { name: /^Undo/ }).waitFor();
      assert.equal(await reply.inputValue(), 'Half a reply');
      await h.press(h.panel.getByRole('button', { name: /^Undo/ })); await h.button('✓ Accept').waitFor();
      await reply.fill(''); await h.press(all); await h.state(true);
      await h.spot(); await h.field.waitFor();
      await h.end();
    }
    // While a review is on its way no new comment starts.
    for (const id of [fixture.empty, fixture.blank]) {
      const h = await open(id);
      await h.toggle.click(); await h.state(true); await h.spot(); await h.field.fill('Sent'); await h.button('Add').click();
      await h.panel.locator('.it').filter({ hasText: 'Sent' }).click(); // the review starts from one comment
      let go; const gate = new Promise(resolve => { go = resolve; });
      await h.p.route('**/review', async route => { await gate; await route.fulfill({ status: 503, body: '{}' }); });
      await h.button(/^Review drafts/).click(); await h.state(true);
      const name = h.p.locator('#name-form input');
      await h.panel.getByRole('button', { name: /^(Send|Publish) comment/ }).click();
      if (await name.isVisible()) { await name.fill('Anna'); await h.p.keyboard.press('Enter'); }
      await h.state(true, false); await h.spot(true); await h.p.waitForTimeout(200); assert(!(await h.field.isVisible()));
      go(); await h.state(true, true);
      await h.panel.getByRole('button', { name: /^(Send|Publish) comment/ }).waitFor(); await h.end(); // the tap did not leave the review
    }
    // The page cannot close comments under someone who writes one.
    {
      const h = await open(fixture.page);
      await h.p.waitForFunction(() => document.querySelector('#comments-toggle').dataset.need === '3');
      await h.p.keyboard.press('c'); await h.spot(); await h.field.fill('Writing'); await h.field.focus();
      for (const type of ['escape', 'toggle-comments']) await h.page.locator('h1').evaluate((e, type) => window.parent.postMessage({ type }, '*'), type);
      await h.p.waitForTimeout(200); await h.state(true); assert(await h.field.isVisible());
      await h.end();
    }
    // The narrowest panel with larger text.
    for (const colorScheme of ['light', 'dark']) {
      const h = await open(fixture.image, { width: 900, text: 'larger', colorScheme });
      await h.p.waitForFunction(() => document.querySelector('#comments-toggle').dataset.need === '3');
      await h.toggle.click(); await h.state(true);
      for (let i = 0; i < 10; i++) await h.p.locator('#panel-handle').press('ArrowRight');
      assert.equal(Math.round((await h.panel.boundingBox()).width), 300);
      await fits(h.panel, h.panel); await h.shot(`desk-900-${colorScheme}`);
      await h.pins.first().click(); await h.state(true, false); await fits(h.panel, h.panel);
      await h.spot(); await h.spot(); await h.field.fill('Narrow'); await fits(h.panel, h.panel);
      await h.end();
    }
    console.log('computer: C, pins, one comment, Escape, full screen, the file’s own focus, a kept reply, sending, a narrow panel');

    // Content without pins: the general comment is the way in.
    for (const width of [390, 1280]) {
      const h = await open(fixture.pdf, { width });
      if (width < 900) { assert.equal(await h.strip.innerText(), 'Add a comment ›'); await h.strip.locator('#strip-text').tap(); }
      else await h.p.keyboard.press('c');
      await h.state(true, false);
      assert.equal(await h.panel.locator('h2').innerText(), 'No comments yet');
      const general = h.button('General comment…');
      assert(await general.evaluate(e => e.classList.contains('pri')));
      await h.press(general); await h.panel.getByRole('heading', { name: 'General comment' }).waitFor();
      await h.press(h.button('Back')); assert(await general.isVisible());
      await h.end();
    }
    console.log('no pins: the general comment is offered first');
  } finally {
    await browser.close();
  }
})().catch(error => { console.error(error); process.exitCode = 1; });
