const { test } = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');
const source = fs.readFileSync(path.join(__dirname, '../../src/agent_artifacts/static/comments.js'), 'utf8');
const part = (from, to) => source.slice(source.indexOf(from), source.indexOf(to, source.indexOf(from)));

test('completed poll does not acknowledge; explicit visible open redraws strip and pins together', async () => {
  let unread = 1, strip = 1, pin = 1, marked = 0;
  const c = { id: 1 };
  const context = { document: { visibilityState: 'visible', activeElement: null },
    S: { comments: [], sel: 'c1', view: 'item', pos: 'm', edit: null, compose: null, order: ['c1'] },
    pollStopped: false, sending: false, fields: { reply: { value: '' } }, replyFor: 1, generation: 0, pollSeq: 0,
    loadBusy: false, slowWaiting: false, toastBox: { dataset: {} },
    fetchComments: async () => ({ comments: [c], reviewState: null }), applyReviewState: () => false,
    items: () => [{ key: 'c1' }], itemOf: () => ({ c }),
    markSeen: () => { unread = 0; marked++; }, ordered: () => [{ key: 'c1' }],
    go: () => { strip = unread; pin = unread; }, toChatEnd() {}, revealSoon() {}, protectRetainedCompose: () => false,
    render: () => { strip = unread; pin = unread; }, body: {}, desk: { matches: false },
  };
  vm.createContext(context);
  context.historyOpen = () => false;
  vm.runInContext(part('  async function poll()', '  setInterval(poll'), context);
  vm.runInContext(part('  function openItem(key)', '  // At middle height'), context);
  await context.poll();
  assert.deepEqual([marked, strip, pin], [0, 1, 1]);
  context.document.visibilityState = 'hidden'; context.openItem('c1');
  assert.equal(marked, 0);
  context.document.visibilityState = 'visible'; context.openItem('c1');
  assert.deepEqual([marked, strip, pin], [1, 0, 0]);
  assert.doesNotMatch(source, /acknowledgeVisibleReply/);
});

test('visual height override follows visual-only resize, zoom and desktop', () => {
  const properties = {}, classes = new Set();
  const context = { visual: { height: 240, scale: 1 }, desk: { matches: false },
    cancelAnimationFrame() {}, fields: {},
    document: { body: { style: { setProperty: (k, v) => { properties[k] = v; }, removeProperty: k => { delete properties[k]; } },
      classList: { toggle: (k, on) => on ? classes.add(k) : classes.delete(k) } } } };
  vm.createContext(context);
  vm.runInContext(part('  let visualFrame =', '  if (visual) visual.addEventListener'), context);
  context.syncVisualHeight(); assert.equal(properties['--visual-height'], '240px'); assert.ok(classes.has('visual-compact'));
  context.visual.scale = 2; context.syncVisualHeight(); assert.equal(properties['--visual-height'], undefined); assert.equal(classes.size, 0);
  context.visual.scale = 1; context.desk.matches = true; context.syncVisualHeight(); assert.equal(properties['--visual-height'], undefined);
});

test('keyboard and accessibility click activate once and focus current heading or grip', () => {
  for (const desktop of [false, true]) {
    const handlers = {}, heading = { focus() { focused = 'heading'; } }, grip = { addEventListener() {}, focus() { focused = 'grip'; } };
    let focused, opens = 0;
    const stripText = { setAttribute() {}, addEventListener(type, fn) { handlers[type] = fn; }, click() { handlers.click({ target: this, detail: 0 }); }, closest() { return null; } };
    const strip = { addEventListener(type, fn) { handlers[type] = fn; } };
    const context = { stripText, strip, grip, desk: { matches: desktop }, body: { querySelector: () => heading },
      drag: { dragged: () => false }, setPanel: open => { assert.equal(open, true); opens++; } };
    vm.runInNewContext(part('  stripText.setAttribute("role"', '  // --- Keys'), context);
    handlers.keydown({ key: 'Enter', preventDefault() {} });
    assert.equal(opens, 1); assert.equal(focused, desktop ? 'heading' : 'grip');
    stripText.click(); assert.equal(opens, 2);
  }
});

test('fold focuses visible strip or immersive floating menu', () => {
  for (const visible of [true, false]) {
    let focused = '';
    const stripText = { getClientRects: () => visible ? [1] : [], focus: () => { focused = 'strip'; } };
    const float = { getClientRects: () => [1], focus: () => { focused = 'float'; } };
    const context = { stripText, $: () => float };
    vm.runInNewContext(part('  function focusFoldTarget()', '  // A typed reply or a changed edit'), context);
    context.focusFoldTarget(); assert.equal(focused, visible ? 'strip' : 'float');
  }
});

test('viewport token falls back to vh without dynamic viewport support or JS override', () => {
  const css = fs.readFileSync(path.join(__dirname, '../../src/agent_artifacts/static/site.css'), 'utf8');
  assert.match(css, /--viewport-height:\s*100vh/);
  assert.match(css, /@supports\s*\(height:\s*100dvh\)\s*\{\s*:root\s*\{\s*--viewport-height:\s*100dvh/);
  assert.match(css, /body\s*\{\s*height:\s*var\(--visual-height,\s*var\(--viewport-height\)\)/);
  assert.match(css, /\.msg\.editing-draft textarea[^}]*max-height:[^;]*var\(--visual-height,\s*var\(--viewport-height\)\)/);
  assert.equal((css.match(/var\(--visual-height,\s*var\(--viewport-height\)\)/g) || []).length, 4);
  assert.doesNotMatch(css, /var\(--visual-height,\s*100dvh\)/);
});

test('seen counts survive two tabs and synchronize without acknowledging other threads', () => {
  const data = new Map([['aa-seen:art', JSON.stringify({ 3: 2 })]]);
  const storage = { get length() { return data.size; }, key: i => [...data.keys()][i],
    getItem: k => data.get(k) ?? null, setItem: (k, v) => data.set(k, v) };
  function tab() {
    let handler, renders = 0;
    const context = { artifact: 'art', localStorage: storage, S: {}, pending: new Set(),
      window: { addEventListener: (_, fn) => { handler = fn; } }, render: () => renders++,
      commentsModel: (_, { seen }) => ({ markSeen(c) { if ((seen[c.n] || 0) >= c.count) return false; seen[c.n] = c.count; return true; } }) };
    vm.runInNewContext(part('  const seenKey =', "  // An item's pin"), context);
    return { context, event: key => handler({ storageArea: storage, key, newValue: '1' }), get renders() { return renders; },
      seen: n => vm.runInNewContext(`seen[${n}] || 0`, context) };
  }
  const a = tab(), b = tab();
  assert.equal(a.seen(3), 2);
  a.context.markSeen({ n: 1, count: 2 });
  b.context.markSeen({ n: 2, count: 3 });
  b.event('aa-seen:art:1:2'); a.event('aa-seen:art:2:3');
  assert.deepEqual([a.seen(1), a.seen(2), b.seen(1), b.seen(2)], [2, 3, 2, 3]);
  assert.equal(a.seen(4), 0); assert.equal(a.renders, 1);
  // Stale acknowledgements of the same thread cannot lower a later count.
  a.context.markSeen({ n: 1, count: 5 }); b.context.markSeen({ n: 1, count: 4 });
  a.event('aa-seen:art:1:4'); b.event('aa-seen:art:1:5');
  const reloaded = tab(); assert.equal(reloaded.seen(1), 5); assert.equal(reloaded.seen(2), 3);
  data.set('aa-seen:art', '{invalid'); assert.equal(tab().seen(1), 5);
});

// The parts of comments.js that open and close comments, over a plain state.
const panel = (over = {}) => {
  const calls = { focused: 0, rendered: 0, toasts: [], hidden: 0, dropped: [] };
  let click;
  const context = { button: (_, fn) => { click = fn; return { append() {}, setAttribute() {} }; }, icon() {}, calls,
    press: () => click(), undoAction: null, archived: false, sending: false, reviewCount: () => 0, finishPending: () => false,
    S: { edit: null, sel: 'c1', view: 'item', pos: 'm', low: false, compose: null },
    fields: { reply: { value: '' }, compose: { value: '' } }, draftById: () => null,
    sheet: { contains: () => false }, DEFAULT_POS: { list: 'm', item: 'm', compose: 'm' }, canPin: () => true,
    document: { activeElement: null, body: { classList: { contains: () => false } } }, desk: { matches: false },
    render: () => calls.rendered++, focusFoldTarget: () => calls.focused++, hideToast: () => calls.hidden++,
    toast: (text, options) => calls.toasts.push([text, options?.label]), openFinish: view => { context.S.view = view; },
    dropCompose: quiet => { calls.dropped.push(quiet); context.S.compose = null; }, historyOpen: () => false,
    draftsText: n => `${n} ${n === 1 ? 'draft' : 'drafts'}`, ...over };
  vm.createContext(context);
  vm.runInContext(part('  function foldButton()', '  function titled(') + part('  function fold()', '  function focusFoldTarget()')
    + part('  function keeps()', '  // --- The name') + part('  function keepCompose()', '  const coarsePointer')
    + part('  function escape()', '  document.addEventListener("keydown"')
    + '\nthis.panelOpen = panelOpen; this.placing = placing;', context);
  return context;
};

test('explicit close focuses the strip and preserves the draft; passive folding still respects a pending reply', () => {
  const context = panel();
  context.S.compose = {}; context.fields.compose.value = 'Half a thought';
  context.foldButton(); context.press();
  assert.equal(context.calls.focused, 1); assert.equal(context.S.pos, 'strip');
  assert.equal(context.S.compose.retained, true);
  context.S.pos = 'm'; context.fields.reply.value = 'draft'; context.fold();
  assert.equal(context.S.pos, 'm'); assert.equal(context.calls.focused, 1);
  context.fields.reply.value = ''; context.fold();
  assert.equal(context.S.pos, 'strip'); assert.equal(context.calls.focused, 1); assert.equal(context.calls.rendered, 3);
});

test('a tap places a comment while comments are open, except over one comment', () => {
  const context = panel();
  const at = (view, pos, low = false) => { Object.assign(context.S, { view, pos, low }); return [context.panelOpen(), context.placing()]; };
  assert.deepEqual(at('list', 'm'), [true, true]);
  assert.deepEqual(at('compose', 'f'), [true, true]);
  assert.deepEqual(at('item', 'm'), [true, false]);
  assert.deepEqual(at('list', 'strip'), [false, false]);
  assert.deepEqual(at('list', 'strip', true), [true, true], 'after a saved draft only the strip is left');
  context.canPin = () => false; assert.deepEqual(at('list', 'm'), [true, false]);
  context.canPin = () => true; context.archived = true; assert.deepEqual(at('list', 'm'), [true, false]);
  context.archived = false; context.sending = true; assert.deepEqual(at('list', 'm'), [true, false]);
  context.sending = false; context.finishPending = () => true; assert.deepEqual(at('list', 'm'), [true, false]);
});

test('a tap on the file lets go of one comment, not of a list, a typed reply or closed comments', () => {
  const context = panel();
  context.blank(); assert.equal(context.S.pos, 'strip'); assert.equal(context.S.sel, null);
  for (const state of [{ view: 'list', pos: 'm', sel: 'c1' }, { view: 'item', pos: 'strip', sel: 'c1' }, { view: 'item', pos: 'm', sel: null }]) {
    Object.assign(context.S, state); context.blank();
    assert.deepEqual([context.S.view, context.S.pos, context.S.sel], [state.view, state.pos, state.sel]);
  }
  Object.assign(context.S, { view: 'item', pos: 'm', sel: 'c1' }); context.fields.reply.value = 'Half';
  context.blank(); assert.equal(context.S.pos, 'm');
});

test('closing comments drops an empty new draft and keeps a typed one', () => {
  const context = panel();
  Object.assign(context.S, { view: 'compose', compose: {} });
  context.setPanel(false); assert.deepEqual(context.calls.dropped, [true]); assert.equal(context.S.view, 'list');
  Object.assign(context.S, { view: 'compose', pos: 'm', compose: {} }); context.fields.compose.value = 'Typed';
  context.setPanel(false); assert.equal(context.S.compose.retained, true); assert.equal(context.S.view, 'compose');
  context.setPanel(true); assert.equal(context.S.pos, 'm'); assert.equal(context.S.view, 'compose');
});

test('Escape on a phone steps back and never loses typed text', () => {
  const at = (state, over = {}) => {
    const context = panel({ dialog: null, body: { querySelector: () => ({ focus() {} }) }, toggle: {}, ...over });
    context.go = view => { context.S.view = view; };
    Object.assign(context.S, state);
    return context;
  };
  let context = at({ view: 'compose', compose: {}, sel: null });
  context.escape(); assert.deepEqual([context.S.view, context.S.compose, context.S.pos], ['list', null, 'm'], 'an empty field goes, the list stays');
  context.escape(); assert.equal(context.S.pos, 'strip');
  context = at({ view: 'compose', compose: {}, sel: null }); context.fields.compose.value = 'Typed';
  context.escape(); assert.deepEqual([context.S.pos, context.S.compose.retained], ['strip', true]);
  const draft = { draftById: () => ({ text: 'Saved' }) };
  context = at({ edit: 'd1' }, draft); context.fields.edit = { value: 'Saved' };
  context.escape(); assert.deepEqual([context.S.edit, context.S.pos], [null, 'm'], 'an unchanged edit is let go');
  context = at({ edit: 'd1' }, draft); context.fields.edit = { value: 'Changed' };
  context.escape(); assert.deepEqual([context.S.edit, context.S.view, context.S.pos], ['d1', 'item', 'strip'], 'a changed one waits');
  context = at({}); context.fields.reply.value = 'Half';
  context.escape(); assert.deepEqual([context.S.sel, context.S.view, context.S.pos], ['c1', 'item', 'strip'], 'and so does a reply');
  context = at({ view: 'list', pos: 'strip', low: true, sel: null });
  context.escape(); assert.equal(context.panelOpen(), false);
});

test('closing comments in full screen says once which drafts are not sent', () => {
  let full = true;
  const context = panel({ reviewCount: () => 2, document: { activeElement: null, body: { classList: { contains: () => full } } } });
  context.setPanel(false); assert.deepEqual(context.calls.toasts, [['2 drafts, not sent yet', 'Review drafts']]);
  context.setPanel(false); assert.equal(context.calls.toasts.length, 1, 'nothing was open');
  context.setPanel(true); context.setPanel(false, false, true); assert.equal(context.calls.toasts.length, 1, 'entering and leaving full screen');
  context.setPanel(true); context.undoAction = () => {}; context.setPanel(false);
  assert.equal(context.calls.toasts.length, 1, 'another action, as Undo, is not replaced');
  context.undoAction = null; full = false; context.setPanel(true); context.setPanel(false);
  assert.equal(context.calls.toasts.length, 1, 'elsewhere the strip and the panel show them');
  vm.runInContext('undoAction = reviewDrafts', context); context.setPanel(true);
  assert.equal(context.calls.hidden, 1, 'opening takes the reminder away');
  context.reviewDrafts(); assert.equal(context.S.view, 'finish'); assert.equal(context.panelOpen(), true);
});

test('unavailable seen storage keeps acknowledgements in the current page', () => {
  const context = { artifact: 'art', S: {}, pending: new Set(), window: { addEventListener() {} },
    commentsModel: (_, { seen }) => ({ markSeen(c) { seen[c.n] = c.count; return true; } }) };
  Object.defineProperty(context, 'localStorage', { get() { throw new Error('denied'); } });
  vm.runInNewContext(part('  const seenKey =', "  // An item's pin"), context);
  context.markSeen({ n: 1, count: 2 });
  assert.equal(vm.runInNewContext('seen[1]', context), 2);
});

const control = () => ({ dataset: {}, setAttribute() {}, removeAttribute() {}, querySelector: () => ({ dataset: {} }) });

test('pending server count retains draft and Review drafts in the strip', () => {
  for (const count of [1, 2]) for (const review of [0, 1]) for (const archived of [false, true]) {
    const stripText = { replaceChildren(...nodes) { this.textContent = nodes.join(''); } };
    const strip = { children: [stripText], append(node) { this.children.push(node); } };
    const context = { archived, S: { loaded: false, comments: [], view: 'list' }, sheet: { dataset: { count: String(count) } },
      finishPending: () => false, stripText, strip, desk: { matches: false }, reviewCount: () => review,
      groupCounts: () => ({}), button: text => text, el: (_, __, text) => text,
      draftsText: n => `${n} draft`, toggle: control(), $: control, document: { querySelector: control } };
    vm.runInNewContext(part('  function renderStrip()', '  const views ='), context);
    context.renderStrip();
    assert.match(stripText.textContent, new RegExp(`${count} comment${count === 1 ? '' : 's'}`));
    if (review) { assert.match(stripText.textContent, /1 draft/); }
    assert.equal(strip.children.includes('Review drafts'), !!review && !archived); // in the archive the drafts wait
  }
});

test('what opens comments carries the count of those that need the person, not of drafts or of all', () => {
  for (const desktop of [false, true]) for (const need of [0, 2, 120]) {
    const make = (extra = {}) => ({ dataset: {}, attributes: {}, setAttribute(key, value) { this.attributes[key] = value; },
      removeAttribute(key) { delete this.attributes[key]; }, ...extra });
    const square = make(), toggle = make(), menu = make({ querySelector: () => square }), floating = make(), attention = {};
    const stripText = { replaceChildren() {} };
    const context = { archived: false, S: { loaded: true, comments: [], view: 'list' }, sheet: { dataset: {} },
      finishPending: () => false, stripText, strip: { children: [stripText], append() {} }, desk: { matches: desktop },
      reviewCount: () => 3, draftsText: n => `${n} drafts`, groupCounts: () => ({ need, agent: 5 }), button: text => text,
      el: (_, __, text) => text, toggle, $: id => id === 'float-button' ? floating : attention, document: { querySelector: () => menu } };
    vm.runInNewContext(part('  function renderStrip()', '  const views ='), context);
    context.renderStrip();
    const shown = { 0: undefined, 2: 2, 120: '99+' }[need];
    assert.deepEqual([toggle, floating, square].map(place => place.dataset.need), [shown, shown, shown]);
    assert.equal(toggle.attributes['aria-label'], need ? `Comments, ${need} need you` : 'Comments');
    assert.equal(attention.textContent, need ? `${need} need you` : '');
    for (const place of [floating, menu]) assert.equal(place.attributes['aria-describedby'], need ? 'comment-attention' : undefined);
  }
});

test('the strip of a phone says how to go on: the first comment, the next spot, the drafts', () => {
  const strip = (over, state = {}) => {
    const text = { replaceChildren(...nodes) { this.said = nodes.join(''); } };
    const context = { archived: false, S: { loaded: true, comments: [], view: 'list', pos: 'strip', low: false, ...state }, sheet: { dataset: {} },
      finishPending: () => false, stripText: text, desk: { matches: false }, reviewCount: () => 0, draftsText: n => `${n} draft`,
      groupCounts: () => ({}), button: label => label, el: (_, __, said) => said, pinHint: end => `Tap a spot ${end}`,
      strip: { children: [text], append(node) { this.children.push(node); }, replaceChildren(...nodes) { this.children = nodes; } },
      toggle: control(), $: control, document: { querySelector: control }, ...over };
    vm.runInNewContext(part('  function renderStrip()', '  const views ='), context);
    context.renderStrip();
    return [text.said, context.strip.children.slice(1)];
  };
  assert.deepEqual(strip({}), ['Add a comment ›', []]);
  assert.deepEqual(strip({ archived: true }), ['No comments yet', []]);
  assert.deepEqual(strip({ desk: { matches: true } }), ['No comments yet', []]);
  assert.deepEqual(strip({ reviewCount: () => 1 }, { low: true }), ['1 draft · Tap a spot to add more.', ['Done']]);
  assert.deepEqual(strip({ reviewCount: () => 1 }), ['1 draft', ['Review drafts']]);
});

test('discussion shows a confirmed result and, once drafts are known, its review step, with no whole-file draft', () => {
  for (const desktop of [false, true]) for (const review of [0, 1]) for (const hasResult of [false, true])
  for (const draftsLoaded of [false, true]) for (const archived of [false, true]) {
    const draft = { draft: true };
    const context = { archived, S: { loaded: false, draftsLoaded }, sheet: { dataset: { count: '1' } },
      fields: { general: { value: '' } },
      reviewResultNote: () => hasResult ? 'Review closed. Read the summary' : null,
      desk: { matches: desktop }, stored: true, titled: text => text, placing: () => !archived, reviewCount: () => review,
      items: () => review ? [draft] : [], groups: () => review ? [{ id: 'drafts', title: 'Drafts', items: [draft] }] : [],
      FOLDED: new Set(), row: () => 'draft row', status: () => '', finishBar: () => 'Finish review', finishPending: () => false,
      el: (_, __, text) => text === undefined ? { append(x) { this.child = x; } } : text,
      button: text => text };
    vm.createContext(context);
    vm.runInContext(part('  const views =', '  function toWhom()') + '\nthis.list = views.list;', context);
    const [content, footer] = context.list();
    assert.equal(content[0], 'Loading comments…');
    // What is about the whole file goes in the general comment, in the review step.
    assert.ok(!content.some(node => /whole file/i.test(String(node && (node.child ?? node)))));
    assert.equal(content.includes('draft row'), !!review);
    assert.equal(content.includes('Review closed. Read the summary'), hasResult);
    // Without drafts the step holds the general comment alone, but not before the drafts are known.
    // In the archive there is nothing to add and nothing to send.
    assert.equal(footer.includes('Finish review'), (!!review || draftsLoaded) && !archived);
  }
});

test('report readiness alone redraws the existing discussion and only then links to the Doc', async () => {
  const rendered = [];
  const context = { S: { loaded: true, comments: [], reviewState: 'pending' },
    document: { visibilityState: 'visible', activeElement: null }, fields: {},
    pollStopped: false, sending: false, generation: 0, pollSeq: 0, finishPending: () => false,
    loadBusy: false, slowWaiting: false, toastBox: { dataset: {} },
    fetchComments: async () => ({ comments: [], reviewState: 'ready:example-id' }),
    render: () => rendered.push(context.reviewResultNote()),
    el: (tag, cls, text) => ({ tag, text, append(node) { this.link = node; } }) };
  vm.createContext(context);
  vm.runInContext(part('  function applyReviewState(', '  async function load('), context);
  vm.runInContext(part('  function reviewResultNote()', '  // --- Pins'), context);
  context.historyOpen = () => false;
  vm.runInContext(part('  async function poll()', '  setInterval(poll'), context);
  assert.equal(context.reviewResultNote().link, undefined);
  await context.poll();
  assert.equal(rendered.length, 1);
  assert.equal(rendered[0].link.text, 'Read review notes');
  assert.equal(rendered[0].link.href, 'https://docs.google.com/document/d/example-id/edit');
  assert.equal(rendered[0].link.rel, 'noopener noreferrer');
  context.S.reviewState = 'closable:updating:example-id';
  assert.equal(context.reviewResultNote().link.href, rendered[0].link.href);
  assert.match(context.reviewResultNote().text, /pending/);
  context.S.reviewState = 'pending:notes:example-id';
  assert.equal(context.reviewResultNote().link.href, rendered[0].link.href);
  assert.match(context.reviewResultNote().text, /outcome is pending/);
  context.S.reviewState = 'ready:../../outside';
  assert.equal(context.reviewResultNote(), null);
});

test('Workspace picking works without the anonymous name dialog', () => {
  const expression = source.match(/picking: \(\) => ([^,]+),/)[1];
  const picking = (placing, dialog) => vm.runInNewContext(expression, { historyOpen: () => false, placing: () => placing, dialog });
  assert.deepEqual([picking(true, null), picking(false, null), picking(true, { hidden: false })], [true, false, false]);
});

test('without drafts the review step opens as the general comment, first on content that takes no pins', () => {
  const context = { archived: false, S: {}, fields: { general: { value: '' } }, reopening: false, pinType: 'element', page: { off: false },
    canFinishReview: () => false, openFinish() {}, reviewActions: (first, second) => [first, second], items: () => [],
    button: (text, _, cls) => ({ text, cls, dataset: {}, setAttribute() {} }) };
  vm.createContext(context);
  vm.runInContext(part('  function finishBar(', '  function reviewResultNote()'), context);
  const step = count => { const [, b] = context.finishBar(count); return [b.text, b.cls, b.dataset.reviewTrigger]; };
  assert.deepEqual(step(0), ['General comment…', 'btn', 'finish']);
  assert.deepEqual(step(2), ['Review drafts · 2', 'btn pri', 'finish']);
  context.page.off = true; // a page whose pin script is blocked
  assert.deepEqual(step(0), ['General comment…', 'btn pri', 'finish']);
  context.page.off = false; context.pinType = '';
  assert.deepEqual(step(0), ['General comment…', 'btn pri', 'finish']);
  context.items = () => [{}];
  assert.deepEqual(step(0), ['General comment…', 'btn', 'finish'], 'with comments to read it is one of the actions');
});

test('a review is not sent before the drafts it would publish are known', () => {
  const context = { S: { loaded: true, draftsLoaded: false }, sending: false, finishPending: () => false,
    canFinishReview: () => true, reviewCount: () => 0, fields: { general: { value: 'Overall fine' } } };
  vm.createContext(context);
  vm.runInContext(part('  const sendBlocked', '  function submitLabel') + '\nthis.sendBlocked = sendBlocked;', context);
  assert.equal(context.sendBlocked(false), true);
  context.S.draftsLoaded = true;
  assert.equal(context.sendBlocked(false), false);
  context.fields.general.value = ' ';
  assert.equal(context.sendBlocked(false), true);
});

test('the page is told which comments and drafts are older than the file', () => {
  const commentsModel = require('../../src/agent_artifacts/static/comments-model.js');
  const anchor = { type: 'element', selector: 'td', text: 'No', x: 0.5, y: 0.5 };
  const comment = (n, before) => ({ id: n, n, author: 'A', text: 'a', anchor, replies: [], before_replace: before });
  const draft = (id, at) => ({ id, kind: 'comment', text: 'a', anchor, created_at: `2026-12-16T${at}:00Z` });
  const S = { comments: [comment(1, true), comment(2, false)], drafts: [draft(3, '10:00'), draft(4, '12:00')], sel: null, view: 'list', pos: 'm', compose: null };
  const model = commentsModel(S);
  const context = vm.createContext({ S, model, items: model.items, pinnable: () => true, draftVersionNote: () => null,
    desk: { matches: true }, sheet: { dataset: {} }, fileAt: '2026-12-16T11:00:00Z' });
  vm.runInContext(part('  function pinList()', '  // A tap on a pin'), context);
  assert.deepEqual(Array.from(context.pinList(), p => [p.key, p.replaced]).sort(), [['c1', true], ['c2', false], ['d3', true], ['d4', false]]);
});

test('Undo of a finished review returns to its comment, or stays with a reply typed meanwhile', async () => {
  for (const [typed, expected] of [['', 'c1'], ['Half', 'c2']]) {
    const context = vm.createContext({ S: { finishRequest: { id: 7 }, submissions: {}, sel: 'c2' }, finishPending: () => true, replyFor: 2,
      fields: { reply: { value: typed }, finalNote: { value: '' } }, reviewFrom: { from: 'item', sel: 'c1', pos: 'm' },
      call: async () => ({ text: '' }), changed() {}, setFinishProgress() {}, toast() {}, load() {}, go: view => assert.equal(view, 'item') });
    vm.runInContext(part('  async function undoFinish()', '  async function reopenReview()'), context);
    await context.undoFinish();
    assert.equal(context.S.sel, expected);
  }
});

test('a comment in the archive offers no reply, edit, delete, undo or accept', () => {
  const node = (tag, cls = '', text = '') => ({ tag, cls, text, children: [], dataset: {}, classList: { add() {} }, setAttribute() {},
    append(...kids) { this.children.push(...kids); } });
  const labels = out => [out].flat(Infinity).flatMap(n => n && typeof n === 'object' ? [n.text, ...labels(n.children)] : []).filter(Boolean);
  const shown = archived => {
    const c = { n: 1, text: 'Why?', author: 'Ann', replies: [], created_at: 'now', agent: null };
    const dec = { kind: 'approve' }, reply = { id: 'd1', text: 'Soon', updated_at: 'now' };
    let withDecision = true;
    const it = { key: 'c1', c, pend: false, draft: false };
    const context = { archived, replyFor: null, S: { edit: null, pos: 'm', sel: 'c1', reviewState: null }, sheet: { dataset: {} }, desk: { matches: true },
      el: node, button: (label, _, cls) => node('button', cls, label), mark: () => node('i'), icon: () => node('i'),
      pinMarks: { historyText: () => '' }, lost: () => false, page: {}, where: () => 'p', when: () => 'now', miniPin: () => node('i'),
      publishedText: text => node('div', 'text', text), decisionOn: () => withDecision ? dec : null, repliesOn: () => [reply],
      model: { proposalCanApprove: () => false, earlierAccept: () => null, initial: () => 'A' },
      draftVersionNote: () => null, lostClass: () => '', lostText: () => '', editor: () => [], startEdit() {}, deleteDraft() {},
      undoDecision() {}, decide() {}, itemOf: () => it, inOrder: () => [it], go() {}, step() {}, foldButton: () => node('b'),
      replyPill: () => node('div', 'pill reply-editor', 'Reply field'), finishBar: () => node('div'), finishPending: () => false, reviewCount: () => 0,
      acceptAllShown: () => true, acceptable: () => [1, 2], acceptAll() {}, views: {} };
    vm.createContext(context);
    vm.runInContext(part('  function acceptAllButton(', '\n  }\n') + '\n  }\n' + part('  function draftMsg(', '  function editor(')
      + part('  function thread(', '  function replyPill(')
      + 'Object.assign(views, {' + source.slice(source.indexOf('    item() {'), source.indexOf('\n    },\n', source.indexOf('    item() {')) + 7) + '});', context);
    const thread = labels(context.thread(it)); withDecision = false; it.pend = true;
    const accepting = labels(context.thread(it));
    const draft = labels(context.draftMsg({ d: { id: 'd2', updated_at: 'now' }, text: 'Mine' }));
    const [, footer] = context.views.item();
    return { thread, accepting, draft, footer: labels(footer), all: context.acceptAllButton() };
  };
  const open = shown(false), away = shown(true);
  assert.ok(open.thread.includes('Undo') && open.thread.includes('Edit') && open.accepting.includes('✓ Accept'));
  assert.deepEqual(open.draft, ['Your draft', 'now', 'Mine', 'Edit', 'Delete']);
  assert.deepEqual([open.footer, away.footer], [['Reply field'], []]);
  assert.ok(open.all && !away.all);
  for (const label of ['Undo', 'Edit', 'Delete', '✓ Accept']) {
    assert.ok(!away.thread.includes(label) && !away.accepting.includes(label) && !away.draft.includes(label), label);
  }
});
