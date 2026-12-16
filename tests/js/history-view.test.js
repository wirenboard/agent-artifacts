// The pins of an older version, static/history-view.js: a comment carried over from an earlier version is
// placed as one written before the file was replaced. Run: node --test tests/js
const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');

const STATIC = path.join(__dirname, '../../src/agent_artifacts/static');
const commentsModel = require(path.join(STATIC, 'comments-model.js'));

test('a comment from an earlier version is marked as replaced since', () => {
  let shown;
  const node = { querySelector: () => null, addEventListener() {} };
  const c = vm.createContext({ commentsModel, matchMedia: () => ({}), document: { getElementById: () => null },
    commentsPins: ({ pins }) => { shown = pins(); return { drawPins() {} }; } });
  const historyPins = vm.runInContext(fs.readFileSync(path.join(STATIC, 'history-view.js'), 'utf8') + '\nhistoryPins', c);
  const saved = (n, history) => ({ n, author: 'Bob', anchor: { type: 'element', selector: 'h2', text: 'x' }, by_agent: false, decision: null, history });
  historyPins({ panel: node, discussion: node, content: node, pinType: 'element', focusDiscussion() {},
    saved: [saved(1, { from: 1, later: 1 }), saved(2, null)] });
  assert.deepEqual(Array.from(shown, p => [p.key, p.replaced]), [['c1', true], ['c2', false]]);
});
