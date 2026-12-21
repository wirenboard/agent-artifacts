// A pin on a picture of a page keeps a small picture of its spot and a print
// of the picture (static/spots.js). When the file is replaced with another
// picture, a new screenshot with everything lower, the pin goes to where its
// spot is now; with the spot gone it stays at its point. Builds the pages with
// the pin script of pages.py (uv from the repository root). CHROME and
// NODE_PATH select Chromium and playwright-core.
const assert = require('node:assert/strict');
const path = require('node:path');
const { execFileSync } = require('node:child_process');
const { chromium } = require('playwright-core');

const repo = path.resolve(__dirname, '..', '..');
const pins = execFileSync('uv', ['run', '--quiet', '--locked', 'python', '-c',
  'import sys; from agent_artifacts.pages import PINS_SCRIPT; sys.stdout.write(PINS_SCRIPT.decode())'], { cwd: repo }).toString();
const openShadow = '<script>Element.prototype.attachShadow = ((o) => function (x) {' +
  ' return o.call(this, { ...x, mode: "open" }); })(Element.prototype.attachShadow);</scr' + 'ipt>';

// A screen of an app, drawn: rooms, labels, and a socket near the middle;
// `shift` pushes it all down under a new header, `socket` keeps the socket.
function drawScreen({ shift, socket }) {
  const c = document.createElement('canvas');
  c.width = 600;
  c.height = 1200 + shift;
  const g = c.getContext('2d');
  g.fillStyle = '#fff';
  g.fillRect(0, 0, c.width, c.height);
  if (shift) { g.fillStyle = '#234'; g.fillRect(0, 0, 600, shift); }
  g.translate(0, shift);
  g.font = '28px sans-serif';
  const rooms = [['Hall', 20, 40, 260, 300], ['Kitchen', 300, 40, 280, 300], ['Bedroom', 20, 380, 560, 420], ['Bath', 20, 840, 270, 320]];
  for (const [name, x, y, w, h] of rooms) {
    g.strokeStyle = '#333'; g.lineWidth = 6; g.strokeRect(x, y, w, h);
    g.fillStyle = '#555'; g.fillText(name, x + 16, y + 40);
  }
  for (let i = 0; i < 12; i++) { g.fillStyle = `hsl(${i * 30},60%,60%)`; g.fillRect(40 + (i % 6) * 90, 200 + Math.floor(i / 6) * 60, 30, 30); }
  if (socket) {
    g.fillStyle = '#c33'; g.beginPath(); g.arc(420, 600, 26, 0, 7); g.fill();
    g.fillStyle = '#fff'; g.fillRect(410, 590, 6, 20); g.fillRect(424, 590, 6, 20);
    g.fillStyle = '#c33'; g.fillText('Socket 7', 370, 660);
  }
  return c.toDataURL('image/png');
}
const doc = (src) => `<!doctype html><html><head><meta charset="utf-8"><title>Screens</title>
<style>img{display:block;width:300px}</style></head><body><h1>Screens</h1>
<section id="plan"><h2>Plan</h2><img alt="Plan screen" src="${src}"></section>${pins}</body></html>`;

(async () => {
  const browser = await chromium.launch({ executablePath: process.env.CHROME || '/usr/bin/google-chrome' });
  try {
    const page = await browser.newPage({ viewport: { width: 700, height: 1000 } });
    const errors = [];
    page.on('pageerror', (e) => errors.push(e.message));
    const shots = {
      before: await page.evaluate(drawScreen, { shift: 0, socket: true }),
      lower: await page.evaluate(drawScreen, { shift: 150, socket: true }),
      gone: await page.evaluate(drawScreen, { shift: 150, socket: false }),
    };
    await page.setContent('<iframe id="f" style="width:680px;height:1400px;border:0"></iframe>');
    await page.evaluate(() => {
      window.messages = [];
      addEventListener('message', (e) => {
        window.messages.push(e.data);
        // Sent only when it changes: the last one stands.
        if (e.data.type === 'placed') window.placed = e.data;
      });
    });
    const load = async (src) => {
      await page.evaluate(async (html) => {
        const f = document.getElementById('f');
        await new Promise((done) => { f.onload = done; f.srcdoc = html; });
      }, doc(src).replace('<head>', `<head>${openShadow}`));
      await page.waitForFunction(() => window.messages.some((m) => m.type === 'ready'));
      await page.evaluate(() => { window.messages = []; window.placed = { unsure: [] }; });
    };
    const send = (m) => page.evaluate((m) => document.getElementById('f').contentWindow.postMessage(m, '*'), m);
    const frame = () => page.frames()[1];
    // The socket's middle in the displayed picture (it is drawn at half size).
    const socketAt = (shift) => ({ x: 420 / 2, y: (600 + shift) / 2 });
    // Where the pin's point is in the picture's own pixels, after the pin
    // has had time to look for its spot.
    const pinAt = async (anchor, key = 'c1') => {
      await send({ type: 'pins', pins: [{ key, label: '1', anchor, replaced: true }] });
      await page.waitForTimeout(1500);
      return frame().evaluate((key) => {
        const host = [...document.documentElement.children].find((x) => x.shadowRoot);
        const pin = host.shadowRoot.querySelector(`[data-key="${key}"]`);
        const r = document.querySelector('img').getBoundingClientRect();
        const k = document.querySelector('img').naturalWidth / r.width;
        return { x: (parseFloat(pin.style.left) - r.left) * k, y: (parseFloat(pin.style.top) - r.top) * k };
      }, key);
    };

    await load(shots.before);
    await send({ type: 'mode', on: true });
    const img = frame().locator('img');
    const at = socketAt(0);
    await img.click({ position: at });
    await page.waitForFunction(() => window.messages.some((m) => m.type === 'anchor'));
    const anchor = await page.evaluate(() => window.messages.find((m) => m.type === 'anchor').anchor);
    assert.match(anchor.pic, /^600x1200:[0-9a-f]{16}$/);
    assert.match(anchor.spot, /^data:image\/(webp|jpeg);base64,/);
    assert.ok(anchor.spot.length <= 6000, `spot of ${anchor.spot.length} characters`);
    // Where its square is: 150 pixels (a quarter of 600) around the socket.
    const [left, top, side] = anchor.box;
    assert.ok(side === 150 && Math.abs(left - 345) <= 2 && Math.abs(top - 525) <= 2, `box ${anchor.box}`);

    // The same picture: the pin stays at its point.
    let now = await pinAt(anchor);
    assert.ok(Math.hypot(now.x - 420, now.y - 600) < 4, `same picture: ${JSON.stringify(now)}`);
    // Everything 150 pixels lower: the pin goes with the socket.
    await load(shots.lower);
    now = await pinAt(anchor);
    assert.ok(Math.hypot(now.x - 420, now.y - 750) < 12, `moved picture: ${JSON.stringify(now)}`);
    assert.deepEqual(await page.evaluate(() => window.placed.unsure), []);
    // A draft's key is its place in the list: once the first is sent, the
    // next one is "d0". It goes to its own point, not where the first went.
    now = await pinAt(anchor, 'd0');
    assert.ok(Math.hypot(now.x - 420, now.y - 750) < 12, `draft moved: ${JSON.stringify(now)}`);
    const { spot, box, pic, ...plain } = anchor;
    const hall = { ...plain, x: 0.1, y: 0.05 };
    now = await pinAt(hall, 'd0');
    assert.ok(Math.hypot(now.x - 60, now.y - 65) < 4, `another draft as d0: ${JSON.stringify(now)}`);
    // The socket gone: the pin stays at its point, the same fractions of the
    // taller picture, not on something else that looks a little alike.
    await load(shots.gone);
    now = await pinAt(anchor);
    assert.ok(Math.hypot(now.x - 420, now.y - 675) < 4, `spot gone: ${JSON.stringify(now)}`);
    // The viewer hears it is drawn there unsure; moved or the same, it is not.
    assert.deepEqual(await page.evaluate(() => window.placed.unsure), ['c1']);

    // A drawing of the page itself (<svg>) gets its spot too.
    await page.evaluate(async (html) => {
      const f = document.getElementById('f');
      await new Promise((done) => { f.onload = done; f.srcdoc = html; });
    }, `<!doctype html><html><head>${openShadow}<title>Plan</title></head><body>
<svg aria-label="Kitchen plan" width="400" height="300" viewBox="0 0 400 300">
<rect x="10" y="10" width="380" height="280" fill="#fff" stroke="#333" stroke-width="6"/>
<circle cx="300" cy="150" r="20" fill="#c33"/><text x="40" y="60" font-size="24">Kitchen</text></svg>${pins}</body></html>`);
    await page.waitForFunction(() => window.messages.some((m) => m.type === 'ready'));
    await page.evaluate(() => { window.messages = []; });
    await send({ type: 'mode', on: true });
    await frame().locator('svg').click({ position: { x: 300, y: 150 } });
    await page.waitForFunction(() => window.messages.some((m) => m.type === 'anchor'));
    const drawing = await page.evaluate(() => window.messages.find((m) => m.type === 'anchor').anchor);
    assert.equal(drawing.text, 'Kitchen plan');
    // Drawn 800 pixels wide whatever its size on the screen.
    assert.match(drawing.pic, /^800x600:[0-9a-f]{16}$/);
    assert.match(drawing.spot, /^data:image\/(webp|jpeg);base64,/);
    // Shown at another size (another window, a zoom), it is the same drawing:
    // the pin is not unsure.
    await frame().evaluate(() => { document.querySelector('svg').setAttribute('width', 600); document.querySelector('svg').setAttribute('height', 450); });
    await page.evaluate(() => { window.placed = { unsure: [] }; });
    await send({ type: 'pins', pins: [{ key: 'c2', label: '2', anchor: drawing, replaced: true }] });
    await page.waitForTimeout(1500);
    assert.deepEqual(await page.evaluate(() => window.placed.unsure), []);

    assert.deepEqual(errors, []);
    console.log('picture-pin-spots: ok');
  } finally {
    await browser.close();
  }
})().catch((e) => { console.error(e); process.exit(1); });
