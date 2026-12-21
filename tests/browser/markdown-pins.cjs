// Local Markdown preview only: PREVIEW_FILE is /raw of tests/fixtures/markdown-pins.md; CHROME, NODE_PATH
// and optional SHOTS as in markdown-diagram-controls.cjs. Pins of comments made on the page as it was
// before 0.9.4 (the anchors below come from its own script) stay on what they were put on; so do pins of
// 0.9.5 to 0.11.0, and a pin whose text was changed since.
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const { pathToFileURL } = require('node:url');
const { chromium } = require('playwright-core');

const preview = path.resolve(process.env.PREVIEW_FILE || '/tmp/markdown-pins-preview.html');
assert.ok(fs.existsSync(preview), `Preview not found: ${preview}`);
const cell = (table, column) => `table:nth-of-type(${table}) > tbody > tr > td:nth-of-type(${column})`;
const LONG = fs.readFileSync(path.join(__dirname, '../fixtures/markdown-pins.md'), 'utf8').match(/^Длинный абзац.*$/m)[0].slice(0, 200).trim();
assert.equal(LONG.length, 199);
// [old selector, old text, where it must be now (null: not found), whether the file was replaced since]
const anchors = [
  ['h2:nth-of-type(1)', '1. Введение', ['h2', 0]],
  ['h2:nth-of-type(2)', '2. Требования', ['h2', 1]],
  ['p:nth-of-type(2)', 'Текст введения.', ['main > p', 0]],
  // An image: its paragraph was picked, which has no text.
  ['body > p:nth-of-type(3)', '', ['main > p', 1]],
  ['body > p:nth-of-type(7)', '', ['main > p', 5]],
  [cell(1, 2), 'Нет', ['td', 1]],
  [cell(2, 2), 'Нет', ['td', 3]],
  ['pre:nth-of-type(1)', 'flowchart LR A[Вход] --> B[Выход]', ['pre', 0]],
  ['pre:nth-of-type(2)', 'После схемы', ['pre', 1]],
  ['pre:nth-of-type(3)', 'flowchart LR A[Модуль (RS-485)] --> B', ['pre', 2]],
  ['pre:nth-of-type(4)', 'flowchart LR C[Запрос] --> D[Ответ]', ['pre', 3]],
  // The same paragraph twice: before a diagram, whose labels are not paragraphs, and after it.
  ['body > p:nth-of-type(4)', 'Готово.', ['main > p', 2]],
  ['body > p:nth-of-type(6)', 'Готово.', ['main > p', 4]],
  // The text was changed as the comment asked and no element has it: the number finds the place. Front matter
  // was one paragraph and diagrams were <pre> in it.
  ['h2:nth-of-type(2)', 'Старое название', ['h2', 1], true],
  ['body > p:nth-of-type(2)', 'Старый абзац.', ['main > p', 0], true],
  ['p:nth-of-type(10) > a', 'в старом документе', ['main > p > a', 0], true],
  ['pre:nth-of-type(2)', 'Старый код', ['pre', 1], true],
  ['pre:nth-of-type(4)', 'flowchart LR X[Старая] --> Y[Схема]', ['pre', 3], true],
  ['div', 'Старая вставка', ['main > div:not(.diagram)', 0], true],
  // The same for a comment made now, whose numbers are today's.
  ['main > p:nth-of-type(1)', 'Старый абзац.', ['main > p', 0], true],
  ['main div.diagram:nth-of-type(2)', 'flowchart LR X[Старая] --> Y[Схема]', ['.diagram', 1], true],
  // From 0.9.5 to 0.11.0 each table was in a <div>, counted with the diagrams' ones.
  [`div.table-wrap:nth-of-type(2) > ${cell(1, 2).replace(/:nth-of-type\(1\)/, '')}`, 'Нет', ['td', 3]],
  ['div.diagram:nth-of-type(3) > div.diagram-viewport > pre.mermaid', 'Вход Выход', ['pre', 0]],
  // A click on the drawing itself: no text, only the old count tells which diagram.
  ['div.diagram:nth-of-type(3) > div.diagram-viewport > pre.mermaid > svg.flowchart', '', ['.diagram svg', 0]],
  ['div.diagram:nth-of-type(4) > div.diagram-viewport > pre.mermaid > svg.flowchart', '', ['.diagram svg', 1]],
  // Its controls: the scale in their text changes.
  ['div.diagram:nth-of-type(1) > div.diagram-toolbar', 'Fit − 7% +', ['.diagram-toolbar', 0]],
  // Stored without the space that was its 200th character.
  ['p:nth-of-type(2)', LONG, ['main > p', 7]],
  // A cell whose «Нет» was changed as asked: another cell that still says it does not take the pin.
  [cell(2, 1), 'Нет', ['td', 2], true],
  // So does a text that the document repeats.
  ['p:nth-of-type(2)', 'Готово.', ['main > p', 0], true],
  // An image that got a caption: another image does not take the pin.
  ['body > p:nth-of-type(2)', '', ['main > p', 0], true],
  // An agent's comment without text stays by its selector.
  ['main > p:nth-of-type(1)', '', ['main > p', 0]],
  // The element itself is in a closed <details>: the same text shown elsewhere does not take its pin.
  ['details > p:nth-of-type(2)', 'Готово.', ['details > p', 1]],
  // The old text is kept in a closed <details>: the pin does not go where nothing is shown.
  ['main > p:nth-of-type(1)', 'Абзац закрытого блока.', ['main > p', 0], true],
  // A tag that is no CSS selector as it is, pasted from Word.
  ['div > o\\:p', 'Другой текст', ['o\\:p', 0], true],
  // A front matter line was a paragraph and is not one now: the document's own first paragraph does not take its pin.
  ['body > p:nth-of-type(1)', 'id: markdown-pins-test status: agreed', null],
  ['p:nth-of-type(1)', 'id: markdown-pins-test status: draft', null, true],
  // An image, its address without the <body>.
  ['p:nth-of-type(3)', '', ['main > p', 1]],
  // Rewritten as asked: a paragraph that only starts with the old text does not take the pin.
  ['p:nth-of-type(5)', 'Подпись', ['main > p', 3], true],
  // Another diagram was added before the commented one.
  ['div.diagram:nth-of-type(2) > div.diagram-viewport > pre.mermaid', 'flowchart LR A[Вход] --> B[Выход]', ['pre', 0]],
  // The <div> itself, whose table was changed since.
  ['div.table-wrap:nth-of-type(2)', 'Старая таблица', ['table', 1], true],
  // The only table of its file from 0.9.5 to 0.11.0: no number in its address.
  ['div.table-wrap > table > tbody > tr > td:nth-of-type(2)', 'Было', ['td', 1], true],
  // A column and a link renamed as asked: another one that still has the old text does not take the pin.
  ['table:nth-of-type(2) > thead > tr > th:nth-of-type(1)', 'Есть', ['th', 2], true],
  ['p:nth-of-type(12) > a:nth-of-type(1)', 'подробнее', ['main > p > a', 2], true],
  // A link of an unchanged file is found by its text.
  ['p:nth-of-type(12) > a:nth-of-type(1)', 'подробнее', ['main > p > a', 3]],
  // A form whose fields take the place of its properties: its pin is lost, not every pin.
  ['form', 'Форма', null],
];

// The pins' layer is a closed shadow root; opened for the test to read it.
const openLayer = () => {
  const attach = Element.prototype.attachShadow;
  Element.prototype.attachShadow = function (o) { return (window.pinRoot = attach.call(this, { ...o, mode: 'open' })); };
};
const pin = (key, selector, text, replaced) => ({ key, label: '1', tone: 'other', fill: 'solid', replaced, anchor: { type: 'element', selector, text, x: 0.5, y: 0.5 } });

(async () => {
  const browser = await chromium.launch({ executablePath: process.env.CHROME || '/usr/bin/google-chrome', args: ['--no-sandbox'] });
  try {
    for (const [width, colorScheme] of [[390, 'light'], [390, 'dark'], [1280, 'light'], [1280, 'dark']]) {
      const context = await browser.newContext({ viewport: { width, height: 844 }, colorScheme });
      await context.addInitScript(openLayer);
      const page = await context.newPage();
      const errors = [];
      page.on('pageerror', error => errors.push(error.message));
      await page.setContent(`<style>body{margin:0}iframe{border:0;width:100vw;height:100vh}</style>`);
      const html = fs.readFileSync(preview, 'utf8');
      await page.evaluate(source => { const f = document.createElement('iframe'); f.srcdoc = source; document.body.append(f); }, html);
      const frame = await (await page.waitForSelector('iframe')).contentFrame();
      await frame.locator('.diagram svg').first().waitFor();
      const place = async (pins, drawn = pins.length) => {
        await page.evaluate(list => frames[0].postMessage({ type: 'pins', pins: list }, '*'), pins);
        await frame.waitForFunction(n => window.pinRoot?.querySelectorAll('button.pin').length === n, drawn);
      };
      for (const [selector, text, now, replaced] of anchors) {
        await place([]);
        if (!now) { await place([pin('k1', selector, text, replaced), pin('k2', 'h1,h2', '1. Введение')], 1); continue; }
        await place([pin('k1', selector, text, replaced)]);
        const off = await frame.evaluate(([css, index]) => {
          const pin = window.pinRoot.querySelector('button.pin');
          const r = document.querySelectorAll(css)[index].getBoundingClientRect();
          return Math.hypot(parseFloat(pin.style.left) - (r.left + r.width / 2), parseFloat(pin.style.top) - (r.top + r.height / 2));
        }, now);
        assert.ok(off < 2, `${width}px ${colorScheme}: ${selector} «${text}» is ${Math.round(off)} px off`);
      }

      // A comment pressed in the list scrolls the page to its pin.
      await place([]);
      await place([pin('k1', 'h2:nth-of-type(5)', '5. Длинный абзац и закрытый блок')]);
      await page.evaluate(() => frames[0].postMessage({ type: 'show', key: 'k1' }, '*'));
      await frame.waitForFunction(() => scrollY > 500);
      await page.waitForTimeout(900); // the scroll is smooth
      await frame.evaluate(() => scrollTo({ top: 0, behavior: 'instant' }));
      // A text that appears after the pins were placed takes its pin.
      await place([]);
      await place([pin('k1', 'main > p:nth-of-type(1)', 'Появилось позже')]);
      const late = frame.locator('main > p').nth(2), was = await late.textContent();
      await late.evaluate(p => { p.textContent = 'Появилось позже'; });
      await frame.waitForFunction(() => {
        const r = document.querySelectorAll('main > p')[2].getBoundingClientRect();
        return Math.abs(parseFloat(window.pinRoot.querySelector('button.pin').style.top) - r.top - r.height / 2) < 2;
      });
      await late.evaluate((p, text) => { p.textContent = text; }, was);

      // In a closed <details> the text is not shown, and the pin is not lost.
      await place([]);
      await place([pin('k1', 'details > p', 'Абзац закрытого блока.'), pin('k2', 'details', 'Подробнее Абзац закрытого блока. Готово.')]);
      await place([]);

      // A diagram is commented by its source, wherever it is clicked.
      await page.evaluate(() => {
        addEventListener('message', e => { if (e.data.type === 'anchor') window.anchor = e.data.anchor; });
        frames[0].postMessage({ type: 'mode', on: true }, '*');
      });
      for (const part of ['.diagram svg', '.diagram-toolbar']) {
        await page.evaluate(() => { delete window.anchor; });
        await frame.locator(part).first().click({ position: { x: 3, y: 3 } });
        await page.waitForFunction(() => window.anchor);
        assert.equal(await page.evaluate(() => window.anchor.text), 'flowchart LR A[Вход] --> B[Выход]', part);
        assert.match(await page.evaluate(() => window.anchor.selector), /^main /, 'today\'s numbers are told from those before 0.9.4');
      }
      await page.evaluate(() => frames[0].postMessage({ type: 'mode', on: false }, '*'));

      const broken = frame.locator('pre').nth(2);
      assert.equal((await broken.innerText()).trim(), 'flowchart LR\n  A[Модуль (RS-485)] --> B', 'a diagram with a syntax error shows its source');
      assert.equal(await frame.locator('.diagram').count(), 3, 'only the drawn diagrams have controls');
      assert.equal(await frame.locator('.document-meta-note').innerText(), 'Примечание · Первая строка примечания, вторая строка примечания.');
      assert.deepEqual(await frame.locator('.document-meta-checks code').allInnerTexts(), ['tests/fixtures/markdown-pins.md', 'tests/browser/markdown-pins.cjs: только вручную', 'без пояснения']);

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

    // Small documents: what the numbers count depends on all of a document.
    const html = fs.readFileSync(preview, 'utf8');
    const small = async source => {
      const page = await browser.newPage({ viewport: { width: 1280, height: 2000 } });
      await page.addInitScript(openLayer);
      await page.setContent('<iframe style="width:900px;height:1900px"></iframe>');
      const frame = await (await page.waitForSelector('iframe')).contentFrame();
      await frame.setContent(html.replace(/const SOURCE = "(?:[^"\\]|\\.)*";/, () => `const SOURCE = ${JSON.stringify(source)};`));
      if (source.includes('```mermaid')) await frame.locator('.diagram svg').last().waitFor();
      await page.evaluate(() => addEventListener('message', e => { if (e.data.type === 'anchor') window.anchor = e.data.anchor; }));
      const stays = async (selector, text, css, index, replaced) => {
        await page.evaluate(() => frames[0].postMessage({ type: 'pins', pins: [] }, '*'));
        await frame.waitForFunction(() => !window.pinRoot.querySelector('button.pin'));
        await page.evaluate(list => frames[0].postMessage({ type: 'pins', pins: list }, '*'), [pin('k1', selector, text, replaced)]);
        await frame.waitForFunction(() => window.pinRoot.querySelector('button.pin'));
        const off = await frame.evaluate(([css, index]) => {
          const pin = window.pinRoot.querySelector('button.pin'), r = document.querySelectorAll(css)[index].getBoundingClientRect();
          return Math.hypot(parseFloat(pin.style.left) - (r.left + r.width / 2), parseFloat(pin.style.top) - (r.top + r.height / 2));
        }, [css, index]);
        assert.ok(off < 2, `${selector} «${text}» is ${Math.round(off)} px off ${css} ${index}`);
      };
      const click = async locator => {
        await page.evaluate(() => { delete window.anchor; frames[0].postMessage({ type: 'mode', on: true }, '*'); });
        await locator.click({ position: { x: 3, y: 3 } });
        await page.waitForFunction(() => window.anchor);
        await page.evaluate(() => frames[0].postMessage({ type: 'mode', on: false }, '*'));
        return page.evaluate(() => window.anchor);
      };
      return { frame, stays, click };
    };
    // Front matter without a list was a heading in the numbers before 0.9.4.
    await (await small('---\nid: short\nstatus: agreed\n---\n\n## 1. Первый\n\n## 2. Новое название\n\n## 3. Третий\n'))
      .stays('h2:nth-of-type(3)', '2. Старое название', 'h2', 1, true);
    // Changed as asked, while the next one, where the number before 0.9.4 leads now, still has the old text.
    const gif = '(data:image/gif;base64,R0lGODlhAQABAIAAAAAAAP///yH5BAEAAAAALAAAAAABAAEAAAIBRAA7)';
    const item = text => `- ${text}\n- прочее\n\n`;
    const same = await small(`---\nid: same\ntests:\n- a.py\n---\n\n${item('409: другой текст')}${item('409: занято')}${item('409: занято')}`
      + `![один]${gif} Подпись.\n\n![два]${gif}\n\nСм. [новое](#a).\n\nСм. [подробнее](#b).\n\n<div class="note">Новая заметка</div>\n<div class="note">Вторая</div>\n\n> <div class="note">Чужая</div>\n`);
    await same.stays('ul:nth-of-type(2) > li:nth-of-type(1)', '409: занято', 'li', 0, true);
    await same.stays('p:nth-of-type(2)', '', 'main > p', 0, true);
    await same.stays('p:nth-of-type(4) > a', 'подробнее', 'main > p > a', 0, true);
    await same.stays('body > div.note:nth-of-type(1)', 'Старая заметка', 'main > div.note', 0, true);
    // Two diagrams that begin alike, below a table: a comment made now stays on the one that was clicked.
    const draw = more => `\`\`\`mermaid\nflowchart LR\n  M[Сейчас] --> N[Станет]\n${more}\`\`\`\n\n`;
    const alike = await small(`| A | B |\n| --- | --- |\n| 1 | 2 |\n\n${draw('  N --> O[Потом]\n')}${draw('')}`);
    const second = await alike.click(alike.frame.locator('.diagram svg').nth(1));
    await alike.stays(second.selector, second.text, '.diagram svg', 1);
    // A comment on a diagram's controls goes with its diagram when another one was added above.
    await alike.stays('main div.diagram:nth-of-type(2) > div.diagram-toolbar > button:nth-of-type(1)', 'flowchart LR M[Сейчас] --> N[Станет] N --> O[Потом]', '.diagram pre', 0, true);
    console.log('passed small documents');

    // An HTML file replaced since the comment: the selector has the last word, the text may be what the
    // comment asked to change. Not replaced, the text says which element (html-pin-states.cjs).
    const file = await browser.newPage({ viewport: { width: 1280, height: 844 } });
    await file.addInitScript(openLayer);
    await file.setContent('<iframe style="width:900px;height:600px"></iframe>');
    const own = await (await file.waitForSelector('iframe')).contentFrame();
    await own.setContent('<!doctype html><h2>New name</h2><p>Text.</p><h2>Old name</h2>' + html.slice(html.lastIndexOf('<script>')));
    await own.waitForFunction(() => window.pinRoot);
    await file.evaluate(list => frames[0].postMessage({ type: 'pins', pins: list }, '*'), [pin('k1', 'h2:nth-of-type(1)', 'Old name', true)]);
    await own.waitForFunction(() => window.pinRoot.querySelector('button.pin'));
    assert.ok(await own.evaluate(() => {
      const r = document.querySelector('h2').getBoundingClientRect();
      return Math.abs(parseFloat(window.pinRoot.querySelector('button.pin').style.top) - (r.top + r.height / 2)) < 2;
    }), 'a pin on an HTML file stays by its selector');
    console.log('passed html');

    // Print: nothing is cut off at the sheet's edge, also in a zoomed diagram, and no controls.
    const page = await browser.newPage({ viewport: { width: 794, height: 1123 } });
    await page.goto(pathToFileURL(preview).href);
    await page.locator('.diagram svg').first().waitFor();
    for (const zoom of await page.getByRole('button', { name: 'Zoom in' }).all()) for (let i = 0; i < 4; i++) await zoom.click();
    const cut = () => page.locator('.diagram').evaluateAll(all => all.filter(d => {
      const svg = d.querySelector('svg').getBoundingClientRect(), view = d.querySelector('.diagram-viewport').getBoundingClientRect();
      return svg.right > view.right || svg.bottom > view.bottom;
    }).length);
    assert.ok(await cut() > 0, 'a zoomed diagram is wider than its frame');
    await page.emulateMedia({ media: 'print' });
    assert.equal(await cut(), 0, 'diagrams are not cut off');
    assert.equal(await page.locator('table').last().evaluate(t => getComputedStyle(t).overflowX), 'visible');
    assert.equal(await page.evaluate(() => document.documentElement.scrollWidth), 794, 'a wide table fits the sheet');
    assert.equal(await page.locator('.diagram-toolbar').first().isVisible(), false);
    if (process.env.SHOTS) await page.pdf({ path: path.join(process.env.SHOTS, 'markdown-print.pdf'), format: 'A4' });
    console.log('passed print');
  } finally {
    await browser.close();
  }
})().catch(error => { console.error(error); process.exitCode = 1; });
