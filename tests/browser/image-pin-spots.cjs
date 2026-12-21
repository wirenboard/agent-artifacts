// A pin on an image file follows its spot (static/spots.js) in the viewer:
// the image replaced with everything lower, the pin goes with its spot; then
// replaced again while the viewer is open, with the spot gone, "Show" puts it
// back at its point and its comment says the picture changed, with the spot
// as it was. Needs tests/browser/viewer-fixture.py running: FIXTURE_JSON is
// its output. CHROME and NODE_PATH select Chromium and playwright-core.
const assert = require('node:assert/strict');
const fs = require('node:fs');
const os = require('node:os');
const path = require('node:path');
const { execFileSync } = require('node:child_process');
const { chromium } = require('playwright-core');
const drawScreen = require('./pin-screen.cjs');

const fixture = JSON.parse(fs.readFileSync(process.env.FIXTURE_JSON));
const repo = path.resolve(__dirname, '..', '..');
const cliPath = path.join(repo, 'skill/agent-artifacts/scripts/artifacts_cli.py');
const home = fs.mkdtempSync(path.join(os.tmpdir(), 'image-pin-spots-'));
const cli = (...args) => execFileSync('python3', [cliPath, ...args], {
  env: { ...process.env, HOME: home, AGENT_ARTIFACTS_URL: fixture.base, AGENT_ARTIFACTS_KEY: fixture.key },
}).toString();
const id = fixture.blank;

(async () => {
  const browser = await chromium.launch({ executablePath: process.env.CHROME || '/usr/bin/google-chrome' });
  try {
    const page = await browser.newPage({ viewport: { width: 1280, height: 900 } });
    const errors = [];
    page.on('pageerror', (e) => errors.push(e.message));
    const shots = {};
    for (const [name, opts] of Object.entries({ before: { shift: 0, socket: true }, lower: { shift: 150, socket: true }, gone: { shift: 150, socket: false } })) {
      const url = await page.evaluate(drawScreen, opts);
      shots[name] = { url, file: path.join(home, `${name}.png`) };
      fs.writeFileSync(shots[name].file, Buffer.from(url.split(',')[1], 'base64'));
    }
    // The pin on the socket, with its spot, as the viewer makes it.
    cli('replace', id, shots.before.file);
    await page.setContent(`<img id="i" src="${shots.before.url}">`);
    await page.addScriptTag({ path: path.join(repo, 'src/agent_artifacts/static/spots.js') });
    const more = await page.evaluate(() => spots.take(document.getElementById('i'), 0.7, 0.5));
    assert.ok(more.spot && more.box && more.pic, JSON.stringify(Object.keys(more)));
    cli('comment', id, 'AI: the socket', '--anchor', JSON.stringify({ type: 'point', x: 0.7, y: 0.5, ...more }));
    cli('replace', id, shots.lower.file);

    await page.goto(`${fixture.base}/a/${id}`);
    await page.locator('#comments-toggle').click();
    const pinAt = async () => {
      await page.waitForTimeout(2000);
      return page.evaluate(() => {
        const pin = document.querySelector('#image-box .pin, .pin');
        return { x: parseFloat(pin.style.left) / 100, y: parseFloat(pin.style.top) / 100 };
      });
    };
    let at = await pinAt();
    assert.ok(Math.abs(at.x - 0.7) < 0.02 && Math.abs(at.y - 750 / 1350) < 0.02, `moved: ${JSON.stringify(at)}`);

    // Replaced again while open: shown in place, it looks again.
    cli('replace', id, shots.gone.file);
    await page.getByRole('button', { name: 'Show' }).click({ timeout: 20000 });
    at = await pinAt();
    assert.ok(Math.abs(at.x - 0.7) < 0.02 && Math.abs(at.y - 0.5) < 0.02, `spot gone: ${JSON.stringify(at)}`);
    await page.locator('.pin').first().click();
    await page.getByText('picture changed: the spot may have moved').waitFor({ timeout: 5000 });
    await page.locator('.spot-then canvas').waitFor({ timeout: 5000 });

    assert.deepEqual(errors, []);
    console.log('image-pin-spots: ok');
  } finally {
    await browser.close();
    fs.rmSync(home, { recursive: true, force: true });
  }
})().catch((e) => { console.error(e); process.exit(1); });
