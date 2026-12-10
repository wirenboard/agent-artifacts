// The extension's series (extension/series.js): the published file and the helpers around it.
// IndexedDB and the browser's APIs are checked in tests/browser/extension-series.cjs.
const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');

const source = fs.readFileSync(path.join(__dirname, '../../extension/series.js'), 'utf8');
const c = { chrome: {}, URL, Date, JSON, Math, String };
vm.createContext(c);
vm.runInContext(source, c);
const { Series } = c;

test('the published address drops the query and the # part', () => {
  assert.equal(Series.address('https://crm.example.com/deals/412?token=abc&q=x#tab=2'), 'https://crm.example.com/deals/412');
  assert.equal(Series.address('http://localhost:8080/'), 'http://localhost:8080/');
  assert.equal(Series.address('not an address'), '');
  // Not on the web: no address, not "null/home/…".
  assert.equal(Series.address('file:///home/user/plan.html'), '');
  assert.equal(Series.address('about:blank'), '');
});

test('sizes are written as the service writes them', () => {
  assert.deepEqual([500, 2048, 1.5 * 1024 * 1024, 25 * 1024 * 1024].map(Series.size), ['500 B', '2.0 KB', '1.5 MB', '25.0 MB']);
});

test('the estimate covers each image as base64', () => {
  const frame = { image: { size: 3000 }, caption: 'a', title: 'b', url: 'c' };
  assert(Series.estimate([frame, frame]) >= 2 * 4000);
  assert(Series.estimate([]) > 0);
});

function parse(html) {
  const json = html.match(/<script type="application\/json" id="series">(.*?)<\/script>/s)[1];
  return JSON.parse(json);
}

test('the file holds the frames in order, each image named Frame N, and the data for an agent', () => {
  const frames = [
    { caption: '', title: 'Deals', url: 'https://crm.example.com/deals', time: Date.UTC(2026, 11, 10, 9), press: null, src: 'data:image/png;base64,AAA' },
    { caption: 'Stage menu open', title: 'Deal #412', url: 'https://crm.example.com/deals/412', time: Date.UTC(2026, 11, 10, 9, 1),
      press: { x: 0.25, y: 0.5, name: 'Move to stage' }, src: 'data:image/png;base64,BBB' },
  ];
  const html = Series.html('CRM deals', frames, new Date(Date.UTC(2026, 11, 10)));
  assert.match(html, /<title>CRM deals<\/title>/);
  assert.match(html, /<p>2 frames · 2026-12-10<\/p>/);
  assert.match(html, /<b>Frame 1<\/b><small>Deals · https:\/\/crm\.example\.com\/deals<\/small>/);
  assert.match(html, /<b>2\. Stage menu open<\/b>/);
  assert.match(html, /<img alt="Frame 1" style="display:block" src="data:image\/png;base64,AAA">/);
  assert.match(html, /<img alt="Frame 2" style="display:block" src="data:image\/png;base64,BBB"><span class="press" style="left:25%;top:50%"><\/span>/);
  assert.match(html, /\.press\{[^}]*pointer-events:none/, 'a pin on a recorded frame lands on the image');
  const data = parse(html);
  assert.equal(data.title, 'CRM deals');
  assert.deepEqual(data.frames.map(f => [f.n, f.caption, f.url, f.time]), [
    [1, '', 'https://crm.example.com/deals', '2026-12-10T09:00:00.000Z'],
    [2, 'Stage menu open', 'https://crm.example.com/deals/412', '2026-12-10T09:01:00.000Z'],
  ]);
  assert.equal(data.frames[1].press.name, 'Move to stage');
});

test('text from pages and captions cannot break out of the file', () => {
  const evil = '</script><script>alert(1)</script><b onclick="x">';
  const html = Series.html(evil, [{ caption: evil, title: evil, url: 'https://e.example/', time: 0, press: null, src: 'data:image/png;base64,A' }]);
  assert.equal((html.match(/<script/g) || []).length, 1, 'only the data block');
  assert(!html.includes('<b onclick'));
  assert.equal(parse(html).frames[0].caption, evil, 'the data keeps the text as it was');
});

test('one frame is "1 frame"', () => {
  assert.match(Series.html('T', [{ caption: '', title: '', url: '', time: 0, press: null, src: 'data:,' }]), /<p>1 frame · /);
});
