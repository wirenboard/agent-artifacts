// Disposable HTTPS loopback fixture only (agent-connect-fixture.py): FIXTURE_JSON, CHROME, EXTENSION
// (extension/dist/chrome built with `build.py --server <the fixture's origin>`), NODE_PATH.
// Where the Server field's first value comes from: a saved server, else the build's server, else the
// server whose account page is open (its meta tag, on https, only for the page's own origin). The test
// loads the build as it is and a copy without its server. Connect goes there without typing; the
// sign-in is cut short: /oauth/authorize answers 404. The pages here are routed stand-ins;
// tests/test_extension_keys.py checks the real account page's tag and extension-popup.cjs reads it.
const assert = require('node:assert/strict');
const fs = require('node:fs');
const os = require('node:os');
const path = require('node:path');
const { chromium } = require('playwright-core');
const base = new URL(JSON.parse(fs.readFileSync(process.env.FIXTURE_JSON)).base);
assert.equal(base.hostname, '127.0.0.1');
const POPUP = 'chrome-extension://ndianfncllmhgafjpfoigihmghbjdoaj/popup.html';
const ART = 'https://art.example.org';
const tag = origin => `<meta name="agent-artifacts-server" content="${origin}">`;
const PAGES = {
  [`${ART}/account`]: tag(ART),
  'https://other.example.org/account': tag(ART), // names another origin
  'https://plain.example.org/': '', // no tag
  'http://insecure.example.org/account': tag('http://insecure.example.org'), // not https
  'https://busy.example.org/account': `${tag('https://busy.example.org')}<script>setTimeout(() => { for (;;); }, 50)</script>`,
};
const preset = `const PRESET_SERVER = "${base.origin}";`;

async function launch(dir, withPreset) {
  const ext = path.join(dir, withPreset ? 'preset' : 'plain');
  fs.cpSync(process.env.EXTENSION, ext, {recursive: true});
  const popup = fs.readFileSync(path.join(ext, 'popup.js'), 'utf8');
  assert(popup.includes(preset), 'build the extension with --server set to the fixture');
  if (!withPreset) fs.writeFileSync(path.join(ext, 'popup.js'), popup.replace(preset, 'const PRESET_SERVER = "";'));
  const manifest = JSON.parse(fs.readFileSync(path.join(ext, 'manifest.json')));
  // The browser's own prompt cannot be answered from here; the example pages stand in for the tab activeTab grants.
  manifest.host_permissions = [`${base.origin}/*`, 'https://*.example.org/*', 'http://*.example.org/*'];
  fs.writeFileSync(path.join(ext, 'manifest.json'), JSON.stringify(manifest));
  const ctx = await chromium.launchPersistentContext(path.join(dir, `profile-${withPreset}`), {executablePath: process.env.CHROME, headless: true,
    ignoreHTTPSErrors: true, args: [`--disable-extensions-except=${ext}`, `--load-extension=${ext}`, '--ignore-certificate-errors', '--headless=new']});
  await ctx.route(`${base.origin}/oauth/authorize`, route => route.fulfill({status: 404, body: ''}));
  await ctx.route(/\.example\.org\//, route => route.fulfill({contentType: 'text/html',
    body: `<!doctype html><title>Your account</title>${PAGES[route.request().url()] ?? ''}<p>Account`}));
  let [sw] = ctx.serviceWorkers();
  sw ||= await ctx.waitForEvent('serviceworker');
  // The tab the toolbar button was pressed on, opened here so that the routes above serve it; the popup's
  // own tab is not that tab, so the popup is told it.
  const tabOf = async url => {
    await (await ctx.newPage()).goto(url);
    return sw.evaluate(url => chrome.tabs.query({url}).then(([t]) => ({id: t.id, windowId: t.windowId, url: t.url})), url);
  };
  const field = async (tab, saved = {}) => {
    await sw.evaluate(d => chrome.storage.local.clear().then(() => chrome.storage.local.set(d)), saved);
    const p = await ctx.newPage();
    if (tab) await p.addInitScript(t => { chrome.tabs.query = async () => [t]; }, tab);
    const started = Date.now();
    await p.goto(POPUP);
    await p.getByRole('heading', {name: 'Connect to a server', exact: true}).waitFor();
    return [p, await p.getByLabel('Server', {exact: true}).inputValue(), Date.now() - started];
  };
  return {ctx, tabOf, field};
}

(async () => {
  const dir = fs.mkdtempSync(path.join(os.tmpdir(), 'ext-preset-'));
  let {ctx, tabOf, field} = await launch(dir, false);
  try {
    const account = await tabOf(`${ART}/account`);
    const expect = async (tab, want, why, saved) => {
      const [p, value, ms] = await field(tab, saved);
      assert.equal(value, want, why);
      await p.close();
      return ms;
    };
    await expect(account, ART, 'the open account page names its server');
    await expect(await tabOf('https://other.example.org/account'), '', 'a tag naming another origin is ignored');
    await expect(await tabOf('https://plain.example.org/'), '', 'a page without the tag fills in nothing');
    await expect(await tabOf('http://insecure.example.org/account'), '', 'only an https page is read');
    await expect(account, 'https://saved.example', 'a saved server wins over the page', {server: 'https://saved.example'});
    const ms = await expect(await tabOf('https://busy.example.org/account'), '', 'a stuck page gives nothing');
    assert(ms < 3000, `the popup opens in ${ms} ms on a stuck page`);
  } finally { await ctx.close(); }

  ({ctx, tabOf, field} = await launch(dir, true));
  try {
    let [p, value] = await field(await tabOf(`${ART}/account`));
    assert.equal(value, base.origin, 'the build\'s server wins over the open page');
    await p.close();
    [p, value] = await field(null); // the popup's own tab: no page to read
    assert.equal(value, base.origin, 'the build\'s server on first run');
    await p.getByRole('button', {name: 'Connect', exact: true}).click();
    await p.getByRole('heading', {name: 'This server has no accounts', exact: true}).waitFor();
    assert.equal((await p.evaluate(() => chrome.storage.local.get('server'))).server, base.origin, 'saved as shown');
  } finally { await ctx.close(); }
  console.log('server field: saved, then the build\'s, then the account page\'s (own origin, https, not stuck); Connect without typing OK');
})().catch(e => { console.error(e); process.exitCode = 1; });
