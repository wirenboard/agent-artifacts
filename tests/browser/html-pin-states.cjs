// A pin on an HTML page stays on what was commented while the page's script
// changes it: another screen drawn in place, a menu made when it opens, a
// menu or tab hidden. There it is "on another screen", never on another
// element; it comes back with the state. In a replaced file a picture goes
// by its label, a renumbered step too. Builds the pages with html_page itself
// (uv from the repository root). CHROME and NODE_PATH select Chromium and
// playwright-core.
const assert = require('node:assert/strict');
const path = require('node:path');
const { execFileSync } = require('node:child_process');
const { chromium } = require('playwright-core');

const repo = path.resolve(__dirname, '..', '..');
const app = `<!doctype html><html><head><meta charset="utf-8"><title>App</title><style>
body{font:16px sans-serif;margin:0}header{display:flex;gap:8px;padding:8px;position:relative}
.card{border:1px solid #ccc;margin:8px;padding:12px}.menu{position:absolute;top:40px;background:#fff;
border:1px solid #999;list-style:none;margin:0;padding:4px}.menu li{padding:6px 12px}
.tabs section{display:none}.tabs section.active{display:block}</style></head><body>
<header><button id="home">Home</button><button id="settings">Settings</button>
<button class="more">Menu</button><button class="more2">Menu 2</button></header>
<main id="app"></main>
<div class="tabs"><button class="t" data-t="0">Tab 1</button><button class="t" data-t="1">Tab 2</button>
<section class="active"><div class="card">First tab: prices</div></section>
<section><div class="card">Second tab: dates</div></section></div>
<ul class="menu" id="m2" style="left:400px" hidden><li>Rename</li><li>Copy</li></ul>
<p><button>Delete project</button></p>
<p><button id="tick">Count</button></p><div class="value" id="count">1 234</div>
<script>
const screens = {home: '<h1>Home</h1><div class="card">Project A</div><div class="card">Project B</div>',
  settings: '<h1>Settings</h1><div class="card">Theme</div><div class="card">Language</div>'};
const go = (s) => { document.getElementById('app').innerHTML = screens[s]; };
go('home');
document.getElementById('home').onclick = () => go('home');
document.getElementById('settings').onclick = () => go('settings');
document.querySelector('.more').onclick = () => {
  const open = document.querySelector('header .menu');
  if (open) { open.remove(); return; }
  const menu = document.createElement('ul');
  menu.className = 'menu';
  menu.innerHTML = '<li>Export</li><li>Delete</li>';
  document.querySelector('header').append(menu);
};
document.getElementById('tick').onclick = () => { document.getElementById('count').textContent = '1 250'; };
document.querySelector('.more2').onclick = () => { const m = document.getElementById('m2'); m.hidden = !m.hidden; };
for (const b of document.querySelectorAll('.t')) {
  b.onclick = () => document.querySelectorAll('.tabs section').forEach((s, i) => s.classList.toggle('active', i == b.dataset.t));
}
</scr` + `ipt></body></html>`;
// Steps with screenshots, then renumbered: one step new, one gone.
const shot = (n, title) => `<section id="s${n}"><h2>${title}</h2><img alt="Step ${n}: ${title}" width="300" height="200"
  src="data:image/svg+xml,%3Csvg xmlns='http://www.w3.org/2000/svg' width='300' height='200'/%3E"></section>`;
const doc = (steps) => `<!doctype html><html><head><meta charset="utf-8"><title>Steps</title>
<style>img{display:block}</style></head><body>
${steps.map((t, i) => shot(i + 1, t)).join('\n')}</body></html>`;
const sources = {
  app,
  steps: doc(['New project', 'Rooms', 'Board', 'Wall layout']),
  stepsLater: doc(['New project', 'Floors', 'Rooms', 'Board panel', 'Wall layout and heights']),
};
const render = `
import io, json, sys
from agent_artifacts.pages import html_page
out = {}
for name, src in json.load(sys.stdin).items():
    data = src.encode()
    body, _ = html_page(io.BytesIO(data), "t", len(data))
    out[name] = b"".join(body).decode()
print(json.dumps(out))
`;
const pages = JSON.parse(execFileSync('uv', ['run', '--quiet', '--locked', 'python', '-c', render], {
  cwd: repo, input: JSON.stringify(sources), maxBuffer: 64 << 20,
}));

// The pin layer is a closed shadow root; opened here only to measure it.
const openShadow = '<script>Element.prototype.attachShadow = ((o) => function (x) {' +
  ' return o.call(this, { ...x, mode: "open" }); })(Element.prototype.attachShadow);</scr' + 'ipt>';

(async () => {
  const browser = await chromium.launch({ executablePath: process.env.CHROME || '/usr/bin/google-chrome' });
  try {
    const page = await browser.newPage({ viewport: { width: 1000, height: 1200 } });
    const errors = [];
    page.on('pageerror', (e) => errors.push(e.message));
    await page.setContent('<iframe id="f" style="width:980px;height:1800px;border:0"></iframe>');
    await page.evaluate(() => {
      window.messages = [];
      addEventListener('message', (e) => {
        window.messages.push(e.data);
        // Sent only when it changes: the last one stands.
        if (e.data.type === 'placed') window.placed = e.data;
      });
    });
    const load = async (name) => {
      await page.evaluate(async (html) => {
        const f = document.getElementById('f');
        await new Promise((done) => { f.onload = done; f.srcdoc = html; });
      }, pages[name].replace('<head>', `<head>${openShadow}`));
      await page.waitForFunction(() => window.messages.some((m) => m.type === 'ready'));
      await page.evaluate(() => { window.messages = []; window.placed = null; });
    };
    const send = (m) => page.evaluate((m) => document.getElementById('f').contentWindow.postMessage(m, '*'), m);
    const frame = () => page.frames()[1];
    const tap = async (selector, text) => {
      await frame().locator(selector, text ? { hasText: text } : {}).first().click();
      await page.waitForTimeout(150);
    };
    // The anchor of a click on the element `selector` with `text`.
    const place = async (selector, text) => {
      await page.evaluate(() => { window.messages = []; });
      await send({ type: 'mode', on: true });
      await tap(selector, text);
      await page.waitForFunction(() => window.messages.some((m) => m.type === 'anchor'));
      const anchor = await page.evaluate(() => window.messages.find((m) => m.type === 'anchor').anchor);
      await send({ type: 'mode', on: false });
      return anchor;
    };
    // Where each pin is now, by key: "hidden", "missing", or the text of the
    // element under its tip (the button's bottom edge: pin.css draws it above
    // the point), an image's label.
    const where = async (anchors, replaced = false) => {
      // As the viewer starts: the next report comes even if unchanged.
      await page.evaluate(() => { window.placed = null; });
      await send({ type: 'hello' });
      await send({ type: 'pins', pins: Object.entries(anchors).map(([key, anchor], i) => ({ key, label: String(i + 1), anchor, replaced })) });
      await page.waitForFunction(() => window.placed);
      await page.waitForTimeout(300);
      const placed = await page.evaluate(() => window.placed);
      const at = await frame().evaluate(() => {
        const host = [...document.documentElement.children].find((x) => x.shadowRoot);
        const out = {};
        for (const pin of host.shadowRoot.querySelectorAll('[data-key]')) {
          host.style.display = 'none';
          const under = document.elementFromPoint(parseFloat(pin.style.left), parseFloat(pin.style.top) - 1);
          host.style.display = '';
          out[pin.dataset.key] = under && (under.getAttribute('alt') || under.innerText.trim());
        }
        return out;
      });
      const out = {};
      for (const key of Object.keys(anchors)) {
        out[key] = placed.hidden.includes(key) ? 'hidden' : placed.missing.includes(key) ? 'missing' : at[key];
      }
      return out;
    };

    await load('app');
    const anchors = {};
    anchors.card = await place('.card', 'Project B');
    await tap('button', 'Menu 2');
    anchors.rename = await place('li', 'Rename');
    await tap('button.more', 'Menu');
    anchors.del = await place('li', 'Delete');
    await tap('button.t', 'Tab 2');
    anchors.tab = await place('.card', 'Second tab');
    const all = { card: 'Project B', rename: 'Rename', del: 'Delete', tab: 'Second tab: dates' };
    // Both menus open: "li:nth-of-type(1)" of the first menu is not Rename.
    assert.deepEqual(await where(anchors), all);
    // The menu made on opening is gone; not on "Delete project".
    await tap('button.more', 'Menu');
    assert.deepEqual(await where(anchors), { ...all, del: 'hidden' });
    await tap('button.more2', 'Menu 2');
    assert.deepEqual(await where(anchors), { ...all, del: 'hidden', rename: 'hidden' });
    // Another screen in the same place: not on its second card.
    await tap('button', 'Settings');
    assert.deepEqual(await where(anchors), { card: 'hidden', rename: 'hidden', del: 'hidden', tab: 'Second tab: dates' });
    await tap('button.t', 'Tab 1');
    assert.deepEqual(await where(anchors), { card: 'hidden', rename: 'hidden', del: 'hidden', tab: 'hidden' });
    // Back: every pin on its element again.
    await tap('button', 'Home');
    await tap('button.more', 'Menu');
    await tap('button.more2', 'Menu 2');
    await tap('button.t', 'Tab 2');
    assert.deepEqual(await where(anchors), all);

    // A value the page's script changes keeps its pin.
    const value = { value: await place('#count') };
    assert.deepEqual(await where(value), { value: '1 234' });
    await tap('#tick');
    assert.deepEqual(await where(value), { value: '1 250' });

    // Replaced since: the card renamed as the comment asked keeps the pin by
    // its selector, then goes by what it says now. Another screen in its place
    // does not take it.
    await load('app');
    const renamed = { card: { ...anchors.card, text: 'Project Beta' } };
    assert.deepEqual(await where(renamed, true), { card: 'Project B' });
    await tap('button', 'Settings');
    assert.deepEqual(await where(renamed, true), { card: 'hidden' });
    await tap('button', 'Home');
    assert.deepEqual(await where(renamed, true), { card: 'Project B' });
    // A draft's key is its place in the list: another draft that gets the
    // same key goes to its own element, not where the first one settled.
    assert.deepEqual(await where({ d0: renamed.card }, true), { d0: 'Project B' });
    assert.deepEqual(await where({ d0: { ...anchors.del, text: 'Export' } }, true), { d0: 'missing' });

    // Renumbered steps: a screenshot by its label under its new number; a
    // step gone is not drawn on the one in its place.
    await load('steps');
    const shots = {
      rooms: await place('img[alt="Step 2: Rooms"]'),
      board: await place('img[alt="Step 3: Board"]'),
      wall: await place('img[alt="Step 4: Wall layout"]'),
    };
    assert.equal(shots.wall.text, 'Step 4: Wall layout');
    // A step renamed is gone: not on "Step 3: Rooms" in its place. A title
    // of 8 characters or more is found also when it goes on.
    shots.board.text = 'Step 3: Distribution board';
    await load('stepsLater');
    assert.deepEqual(await where(shots, true), {
      rooms: 'Step 3: Rooms', board: 'missing', wall: 'Step 5: Wall layout and heights',
    });

    assert.deepEqual(errors, []);
    console.log('html-pin-states: ok');
  } finally {
    await browser.close();
  }
})().catch((e) => { console.error(e); process.exit(1); });
