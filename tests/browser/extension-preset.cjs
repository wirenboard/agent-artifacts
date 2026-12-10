// Disposable HTTPS loopback fixture only (agent-connect-fixture.py): FIXTURE_JSON, CHROME, EXTENSION
// (extension/dist/chrome built with `build.py --server <the fixture's origin>`), NODE_PATH.
// A build with a server shows it on first run, Connect goes there without typing, and a server
// the person saved wins over the build's. The sign-in is cut short: /oauth/authorize answers 404.
const assert = require('node:assert/strict');
const fs = require('node:fs');
const os = require('node:os');
const path = require('node:path');
const { chromium } = require('playwright-core');
const base = new URL(JSON.parse(fs.readFileSync(process.env.FIXTURE_JSON)).base);
assert.equal(base.hostname, '127.0.0.1');
const POPUP = 'chrome-extension://ndianfncllmhgafjpfoigihmghbjdoaj/popup.html';

(async () => {
  const dir = fs.mkdtempSync(path.join(os.tmpdir(), 'ext-preset-'));
  const ext = path.join(dir, 'extension');
  fs.cpSync(process.env.EXTENSION, ext, {recursive: true});
  assert.match(fs.readFileSync(path.join(ext, 'popup.js'), 'utf8'), new RegExp(`const PRESET_SERVER = "${base.origin}";`),
    'build the extension with --server set to the fixture');
  const manifest = JSON.parse(fs.readFileSync(path.join(ext, 'manifest.json')));
  manifest.host_permissions = [`${base.origin}/*`]; // the browser's own prompt cannot be answered from here
  fs.writeFileSync(path.join(ext, 'manifest.json'), JSON.stringify(manifest));
  const ctx = await chromium.launchPersistentContext(path.join(dir, 'profile'), {executablePath: process.env.CHROME, headless: true,
    ignoreHTTPSErrors: true, args: [`--disable-extensions-except=${ext}`, `--load-extension=${ext}`, '--ignore-certificate-errors', '--headless=new']});
  try {
    await ctx.route(`${base.origin}/oauth/authorize`, route => route.fulfill({status: 404, body: ''}));
    const p = await ctx.newPage();
    await p.goto(POPUP);
    await p.getByRole('heading', {name: 'Connect to a server', exact: true}).waitFor();
    assert.equal(await p.getByLabel('Server', {exact: true}).inputValue(), base.origin, 'the build\'s server on first run');
    await p.getByRole('button', {name: 'Connect', exact: true}).click();
    await p.getByRole('heading', {name: 'This server has no accounts', exact: true}).waitFor();
    assert.equal((await p.evaluate(() => chrome.storage.local.get('server'))).server, base.origin, 'saved as typed');
    await p.evaluate(() => chrome.storage.local.set({server: 'https://other.example'}));
    await p.goto(POPUP);
    await p.getByRole('heading', {name: 'Connect to a server', exact: true}).waitFor();
    assert.equal(await p.getByLabel('Server', {exact: true}).inputValue(), 'https://other.example', 'a saved server wins');
    console.log('preset: shown on first run, connects without typing, a saved server wins OK');
  } finally { await ctx.close(); }
})().catch(e => { console.error(e); process.exitCode = 1; });
