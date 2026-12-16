// Local Markdown preview only: PREVIEW_FILE is /raw of tests/fixtures/markdown-pins.md; CHROME, NODE_PATH
// and optional SHOTS as in markdown-diagram-controls.cjs. Pins of comments made on the page as it was
// before 0.9.4 (the anchors below come from its own script) stay on what they were put on.
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const { pathToFileURL } = require('node:url');
const { chromium } = require('playwright-core');

const preview = path.resolve(process.env.PREVIEW_FILE || '/tmp/markdown-pins-preview.html');
assert.ok(fs.existsSync(preview), `Preview not found: ${preview}`);
const cell = (table, column) => `table:nth-of-type(${table}) > tbody > tr > td:nth-of-type(${column})`;
// [old selector, old text, where it must be now]
const anchors = [
  ['h2:nth-of-type(1)', '1. Введение', ['h2', 0]],
  // Where a front matter without a list made one more h2.
  ['h2:nth-of-type(2)', '1. Введение', ['h2', 0]],
  ['h2:nth-of-type(3)', '2. Требования', ['h2', 1]],
  ['p:nth-of-type(2)', 'Текст введения.', ['main > p', 0]],
  ['img', 'Схема стенда', ['img', 0]],
  ['body > p:nth-of-type(3) > img', 'Схема стенда', ['img', 0]],
  [cell(1, 2), 'Нет', ['td', 1]],
  [cell(2, 2), 'Нет', ['td', 3]],
  ['pre:nth-of-type(1)', 'flowchart LR A[Вход] --> B[Выход]', ['pre', 0]],
  ['pre:nth-of-type(2)', 'После схемы', ['pre', 1]],
  ['pre:nth-of-type(3)', 'flowchart LR A[Модуль (RS-485)] --> B', ['pre', 2]],
  // A heading the comment asked to rename: no element has the old text.
  ['h2:nth-of-type(2)', 'Старое название', ['h2', 1]],
];

(async () => {
  const browser = await chromium.launch({ executablePath: process.env.CHROME || '/usr/bin/google-chrome', args: ['--no-sandbox'] });
  try {
    for (const [width, colorScheme] of [[390, 'light'], [390, 'dark'], [1280, 'light'], [1280, 'dark']]) {
      const context = await browser.newContext({ viewport: { width, height: 844 }, colorScheme });
      // The pins' layer is a closed shadow root; opened for the test to read it.
      await context.addInitScript(() => {
        const attach = Element.prototype.attachShadow;
        Element.prototype.attachShadow = function (o) { return (window.pinRoot = attach.call(this, { ...o, mode: 'open' })); };
      });
      const page = await context.newPage();
      const errors = [];
      page.on('pageerror', error => errors.push(error.message));
      await page.setContent(`<style>body{margin:0}iframe{border:0;width:100vw;height:100vh}</style>`);
      const html = fs.readFileSync(preview, 'utf8');
      await page.evaluate(source => { const f = document.createElement('iframe'); f.srcdoc = source; document.body.append(f); }, html);
      const frame = await (await page.waitForSelector('iframe')).contentFrame();
      await frame.locator('.diagram svg').first().waitFor();
      const place = async pins => {
        await page.evaluate(list => frames[0].postMessage({ type: 'pins', pins: list }, '*'), pins);
        await frame.waitForFunction(n => window.pinRoot?.querySelectorAll('button.pin').length === n, pins.length);
      };
      for (const [selector, text, [css, index]] of anchors) {
        await place([]);
        await place([{ key: 'k1', label: '1', tone: 'other', fill: 'solid', anchor: { type: 'element', selector, text, x: 0.5, y: 0.5 } }]);
        const off = await frame.evaluate(([css, index]) => {
          const pin = window.pinRoot.querySelector('button.pin');
          const r = document.querySelectorAll(css)[index].getBoundingClientRect();
          return Math.hypot(parseFloat(pin.style.left) - (r.left + r.width / 2), parseFloat(pin.style.top) - (r.top + r.height / 2));
        }, [css, index]);
        assert.ok(off < 2, `${width}px ${colorScheme}: ${selector} «${text}» is ${Math.round(off)} px off`);
      }

      const broken = frame.locator('pre').nth(2);
      assert.equal((await broken.innerText()).trim(), 'flowchart LR\n  A[Модуль (RS-485)] --> B', 'a diagram with a syntax error shows its source');
      assert.equal(await frame.locator('.diagram').count(), 1, 'only the drawn diagram has controls');
      assert.equal(await frame.locator('.document-meta-note').innerText(), 'Примечание · Первая строка примечания, вторая строка примечания.');
      assert.deepEqual(await frame.locator('.document-meta-checks code').allInnerTexts(), ['tests/fixtures/markdown-pins.md', 'tests/browser/markdown-pins.cjs']);

      const wide = frame.locator('table').last();
      const size = () => wide.evaluate(t => ({ scroll: t.scrollWidth, client: t.clientWidth, right: t.getBoundingClientRect().right, page: document.documentElement.clientWidth }));
      const shown = await size();
      assert.ok(shown.right <= shown.page, 'a wide table stays inside the page');
      assert.ok(shown.scroll > shown.client, 'and scrolls on its own');
      assert.equal(await frame.evaluate(() => document.documentElement.scrollWidth), shown.page, 'the page does not scroll sideways');
      if (process.env.SHOTS) {
        fs.mkdirSync(process.env.SHOTS, { recursive: true });
        await page.screenshot({ path: path.join(process.env.SHOTS, `markdown-pins-${width}-${colorScheme}.png`) });
      }
      assert.deepEqual(errors, [], `${width}px ${colorScheme} page errors`);
      console.log(`passed ${width}px ${colorScheme}`);
      await context.close();
    }

    // Print: nothing is cut off at the sheet's edge, and no controls.
    const page = await browser.newPage({ viewport: { width: 794, height: 1123 } });
    await page.goto(pathToFileURL(preview).href);
    await page.locator('.diagram svg').first().waitFor();
    await page.emulateMedia({ media: 'print' });
    assert.equal(await page.locator('table').last().evaluate(t => getComputedStyle(t).overflowX), 'visible');
    assert.equal(await page.evaluate(() => document.documentElement.scrollWidth), 794, 'a wide table fits the sheet');
    assert.equal(await page.locator('.diagram-toolbar').first().isVisible(), false);
    if (process.env.SHOTS) await page.pdf({ path: path.join(process.env.SHOTS, 'markdown-print.pdf'), format: 'A4' });
    console.log('passed print');
  } finally {
    await browser.close();
  }
})().catch(error => { console.error(error); process.exitCode = 1; });
