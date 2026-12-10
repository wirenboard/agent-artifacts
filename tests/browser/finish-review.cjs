// HTTPS loopback Workspace fixture, with a disposable artifact for each case.
// FIXTURE_JSON provides the signed browser cookie and Drive-backed test items.
const assert = require('node:assert/strict');
const fs = require('node:fs');
const { chromium } = require('playwright-core');
const fixture = JSON.parse(fs.readFileSync(process.env.FIXTURE_JSON, 'utf8'));
const widths = [320, 380, 899, 900, 1280];
const themes = ['light', 'dark'];
const sizes = ['normal', 'large', 'larger'];
const cases = process.env.AA_FINISH_CASES?.split(',').map(Number);

async function rect(action) {
  await action.waitFor();
  const box = await action.boundingBox();
  assert(Math.abs(box.height - 48) < 0.25, JSON.stringify(box));
  return box;
}

function same(a, b) {
  for (const key of ['x', 'y', 'width', 'height']) {
    assert(Math.abs(a[key] - b[key]) <= 1, `${key}: ${a[key]} vs ${b[key]}`);
  }
}

(async () => {
  const browser = await chromium.launch({executablePath: process.env.CHROME, args: ['--no-sandbox']});
  try {
    let i = 0;
    for (const width of widths) for (const colorScheme of themes) for (const text of sizes) {
      const index = i++;
      if (cases && !cases.includes(index)) continue;
      const item = fixture.items[index];
      const desktop = width >= 900;
      const context = await browser.newContext({viewport: {width, height: 800}, colorScheme,
        ignoreHTTPSErrors: true, hasTouch: !desktop, isMobile: !desktop});
      try {
        await context.addCookies([{name: fixture.cookie_name, value: fixture.cookie,
          url: fixture.main, secure: true, httpOnly: true, sameSite: 'Lax'}]);
        await context.addInitScript(({colorScheme, text}) => {
          if (window === window.top) {
            localStorage.setItem('aa-theme', colorScheme);
            localStorage.setItem('agent-artifacts:text-size', text);
          }
        }, {colorScheme, text});
        const page = await context.newPage();
        page.setDefaultTimeout(7000);
        const errors = [];
        page.on('pageerror', error => errors.push(error.message));
        page.on('requestfailed', request => {
          if (request.resourceType() === 'stylesheet') errors.push(`${request.failure().errorText} ${request.url()}`);
        });
        page.on('response', response => {
          if (response.request().resourceType() === 'stylesheet' && response.status() >= 400) {
            errors.push(`Stylesheet HTTP ${response.status()}`);
          }
        });
        assert.equal((await page.goto(item.url)).status(), 200);
        assert.deepEqual(errors, []);
        assert(await page.locator('link[href*="/site.css"]').evaluate(el => !!el.sheet));
        const foot = page.locator('#sheet-foot');
        const panel = page.locator('#comments');
        const open = () => (desktop ? page.locator('#comments-toggle') : page.locator('#strip-text')).click();
        const finish = foot.getByRole('button', {name: 'Finish review…', exact: true});
        const confirm = foot.getByRole('button', {name: 'Finish review', exact: true});
        const preview = foot.getByRole('button', {name: /^Review drafts · 1$/});
        const back = foot.getByRole('button', {name: 'Back', exact: true});
        const send = foot.getByRole('button', {name: 'Send comments', exact: true});
        const publish = foot.getByRole('button', {name: 'Publish comments', exact: true});
        const finalNote = panel.getByRole('textbox', {name: 'Final note, optional'});
        const general = panel.getByRole('textbox', {name: 'General comment, optional'});
        const publishOnly = foot.getByRole('radio', {name: 'Only publish'});
        const sendToAgent = foot.getByRole('radio', {name: 'Send to agent'});
        const action = async (button, label, status = 201) => {
          let continueRequest;
          const ready = new Promise(resolve => { continueRequest = resolve; });
          await page.route(item.url + '/review', async route => {
            await ready;
            await route.continue();
          }, {times: 1});
          const response = page.waitForResponse(r => r.url() === item.url + '/review' &&
            r.request().method() === 'POST');
          try {
            await button.click();
            const busy = foot.getByRole('button', {name: label, exact: true});
            await busy.waitFor();
            assert(await busy.isDisabled());
            assert.equal(await busy.getAttribute('aria-busy'), 'true');
            assert(await back.isDisabled());
            assert(await panel.locator('.general textarea').evaluate(area => area.readOnly));
          } finally {
            continueRequest();
          }
          const res = await response;
          assert.equal(res.status(), status);
          const data = res.request().postDataJSON();
          assert.equal(data.submission.version, item.version_url.split('/').at(-1));
          return data;
        };
        const checkReviewField = async (field) => {
          if (desktop) return;
          const long = 'Long review note to exercise wrapping and scrolling.\n'.repeat(16);
          await field.fill(long);
          await page.setViewportSize({width, height: 452});
          await page.waitForFunction(() => document.body.style.getPropertyValue('--visual-height') === '452px');
          await field.evaluate(el => el.setSelectionRange(19, 19));
          const compact = await field.boundingBox();
          const grip = panel.locator('#sheet-grip');
          await grip.evaluate(el => el.click());
          await page.locator('#comments[data-full-editor="review"]').waitFor();
          const expanded = await field.boundingBox();
          assert(expanded.height > compact.height + 30 && width - expanded.width < 26, JSON.stringify({compact,expanded}));
          assert(await field.evaluate(el => el === document.activeElement && el.selectionStart === 19));
          assert.equal(await field.inputValue(), long);
          await grip.evaluate(el => el.click());
          await page.locator('#comments[data-pos="m"]').waitFor();
          await page.setViewportSize({width, height: 800});
        };
        const add = async (text) => {
          await panel.getByRole('button', {name: 'Add comment', exact: true}).click();
          const spot = page.frameLocator('#frame').locator('#check-label');
          if (desktop) await spot.click();
          else await spot.tap();
          const field = panel.getByRole('textbox', {name: 'Comment', exact: true});
          if (!desktop) {
            const long = 'Long comment line for checking the mobile editor.\n'.repeat(16);
            await field.fill(long);
            await page.setViewportSize({width,height:452});
            await page.waitForFunction(() => document.body.style.getPropertyValue('--visual-height') === '452px');
            await field.evaluate(el => el.setSelectionRange(17,17));
            const compact = await field.boundingBox();
            const grip = panel.locator('#sheet-grip');
            const hold = await grip.boundingBox();
            const point = {x:hold.x+hold.width/2,y:hold.y+hold.height/2};
            const devtools = await context.newCDPSession(page);
            await devtools.send('Input.dispatchTouchEvent',{type:'touchStart',touchPoints:[point]});
            for (const y of [point.y/2,10]) {
              await devtools.send('Input.dispatchTouchEvent',{type:'touchMove',touchPoints:[{x:point.x,y}]});
            }
            await devtools.send('Input.dispatchTouchEvent',{type:'touchEnd',touchPoints:[]});
            await page.locator('#comments[data-pos="f"][data-full-editor="compose"]').waitFor();
            const expanded = await field.boundingBox();
            assert(expanded.height > compact.height + 70 && width-expanded.width < 26);
            assert(await field.evaluate(el => document.activeElement===el && el.selectionStart===17));
            assert.equal(await field.inputValue(), long);
            await grip.press('Enter');
            await page.locator('#comments[data-pos="m"]').waitFor();
            await page.setViewportSize({width,height:800});
          }
          await field.fill(text);
          await panel.getByRole('button', {name: 'Add', exact: true}).click();
          if (!desktop && !await preview.isVisible()) await page.locator('#strip-text').click();
          await preview.waitFor();
        };
        await open();
        const addInHeader = panel.locator('.head').getByRole('button', {name: 'Add comment', exact: true});
        const heading = panel.getByText('Comments', {exact: true}).first();
        assert(await addInHeader.evaluate(el => !el.classList.contains('pri')));
        const textRight = await heading.evaluate(el => {
          const range = document.createRange();
          range.selectNodeContents(el);
          return range.getBoundingClientRect().right;
        });
        assert((await addInHeader.boundingBox()).x - textRight >= 4);
        assert.equal(await preview.count(), 0);
        const emptyReview = foot.getByRole('button', {name: 'General comment…', exact: true});
        await emptyReview.click();
        await checkReviewField(general);
        await general.fill('A note can be sent without pins.');
        assert(await send.isEnabled());
        await general.fill('');
        assert(await send.isDisabled());
        await back.click();
        const left = await rect(finish);
        await finish.click();
        await checkReviewField(finalNote);
        await finalNote.fill('Final note');
        await back.click();
        assert(await finish.evaluate(el => el === document.activeElement));
        same(left, await rect(finish));
        await add('Draft content');
        same(left, await rect(finish));
        const right = await rect(preview);
        const draft = panel.locator('#sheet-body .it.dr').filter({hasText: 'Draft content'});
        await draft.click();
        const draftDone = panel.getByRole('button', {name: 'Edit', exact: true});
        await draftDone.waitFor();
        assert(await panel.getByRole('button',{name:'Delete',exact:true}).isVisible());
        await panel.getByRole('button',{name:'Delete',exact:true}).click();
        await page.locator('#toast').getByRole('button',{name:'Undo',exact:true}).click();
        if (!desktop && await panel.getAttribute('data-pos') === 'strip') await open();
        await draft.click();
        await draftDone.waitFor();
        same(left, await rect(finish));
        same(right, await rect(preview));
        const savedPreview = process.env.AA_FINISH_PREVIEW_DIR &&
          colorScheme === 'dark' && text === 'larger';
        const layout = desktop ? 'desktop' : 'mobile';
        if (savedPreview) await panel.screenshot({path: `${process.env.AA_FINISH_PREVIEW_DIR}/draft-footer-${layout}.png`});
        await finish.press('Enter');
        await back.click();
        assert(await draftDone.isVisible());
        assert(await finish.evaluate(el => el === document.activeElement));
        await draftDone.click();
        const editor = panel.getByRole('textbox', {name: 'Edit the draft', exact: true});
        assert.equal(await finish.count(), 0);
        if (!desktop) {
          const card = panel.locator('.editing-draft');
          const grip = panel.locator('#sheet-grip');
          const long = 'A saved comment with enough detail to exercise the scroll.\n'.repeat(21);
          await editor.fill(long);
          await page.setViewportSize({width, height: 452});
          await page.waitForFunction(() => document.body.style.getPropertyValue('--visual-height') === '452px');
          await editor.evaluate(el => el.setSelectionRange(28, 28));
          const middle = await editor.boundingBox();
          const bounds = await card.boundingBox();
          assert(Math.abs(middle.x - bounds.x - (bounds.width - middle.width) / 2) < 1);
          assert(bounds.width - middle.width < 26);
          const devtools = await context.newCDPSession(page);
          const gripRect = await grip.boundingBox();
          const x = gripRect.x + gripRect.width / 2;
          const y = gripRect.y + gripRect.height / 2;
          await devtools.send('Input.dispatchTouchEvent', {type:'touchStart',touchPoints:[{x,y}]});
          await devtools.send('Input.dispatchTouchEvent', {type:'touchMove',touchPoints:[{x,y:Math.max(10,y/2)}]});
          await devtools.send('Input.dispatchTouchEvent', {type:'touchMove',touchPoints:[{x,y:10}]});
          await devtools.send('Input.dispatchTouchEvent', {type:'touchEnd',touchPoints:[]});
          await page.locator('#comments[data-pos="f"]').waitFor();
          const full = await editor.boundingBox();
          assert(full.height > middle.height + 35, JSON.stringify({
            middle, full, layout: await editor.evaluate(el => {
              const layout = [];
              for (let node = el; node && node.id !== 'stage'; node = node.parentElement) {
                const {height,display,gridTemplateRows,flex} = getComputedStyle(node);
                layout.push([node.id || node.className || node.tagName,height,display,gridTemplateRows,flex]);
              }
              return layout;
            }),
          }));
          assert(Math.abs(full.width - middle.width) < 1);
          assert(await editor.evaluate(el => el === document.activeElement &&
            el.selectionStart === 28 && el.scrollHeight > el.clientHeight));
          await panel.getByRole('button', {name: 'Save', exact: true}).waitFor();
          if (savedPreview) {
            await page.locator('#toast').waitFor({state: 'hidden'});
            await panel.screenshot({path: process.env.AA_FINISH_PREVIEW_DIR + '/draft-editor-mobile.png'});
          }
          await grip.press('Enter');
          await page.locator('#comments[data-pos="m"]').waitFor();
          assert.equal(await editor.inputValue(), long);
          assert((await editor.boundingBox()).height < full.height);
          await page.setViewportSize({width, height: 800});
        }
        await panel.getByRole('button', {name: 'Cancel', exact: true}).click();
        assert(await draftDone.isVisible());
        await preview.click();
        assert.equal(await panel.getByRole('link', {name: 'Reviewed version'}).getAttribute('href'), new URL(item.version_url).pathname);
        same(left, await rect(back));
        same(right, await rect(send));
        await general.fill('Round note');
        assert(await publishOnly.isVisible());
        await general.blur();
        await publishOnly.click();
        assert(await publishOnly.evaluate(el => el === document.activeElement));
        same(right, await rect(publish));
        await back.click();
        assert(await preview.evaluate(el => el === document.activeElement));
        await finish.click();
        assert.equal(await finalNote.inputValue(), 'Final note');
        await panel.getByText('1 draft will be published.', {exact: true}).waitFor();
        assert.equal(await general.count(), 0);
        assert.equal(await publishOnly.count(), 0);
        same(left, await rect(back));
        same(right, await rect(confirm));
        await back.click();
        await preview.click();
        assert.equal(await publishOnly.getAttribute('aria-checked'), 'true');
        assert.equal(await general.inputValue(), 'Round note');
        const requestsEdits = text === 'large';
        if (requestsEdits) {
          await sendToAgent.click();
          same(right, await rect(send));
        }
        const published = await action(requestsEdits ? send : publish, requestsEdits ? 'Sending…' : 'Publishing…');
        assert.equal(published.submission.close, false);
        assert.equal(published.agent, requestsEdits ? true : undefined);
        assert.equal(published.text, 'Round note');
        if (!desktop) await open();
        await panel.getByText('Review notes update pending.', {exact: true}).waitFor();
        assert.equal(await panel.getByRole('link', {name: 'Read review notes'}).count(), 0);
        if (!requestsEdits) await panel.getByRole('button', {name: /Discussion ·/}).click();
        await panel.locator('#sheet-body .it').filter({hasText: 'Draft content'}).click();
        assert.equal(await preview.count(), 0);
        const reply = foot.locator('textarea');
        await reply.fill('Unsent reply');
        await reply.blur();
        await finish.click();
        assert.equal(await reply.inputValue(), 'Unsent reply');
        assert(await reply.evaluate(el => el === document.activeElement));
        await reply.fill('');
        await reply.blur();
        await finish.click();
        await panel.getByText(/^Open comments · 2/).waitFor();
        const finished = await action(confirm, 'Finishing…', 202);
        assert.equal(finished.submission.close, true);
        assert.equal(finished.undo, true);
        assert.equal(finished.agent, undefined);
        assert.equal(finished.text, 'Final note');
        assert.notEqual(finished.submission.id, published.submission.id);
        const undoClose = page.locator('#toast').getByRole('button', {name: 'Undo', exact: true});
        await undoClose.waitFor();
        assert.equal(await panel.locator('#sheet-body').getByText('Final note', {exact: true}).count(), 0);
        if (savedPreview) await page.screenshot({path: `${process.env.AA_FINISH_PREVIEW_DIR}/close-undo-${layout}.png`});
        await page.reload();
        await undoClose.waitFor();
        const undoPath = `/review/finish/${finished.submission.id}`;
        const lostUndo = width === 320 && colorScheme === 'dark' && text === 'larger';
        if (lostUndo) {
          await page.route(item.url + undoPath, async route => {
            assert.equal(route.request().method(), 'DELETE');
            const applied = await route.fetch();
            assert.equal(applied.status(), 200);
            await route.abort('connectionreset');
          }, {times: 1});
        }
        await Promise.all([
          page.waitForResponse(r => r.url().endsWith(undoPath) &&
            r.request().method() === (lostUndo ? 'GET' : 'DELETE') && r.status() === 200),
          undoClose.click(),
        ]);
        if (desktop && await panel.isHidden()) await open();
        await finish.waitFor();
        await finish.click();
        assert.equal(await finalNote.inputValue(), 'Final note');
        const committed = await action(confirm, 'Finishing…', 202);
        assert.notEqual(committed.submission.id, finished.submission.id);
        const reopen = foot.getByRole('button', {name: 'Reopen review', exact: true});
        await reopen.waitFor({timeout: 18000});
        await panel.getByText(/^Review finished/).waitFor();
        assert.equal(await undoClose.isVisible(), false);
        if (savedPreview) await panel.screenshot({path: `${process.env.AA_FINISH_PREVIEW_DIR}/reopen-${layout}.png`});
        await reopen.press('Enter');
        await finish.waitFor();
        await finish.click();
        assert.equal(await finalNote.inputValue(), '');
        assert.deepEqual(errors, []);
        console.log(`${width} ${colorScheme} ${text}: stable 48px slots, ${requestsEdits ? 'send' : 'publish-only'}, close, Undo after reload, and reopening passed`);
      } finally {
        await context.close();
      }
    }
  } finally {
    await browser.close();
  }
})().catch(e => { console.error(e); process.exitCode = 1; });
