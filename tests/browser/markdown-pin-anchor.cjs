// A Markdown pin stays on what was commented after the file is replaced, or
// shows as not found rather than on another item with its own ID. Renders the pages with
// markdown_page itself (uv from the repository root), places pins by a click
// and draws them on later versions as the viewer does (`replaced`). CHROME and
// NODE_PATH select Chromium and playwright-core.
const assert = require('node:assert/strict');
const path = require('node:path');
const { execFileSync } = require('node:child_process');
const { chromium } = require('playwright-core');

const repo = path.resolve(__dirname, '..', '..');
const target = 'Target paragraph about pumps.';
const sources = {
  placed: `# Doc\n\nIntro.\n\nSecond paragraph.\n\n${target}\n\nTail.\n`,
  // A paragraph above: the old place is now "Second paragraph.".
  inserted: `# Doc\n\nIntro.\n\nA new paragraph above.\n\nSecond paragraph.\n\n${target}\n\nTail.\n`,
  // A paragraph above removed: the old place is now "Tail.".
  removed: `# Doc\n\nSecond paragraph.\n\n${target}\n\nTail.\n`,
  // The paragraph itself edited as the comment asked: it keeps the pin.
  edited: '# Doc\n\nIntro.\n\nSecond paragraph.\n\nTarget paragraph about valves.\n\nTail.\n',

  // Items with WB.CAD specification IDs, then rewritten, reordered, one gone.
  flow: '# Flow\n\n## Questions\n\n' +
    '- [Q-FLOW-001] When returning to the deferred mode, confirm what stays pinned.\n' +
    '- [Q-FLOW-002] Are several floors in the first version?\n' +
    '- [Q-FLOW-003] Should the house overview be a table of rooms?\n',
  flowLater: '# Flow\n\n## Requirements\n\n- [R-FLOW-004] The first version supports several floors.\n\n' +
    '## Questions\n\n' +
    '- [Q-FLOW-001] If the deferred mode returns, it keeps the same pinned points.\n' +
    '- [Q-FLOW-003] The source screens lead to a whole-house view that is not drawn.\n',

  // Items without IDs that get them later, one also edited at its end.
  design: '# Design\n\n## Plan\n\n- Walls are thick and dark, rooms have a light background, windows a blue strip.\n' +
    '- Doors are drawn as arcs.\n',
  designLater: '# Design\n\n## Header\n\n- [R-DS-030] A title on the left, up to two icons on the right.\n\n' +
    '## Plan\n\n- [R-DS-040] Walls are thick and dark, rooms have a light background.\n' +
    '- [R-DS-041] Doors are drawn as arcs.\n',

  // A document rewritten with IDs: the commented item is gone, items with their
  // own IDs took its place.
  idea: '# Idea\n\n## Stages\n\n1. Plan. A floor underlay; nodes snap to the walls.\n' +
    '2. Routes. Automatic routing around corners.\n',
  ideaLater: '# Idea\n\n## Principles\n\n1. [R-IDEA-004] Balance: professional enough to trust, simple to start.\n' +
    '2. [R-IDEA-022] Style: a light paper look in both themes.\n',
};
const render = `
import io, json, sys
from agent_artifacts.pages import markdown_page
out = {}
for name, src in json.load(sys.stdin).items():
    body, _ = markdown_page(io.BytesIO(src.encode()), "t")
    out[name] = b"".join(x if isinstance(x, bytes) else x.encode() for x in body).decode()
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
    // Tall enough for the whole page: every pin is in the frame's viewport.
    await page.setContent('<iframe id="f" style="width:980px;height:4000px;border:0"></iframe>');
    await page.evaluate(() => {
      window.messages = [];
      addEventListener('message', (e) => window.messages.push(e.data));
    });
    const load = async (name) => {
      await page.evaluate(async (html) => {
        const f = document.getElementById('f');
        await new Promise((done) => { f.onload = done; f.srcdoc = html; });
      }, pages[name].replace('<head>', `<head>${openShadow}`));
      await page.waitForFunction(() => window.messages.some((m) => m.type === 'ready'));
      await page.evaluate(() => { window.messages = []; });
    };
    const send = (m) => page.evaluate((m) => document.getElementById('f').contentWindow.postMessage(m, '*'), m);
    const frame = () => page.frames()[1];

    // The anchor of a click on the element `selector` with `text` in `name`.
    const place = async (name, selector, text) => {
      await load(name);
      await send({ type: 'mode', on: true });
      await frame().locator(selector, { hasText: text }).first().click();
      await page.waitForFunction(() => window.messages.some((m) => m.type === 'anchor'));
      return page.evaluate(() => window.messages.find((m) => m.type === 'anchor').anchor);
    };
    // What the pin points at in `name`: "missing", or the text of the block
    // under its tip (the button's bottom edge: pin.css draws it above the
    // point), with the label when it is on one.
    const pinOn = async (name, anchor, replaced = true) => {
      await load(name);
      await send({ type: 'pins', pins: [{ key: 'c1', label: '1', anchor, replaced }] });
      // Drawn or reported missing: a "placed" from before the pins came says neither.
      const placed = await frame().waitForFunction(() => {
        const host = [...document.documentElement.children].find((x) => x.shadowRoot);
        return host.shadowRoot.querySelector('[data-key="c1"]') ? 'drawn' : null;
      }, null, { timeout: 3000 }).then(() => 'drawn', () => 'missing');
      if (placed === 'missing') {
        assert.ok(await page.evaluate(() => window.messages.some((m) => m.type === 'placed' && m.missing.includes('c1'))));
        return 'missing';
      }
      return frame().evaluate(() => {
        const host = [...document.documentElement.children].find((x) => x.shadowRoot);
        const pin = host.shadowRoot.querySelector('[data-key="c1"]');
        const x = parseFloat(pin.style.left);
        const y = parseFloat(pin.style.top) - 1;
        host.style.display = 'none';
        const under = document.elementFromPoint(x, y);
        host.style.display = '';
        const block = under && under.closest('li,p,h1,h2,h3');
        const label = under && under.closest('.spec-id') ? 'label ' : '';
        return block ? label + block.innerText.replace(/\s+/g, ' ') : `(${under && under.localName})`;
      });
    };

    // Paragraphs without IDs: added, removed and edited around. Repeated texts
    // and texts rewritten in place: markdown-pins.cjs.
    const paragraph = await place('placed', 'p', target);
    assert.equal(await pinOn('placed', paragraph, false), target);
    assert.equal(await pinOn('inserted', paragraph), target);
    assert.equal(await pinOn('removed', paragraph), target);
    assert.equal(await pinOn('edited', paragraph), 'Target paragraph about valves.');

    // Specification IDs: the item by its ID, wherever it moved and whatever
    // it says now; with the ID gone, not drawn on the item in its place.
    const q2 = await place('flow', 'li', '[Q-FLOW-002]');
    const q3 = await place('flow', 'li', '[Q-FLOW-003]');
    const q1Label = await place('flow', 'span.spec-id', '[Q-FLOW-001]');
    assert.equal(q1Label.text, '[Q-FLOW-001]');
    assert.equal(await pinOn('flowLater', q2), 'missing');
    assert.equal(await pinOn('flowLater', q3),
      '[Q-FLOW-003] The source screens lead to a whole-house view that is not drawn.');
    assert.equal(await pinOn('flowLater', q1Label),
      'label [Q-FLOW-001] If the deferred mode returns, it keeps the same pinned points.');

    // An item that got an ID keeps its pin, also edited at its end; so does
    // one with the same text after its new ID.
    const walls = await place('design', 'li', 'Walls are thick');
    const doors = await place('design', 'li', 'Doors are drawn');
    assert.equal(await pinOn('designLater', doors), '[R-DS-041] Doors are drawn as arcs.');
    assert.equal(await pinOn('designLater', walls),
      '[R-DS-040] Walls are thick and dark, rooms have a light background.');

    // A rewritten document: the item is gone, the pin is not drawn.
    const plan = await place('idea', 'li', 'Plan. A floor underlay');
    assert.equal(await pinOn('ideaLater', plan), 'missing');

    assert.deepEqual(errors, []);
    console.log('markdown-pin-anchor: ok');
  } finally {
    await browser.close();
  }
})().catch((e) => { console.error(e); process.exit(1); });
