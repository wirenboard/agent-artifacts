// Run against the disposable loopback version-history-fixture.py --port.
const assert = require('node:assert/strict');
const fs = require('node:fs');
const { chromium } = require('playwright-core');

const fixture = JSON.parse(fs.readFileSync(process.env.FIXTURE_JSON));
const origin = process.env.LIVE_ORIGIN;
assert.match(origin, /^http:\/\/127\.0\.0\.1:\d+$/);
const lines = 'A long line to wrap across a narrow sheet.\n'.repeat(22);

async function geometry(field) {
  return field.evaluate(area => {
    const rect = area.getBoundingClientRect();
    const box = area.closest('.sbody, .sfoot').getBoundingClientRect();
    return { top: rect.top, bottom: rect.bottom, width: rect.width, height: rect.height,
      clip: box.bottom, visibleEnd: visualViewport.offsetTop + visualViewport.height,
      focused: document.activeElement === area, caret: area.selectionEnd,
      atBottom: area.scrollHeight - area.clientHeight - area.scrollTop <= 2 };
  });
}

async function pull(context, page, grip) {
  const box = await grip.boundingBox();
  const x = box.x + box.width / 2, start = box.y + box.height / 2;
  const cdp = await context.newCDPSession(page);
  try {
    await cdp.send('Input.dispatchTouchEvent', { type: 'touchStart', touchPoints: [{x, y: start}] });
    for (const y of [start - 12, start / 2, 1]) {
      await cdp.send('Input.dispatchTouchEvent', { type: 'touchMove', touchPoints: [{x, y}] });
    }
    await cdp.send('Input.dispatchTouchEvent', { type: 'touchEnd', touchPoints: [] });
  } finally {
    await cdp.detach();
  }
}

(async () => {
  const browser = await chromium.launch({ executablePath: process.env.CHROME || '/usr/bin/google-chrome' });
  try {
    for (const width of [320, 390, 1280]) {
      for (const colorScheme of ['light', 'dark']) {
        for (const text of ['large', 'larger']) {
          const mobile = width < 900;
          const context = await browser.newContext({ viewport: {width, height: 820}, colorScheme,
            isMobile: mobile, hasTouch: mobile });
          try {
            await context.addInitScript(text => {
              if (window === window.top) localStorage.setItem('agent-artifacts:text-size', text);
            }, text);
            const page = await context.newPage();
            page.setDefaultTimeout(5000);
            const errors = [];
            page.on('pageerror', error => errors.push(error.message));
            const sheet = page.locator('#comments');
            for (const kind of ['new', 'reply', 'edit-reply', 'edit-comment']) {
              await page.setViewportSize({width, height: 820});
              await page.goto(origin + fixture.mobile_editor);
              await (mobile ? page.locator('#strip-text') : page.locator('#comments-toggle')).click();
              let field, action;
              const click = async control => mobile ? control.tap() : control.click();
              if (kind === 'new') {
                await click(sheet.getByRole('button', {name: 'Add comment', exact: true}));
                await click(page.frameLocator('#frame').locator('#spot'));
                field = sheet.getByRole('textbox', {name: 'Comment', exact: true});
                action = sheet.getByRole('button', {name: 'Add', exact: true});
              } else {
                const title = kind === 'edit-comment' ? 'A saved comment' : 'A thread for a long reply';
                await click(sheet.locator('.it').filter({hasText: title}));
                if (kind === 'reply') {
                  field = sheet.locator('.reply-editor textarea');
                  action = sheet.getByRole('button', {name: 'Reply', exact: true});
                } else {
                  await click(sheet.getByRole('button', {name: 'Edit', exact: true}));
                  field = sheet.getByRole('textbox', {name: 'Edit the draft'});
                  action = sheet.getByRole('button', {name: 'Save', exact: true});
                }
              }
              await field.fill(lines);
              if (mobile) {
                // Approximate the space left by the on-screen keyboard.
                await page.setViewportSize({width, height: 334});
                await page.waitForFunction(() => document.body.style.getPropertyValue('--visual-height') === '334px');
              }
              const cdp = await context.newCDPSession(page);
              await cdp.send('Input.insertText', {text: '\nA new last line from the keyboard'});
              await cdp.detach();
              const compact = await geometry(field);
              assert(compact.focused && compact.caret === (await field.inputValue()).length, JSON.stringify(compact));
              if (!mobile) {
                await action.focus();
                const button = await action.boundingBox();
                assert(button && button.y >= 0 && button.y + button.height <= 821, JSON.stringify(button));
                continue;
              }
              assert(compact.atBottom && compact.bottom <= compact.visibleEnd + 1, JSON.stringify(compact));
              await field.evaluate(el => el.setSelectionRange(72, 85));
              await pull(context, page, sheet.locator('#sheet-grip'));
              await page.locator('#comments[data-pos="f"]').waitFor();
              const expanded = await geometry(field);
              assert(expanded.height >= compact.height + 35 && width - expanded.width <= 40,
                JSON.stringify({kind, width, text, compact, expanded}));
              assert(expanded.focused && expanded.caret === 85, JSON.stringify(expanded));
              assert.equal(await field.inputValue(), lines + '\nA new last line from the keyboard');
              assert(expanded.bottom <= expanded.clip + 1 && expanded.bottom <= expanded.visibleEnd + 1,
                JSON.stringify(expanded));
              if (process.env.PREVIEW_DIR && width === 320 && colorScheme === 'dark' && text === 'larger') {
                await page.screenshot({path: `${process.env.PREVIEW_DIR}/mobile-${kind}.png`});
              }
              await field.press('End');
              await field.press('Control+End');
              await field.press('Enter');
              const last = await geometry(field);
              assert(last.atBottom && last.caret === (await field.inputValue()).length, JSON.stringify(last));
              const button = await action.boundingBox();
              assert(button && button.y + button.height <= 335, JSON.stringify(button));
              await sheet.locator('#sheet-grip').press('Enter');
              await page.locator('#comments[data-pos="m"]').waitFor();
            }
            assert.deepEqual(errors, []);
            console.log(`Comment editors at ${width}px, ${colorScheme}, Text ${text}`);
          } finally {
            await context.close();
          }
        }
      }
    }
  } finally {
    await browser.close();
  }
})().catch(error => { console.error(error); process.exitCode = 1; });
