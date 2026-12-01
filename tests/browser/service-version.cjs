// Use disposable viewer and project URLs. CHROME and NODE_PATH select Chromium and playwright-core.
const assert = require('node:assert/strict');
const path = require('node:path');
const { chromium } = require('playwright-core');

(async () => {
  const { CHROME, SERVICE_VERSION, PUBLIC_URL, WORKSPACE_URL, PROJECT_URL, PREVIEW_DIR } = process.env;
  const browser = await chromium.launch({ executablePath: CHROME });
  try {
    for (const width of [320, 1280]) {
      const touch = width === 320;
      for (const colorScheme of ['light', 'dark']) for (const size of ['large', 'larger']) {
        const context = await browser.newContext({
          viewport: { width, height: touch ? 640 : 800 },
          colorScheme, isMobile: touch, hasTouch: touch, reducedMotion: 'reduce',
        });
        try {
          await context.addInitScript(text => {
            if (window === top) localStorage.setItem('agent-artifacts:text-size', text);
          }, size);
          const page = await context.newPage();
          page.setDefaultTimeout(5000);
          for (const [surface, url] of [
            ['public', PUBLIC_URL], ['workspace', WORKSPACE_URL], ['project', PROJECT_URL],
          ]) {
            assert.equal((await page.goto(url)).status(), 200);
            const menu = page.locator('#menu-button');
            const settings = page.getByRole('menuitem', { name: 'Settings…' });
            if (touch) {
              await menu.tap();
              await settings.tap();
            } else {
              await menu.press('Enter');
              await settings.press('Enter');
            }
            const dialog = page.getByRole('dialog', { name: 'Settings' });
            const version = dialog.locator('.service-version');
            const done = dialog.getByRole('button', { name: 'Done' });
            assert(await dialog.evaluate(el => el === document.activeElement));
            assert.equal(await version.textContent(), `Service v${SERVICE_VERSION}`);

            const footer = await version.locator('..').boundingBox();
            const label = await version.boundingBox();
            const button = await done.boundingBox();
            assert(label.x >= 0 && label.x + label.width < button.x);
            assert(button.x + button.width <= width + 1);
            assert(Math.abs(label.x - footer.x) < 1);
            assert(Math.abs(label.y + label.height / 2 - button.y - button.height / 2) < 1);
            assert(label.height >= (touch ? 15 : 13) * (size === 'larger' ? 1.3 : 1.15));
            assert.equal(await version.evaluate(el => getComputedStyle(el).color),
              await dialog.locator('p.set-note').first().evaluate(el => getComputedStyle(el).color));
            if (PREVIEW_DIR && surface === 'workspace' && size === 'large') {
              await dialog.screenshot({ animations: 'disabled', path: path.join(PREVIEW_DIR, `${width}-${colorScheme}.png`) });
            }

            await page.keyboard.press('Shift+Tab');
            assert(await done.evaluate(el => el === document.activeElement && el.matches(':focus-visible')));
            await page.keyboard.press('Enter');
            assert(!(await dialog.isVisible()));
            assert(await menu.evaluate(el => el === document.activeElement));
          }
          console.log(`${width}px, ${colorScheme}, ${size}: viewer and project Settings passed`);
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
