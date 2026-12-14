// Local Markdown preview only: PREVIEW_FILE, CHROME and NODE_PATH; optional SHOTS.
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const { pathToFileURL } = require('node:url');
const { chromium } = require('playwright-core');

const preview = path.resolve(process.env.PREVIEW_FILE || '/tmp/markdown-render-preview.html');
assert.ok(fs.existsSync(preview), `Preview not found: ${preview}`);

(async () => {
  const browser = await chromium.launch({
    executablePath: process.env.CHROME || '/usr/bin/google-chrome',
    args: ['--no-sandbox'],
  });
  try {
    for (const width of [390, 1280]) {
      for (const colorScheme of ['light', 'dark']) {
        const mobile = width < 600;
        const context = await browser.newContext({
          viewport: { width, height: 844 },
          colorScheme,
          deviceScaleFactor: 1,
          hasTouch: mobile,
          isMobile: mobile,
        });
        try {
          const page = await context.newPage();
          const errors = [];
          page.on('pageerror', error => errors.push(error.message));
          await page.goto(pathToFileURL(preview).href);
          const metadata = page.locator('.document-meta');
          assert.equal(await metadata.locator('.document-status').textContent(), 'Согласовано');
          assert.equal(await metadata.locator('.document-meta-id').textContent(), 'ID · markdown-frontmatter-test');
          assert.equal(await metadata.locator('.document-meta-note').textContent(), 'Примечание · Проверяем статус, ID и текст примечания.');
          assert.equal(await metadata.locator('.document-meta-checks code').textContent(), 'tests/fixtures/markdown-frontmatter.md');
          assert.equal(await page.getByText(/^status:/).count(), 0, 'Raw YAML is hidden');
          const metadataBounds = await metadata.boundingBox();
          const documentBounds = await page.locator('.document').boundingBox();
          assert.ok(metadataBounds.width <= documentBounds.width, `${width}px metadata fits the document`);
          const diagrams = page.locator('.diagram');
          await diagrams.first().waitFor();
          assert.ok(await diagrams.count() >= 2, 'Expected flowchart and sequence diagrams');

          for (const diagram of await diagrams.all()) {
            const svg = diagram.locator('svg');
            const viewport = diagram.locator('.diagram-viewport');
            const dimensions = await svg.evaluate(element => {
              const rect = element.getBoundingClientRect();
              const area = element.closest('.diagram-viewport');
              return {
                width: rect.width,
                height: rect.height,
                availableWidth: area.clientWidth - 32,
                availableHeight: area.clientHeight - 28,
                scrollWidth: area.scrollWidth,
                clientWidth: area.clientWidth,
              };
            });
            assert.ok(dimensions.width <= dimensions.availableWidth + 1, `${width}px initial fit width`);
            assert.ok(dimensions.height <= dimensions.availableHeight + 1, `${width}px initial fit height`);
            assert.equal(dimensions.scrollWidth, dimensions.clientWidth, `${width}px initial fit has no horizontal scroll`);
            assert.equal(await viewport.getAttribute('aria-label'), 'Mermaid diagram');
          }

          const first = diagrams.first();
          const fit = first.getByRole('button', { name: 'Fit diagram to screen' });
          const minus = first.getByRole('button', { name: 'Zoom out' });
          const plus = first.getByRole('button', { name: 'Zoom in' });
          if (mobile) {
            for (const button of [fit, minus, plus]) {
              const box = await button.boundingBox();
              assert.ok(box.width >= 44 && box.height >= 44, 'Phone control hit area is at least 44 px');
            }
          }

          await fit.focus();
          await page.keyboard.press('Tab');
          assert.equal(await page.evaluate(() => document.activeElement.getAttribute('aria-label')), 'Zoom out');
          assert.equal(await minus.evaluate(element => getComputedStyle(element).outlineStyle), 'solid');
          const fittedWidth = await first.locator('svg').evaluate(element => element.getBoundingClientRect().width);
          await page.keyboard.press('Enter');
          const keyboardZoomWidth = await first.locator('svg').evaluate(element => element.getBoundingClientRect().width);
          assert.ok(keyboardZoomWidth < fittedWidth, 'Enter activates the focused zoom control');
          await plus.click();
          const clickedZoomWidth = await first.locator('svg').evaluate(element => element.getBoundingClientRect().width);
          assert.ok(clickedZoomWidth > keyboardZoomWidth, 'Zoom in enlarges the diagram');
          await fit.click();
          const resetWidth = await first.locator('svg').evaluate(element => element.getBoundingClientRect().width);
          assert.ok(Math.abs(resetWidth - fittedWidth) < 1, 'Fit restores the initial scale');
          await minus.click();
          const zoomedOutWidth = await first.locator('svg').evaluate(element => element.getBoundingClientRect().width);
          assert.ok(zoomedOutWidth < fittedWidth, 'Zoom out reduces the diagram');
          await fit.click();
          const refittedWidth = await first.locator('svg').evaluate(element => element.getBoundingClientRect().width);
          assert.ok(Math.abs(refittedWidth - fittedWidth) < 1, 'Fit restores scale after zoom out');
          if (mobile) {
            await page.setViewportSize({ width: 1280, height: 844 });
            await fit.click();
            const wideFitWidth = await first.locator('svg').evaluate(element => element.getBoundingClientRect().width);
            assert.ok(wideFitWidth > fittedWidth, 'Fit uses the wider viewport after resizing');
            await page.setViewportSize({ width, height: 844 });
            await fit.click();
            const narrowFitWidth = await first.locator('svg').evaluate(element => element.getBoundingClientRect().width);
            assert.ok(Math.abs(narrowFitWidth - fittedWidth) < 1, 'Fit restores scale after resizing back');
          }

          const viewport = first.locator('.diagram-viewport');
          let canScroll = false;
          for (let i = 0; i < 12; i++) {
            const overflow = await viewport.evaluate(element => element.scrollWidth > element.clientWidth);
            if (overflow) {
              canScroll = true;
              break;
            }
            if (await plus.isDisabled()) break;
            await plus.click();
          }
          assert.ok(canScroll, 'Zoom in makes the diagram scrollable');
          await viewport.evaluate(element => { element.scrollLeft = 0; element.scrollTop = 0; });
          await (await plus.isDisabled() ? minus : plus).focus();
          await page.keyboard.press('Tab');
          assert.equal(await page.evaluate(() => document.activeElement.getAttribute('aria-label')), 'Mermaid diagram');
          const scrollStart = await viewport.evaluate(element => element.scrollLeft);
          await page.keyboard.press('ArrowRight');
          await page.waitForFunction(start => {
            const area = document.querySelector('.diagram-viewport');
            return area && area.scrollLeft > start;
          }, scrollStart);
          const scrollEnd = await viewport.evaluate(element => element.scrollLeft);
          assert.ok(scrollEnd > scrollStart, `Focused diagram scrolls with the keyboard (${scrollStart} → ${scrollEnd})`);
          await fit.click();

          if (process.env.SHOTS) {
            fs.mkdirSync(process.env.SHOTS, { recursive: true });
            await page.screenshot({
              path: path.join(process.env.SHOTS, `markdown-diagrams-${width}-${colorScheme}.png`),
              fullPage: true,
            });
          }

          const initialNodeFill = await first.locator('svg .node rect').first().evaluate(element => getComputedStyle(element).fill);
          await page.emulateMedia({ colorScheme: colorScheme === 'light' ? 'dark' : 'light' });
          await page.waitForFunction(previous => {
            const node = document.querySelector('.diagram svg .node rect');
            return node && getComputedStyle(node).fill !== previous;
          }, initialNodeFill);
          const updatedNodeFill = await first.locator('svg .node rect').first().evaluate(element => getComputedStyle(element).fill);
          assert.notEqual(updatedNodeFill, initialNodeFill, 'Diagram palette follows a system theme change');
          const expectedNodeFill = await page.evaluate(() => {
            const probe = document.createElement('span');
            probe.style.color = getComputedStyle(document.documentElement).getPropertyValue('--wb-surface').trim();
            document.body.append(probe);
            const color = getComputedStyle(probe).color;
            probe.remove();
            return color;
          });
          assert.equal(updatedNodeFill, expectedNodeFill, 'Diagram nodes use the updated page palette');
          assert.deepEqual(errors, [], `${width}px ${colorScheme} page errors`);
          console.log(`passed ${width}px ${colorScheme}`);
        } finally {
          await context.close();
        }
      }
    }
  } finally {
    await browser.close();
  }
})().catch(error => {
  console.error(error);
  process.exitCode = 1;
});
