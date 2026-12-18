const { test } = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');
const source = fs.readFileSync(require('node:path').join(__dirname, '../../src/agent_artifacts/static/comments.js'), 'utf8');
const section = source.slice(source.indexOf('  class ApiError'), source.indexOf('  // --- Items'));
function setup(fetch) {
  const c = { fetch, artifact: 'fixture', asAuthor: {}, sheet: { dataset: {} }, setTimeout, clearTimeout, loadNotice() {} };
  vm.createContext(c); vm.runInContext(section, c); return c;
}
const response = (status, data) => ({ status, ok: status >= 200 && status < 300, headers: {}, json: async () => { if (data instanceof Error) throw data; return data; } });
test('exchange uses only explicit safe copy and narrowly recognizes name refusals', async () => {
  for (const [status, data, expected, name] of [
    [400, { error: 'bad_request', message: 'X-Author-Key must be 22 URL-safe base64 characters' }, 'Try again.', false],
    [400, { error: 'bad_request', message: "anchor must be null or ['type']" }, 'Try again.', false],
    [400, { error: 'bad_request', message: 'author must be one line' }, 'Try again.', true],
    [400, { error: 'bad_request', message: 'author is longer than 64 characters' }, 'Try again.', true],
    [400, { error: 'bad_request', message: 'author secret internal failure' }, 'Try again.', false],
    [429, { message: 'secret' }, 'Wait a minute and try again.', false],
    [404, { message: 'secret' }, 'Refresh and try again.', false],
    [409, { error: 'too_many_drafts', message: 'secret' }, 'Delete a draft and try again.', false],
    [409, { error: 'too_many_comments' }, 'Remove a new comment and try again.', false],
    [409, { error: 'too_many_replies' }, 'Remove a reply and try again.', false],
    [409, { error: 'too_many_secret', message: 'secret' }, 'Try again.', false],
    [409, { error: { toString: null } }, 'Try again.', false],
    [409, { error: ['too_many_drafts'] }, 'Try again.', false],
    [500, { message: 'stack secret' }, 'Try again.', false],
    [502, new Error('bad JSON'), 'Try again.', false],
    [200, new Error('bad JSON'), 'Try again.', false],
  ]) {
    const c = setup(async () => response(status, data));
    await assert.rejects(c.exchange('POST', '/drafts', {}), e => {
      const copy = c.errorCopy(e, 'Could not save the draft.');
      assert.ok(copy.endsWith(expected), copy); assert.equal(e.nameRejected, name);
      if (status === 409 && typeof data.error !== 'string') assert.equal(copy, 'Could not save the draft. Try again.');
      assert.doesNotMatch(copy, /secret|author|anchor|502|stack/i); return true;
    });
  }
  const c = setup(async () => { throw new Error('offline secret'); });
  await assert.rejects(c.exchange('GET', '/comments'), e => {
    assert.equal(c.errorCopy(e, 'Could not load comments.'), 'Could not load comments. Check the connection and try again.'); return true;
  });
});

function reviewAction(context) {
  context.foot = { querySelectorAll: () => [] };
  context.paintPlacing = () => {};
  if (context.finishButton) context.finishButton.setAttribute = () => {};

  const block = (a, b) => source.slice(source.indexOf(a), source.indexOf(b, source.indexOf(a)));
  vm.runInContext(block('  const sendLabel', '  // Where the review goes'), context);
  vm.runInContext(block('  async function finish(closing)', '  // --- Fields'), context);
}

test('load, save and review handlers use local action copy, retaining inputs until success', () => {
  assert.match(source, /errorCopy\(failed, "Could not load comments\."\)/);
  assert.match(source, /errorCopy\(e, "Could not save the draft\."\)/);
  assert.match(source, /errorCopy\(e, closing \? "Could not finish the review\." : "Could not publish comments\."/);
  assert.doesNotMatch(source, /toast\([^\n]*e\.message/);
  assert.match(source, /await call\("POST", "\/drafts"[\s\S]*?fields\.compose\.value = ""[\s\S]*?catch \(e\)/);
  assert.match(source, /await call\("POST", "\/review"[\s\S]*?if \(area\.value === general\) area\.value = ""[\s\S]*?catch \(e\)/);
});

test('draft failure preserves input and re-enables retry; name refusal retains correction path', async () => {
  const part = (a, b) => source.slice(source.indexOf(a), source.indexOf(b, source.indexOf(a)));
  const field = { value: 'unsaved words' }, notices = [], removed = [];
  const c = { workspaceAuthor: null, S: { compose: { anchor: null }, drafts: [] }, fields: { compose: field },
    sendButton: { disabled: false }, savingDraft: false, name: 'Old', nameInput: { value: '' }, NAME_KEY: 'name',
    localStorage: { removeItem: x => removed.push(x) }, toast: x => notices.push(x),
    errorCopy: (e, action) => action + ' Try again.',
    call: async () => { throw { status: 400, nameRejected: true }; } };
  vm.createContext(c); vm.runInContext(part('  function nameRefused(e)', '  // --- Decisions and replies'), c);
  assert.equal(await c.addDraft(), false); assert.equal(field.value, 'unsaved words');
  assert.equal(c.sendButton.disabled, false); assert.equal(c.name, null);
  assert.equal(c.nameInput.value, 'Old'); assert.deepEqual(removed, ['name']);
  assert.equal(notices[0], 'That name cannot be used. Give another one.');
  c.workspaceAuthor = 'Verified'; c.name = 'Verified';
  assert.equal(c.nameRefused({ nameRejected: true }), false);
  assert.equal(c.name, 'Verified');
});

// Fake timers: load() waits through them, so the clock jumps to each wake-up.
function clocked(c) {
  let now = 0; const timers = new Set();
  c.Date = { now: () => now };
  c.setTimeout = (fn, ms) => { const t = { fn, at: now + ms }; timers.add(t); return t; };
  c.clearTimeout = (t) => timers.delete(t);
  // Runs every timer due in the next `ms`, letting the promises between them settle.
  c.advance = async (ms) => {
    const until = now + ms;
    for (;;) {
      await new Promise((done) => setImmediate(done));
      const due = [...timers].filter((t) => t.at <= until).sort((a, b) => a.at - b.at)[0];
      if (!due) { now = Math.max(now, until); return; }
      timers.delete(due); now = due.at; due.fn();
    }
  };
  return c;
}

function loading(fetch) {
  const c = clocked(setup(fetch));
  const notices = [], states = [];
  Object.assign(c, { generation: 0, S: {}, noteFile() {}, render: () => { c.renders++; }, renders: 0,
    toast: (text, opts) => notices.push([text, opts]), loadNotice: (state) => states.push(state) });
  return { c, notices, states };
}

const fine = (url) => ({ ...response(200, url.endsWith('/comments') ? [{ n: 1 }] : [{ id: 'saved' }]), headers: { get: () => null } });

test('a refused load shows safe copy at once and a later load recovers', async () => {
  let failing = true;
  const { c, notices, states } = loading(async (url) => url.endsWith('/comments') && failing
    ? response(404, { message: 'SECRET' }) : fine(url));
  const done = c.load(); await c.advance(0); await done;
  assert.equal(notices[0][0], 'Could not load comments. It may no longer be available. Refresh and try again.');
  assert.equal(notices[0][1].error, true); assert.deepEqual(states, [null]);
  assert.equal(c.renders, 0);
  failing = false;
  const again = c.load(); await c.advance(0); await again;
  assert.equal(c.S.comments[0].n, 1); assert.equal(c.S.drafts[0].id, 'saved'); assert.equal(c.renders, 1);
});

test('a server that fails for a moment is asked again quietly', async () => {
  let fails = 2;
  const { c, notices, states } = loading(async (url) => url.endsWith('/comments') && fails-- > 0
    ? response(502, new Error('proxy page')) : fine(url));
  const done = c.load(); await c.advance(20000); await done;
  assert.deepEqual(notices, []);
  assert.deepEqual(states, ['waiting', null]);
  assert.equal(c.S.comments[0].n, 1); assert.equal(c.renders, 1);
});

test('past the patience the toast says it takes a while, without an error', async () => {
  const { c, notices, states } = loading(async () => { throw new Error('offline'); });
  const done = c.load(); await c.advance(60000); await done;
  assert.deepEqual(notices, []);
  assert.deepEqual(states, ['waiting', 'slow']);
  assert.equal(c.renders, 0);
});

test('a request that hangs past the patience offers Retry, and its late answer still lands', async () => {
  let answer;
  const { c, notices, states } = loading((url) => url.endsWith('/comments')
    ? new Promise((resolve) => { answer = () => resolve(fine(url)); }) : fine(url));
  const done = c.load(); await c.advance(10000);
  assert.deepEqual(states, ['waiting', 'slow']);
  answer(); await c.advance(10000); await done;
  assert.deepEqual(states, ['waiting', 'slow', null]); assert.deepEqual(notices, []);
  assert.equal(c.S.comments[0].n, 1);
});

test('a load overtaken by a change leaves the toast to the newer load', async () => {
  const { c, states } = loading(async () => { throw new Error('offline'); });
  const first = c.load(); await c.advance(1500);
  c.generation++; // a change: its own load() follows
  await c.advance(20000); await first;
  assert.deepEqual(states, ['waiting', null]);
  const second = c.load(); await c.advance(1500);
  const third = c.load(); await c.advance(60000); await second; await third;
  assert.deepEqual(states, ['waiting', null, 'waiting', 'waiting', 'slow']);
});

test('comment polling asks about the displayed version without adopting head', async () => {
  const old = 'a'.repeat(22), next = 'b'.repeat(22), calls = [];
  const c = setup(async url => {
    calls.push(url);
    return { ...response(200, []), headers: { get: name => name === 'X-Artifact-Version' ? next : null } };
  });
  c.sheet.dataset.version = old;
  let found;
  c.noteFile = (_, latest) => { found = latest; };
  await c.fetchComments();
  assert.deepEqual(calls, [`/a/fixture/comments?version=${old}`]);
  assert.equal(found, next);
  assert.equal(c.sheet.dataset.version, old);
});

test('saving a placed pin sends the version kept with the spot, not the new head', async () => {
  const old = 'a'.repeat(22), next = 'b'.repeat(22), requests = [];
  const field = { value: '', focus() {} }, anchor = { type: 'point', x: .1, y: .4 };
  const c = { historyOpen: () => false, S: { drafts: [], pos: 'm' }, fields: { compose: field },
    placing: () => true, replyFirst: () => false, panelOpen: () => true, desk: { matches: false },
    pinVersion: old, sheet: { dataset: { version: old } }, savingDraft: false,
    name: 'Viewer', sendButton: {}, go() {}, revealSoon() {}, changed() {}, render() {},
    strip: { classList: { add() {}, remove() {} } },
    call: async (method, path, data) => { requests.push({ method, path, data }); return { id: 'saved' }; } };
  vm.createContext(c);
  vm.runInContext(source.slice(source.indexOf('  function place(anchor)'), source.indexOf('  // --- Decisions and replies')), c);
  c.place(anchor);
  c.pinVersion = null;
  c.sheet.dataset.version = next;
  c.place({ ...anchor, x: .8 }); // The old frame may be visible during Show.
  assert.equal(c.S.compose.anchor, anchor);
  c.pinVersion = next;
  field.value = 'Kept at the old spot';
  assert.equal(await c.addDraft(), true);
  assert.match(JSON.stringify(requests), new RegExp(`"version":"${old}"`));
  assert.equal(requests[0].data.anchor, anchor);
  assert.equal(requests[0].path, '/drafts');
});

test('finish failure retains saved draft and text, enables retry, then publishes', async () => {
  let failing = true; const notices = [], payloads = [];
  const saved = { id: 'saved', kind: 'new', text: 'saved draft' };
  const c = setup(async (url, init) => {
    if (url.endsWith('/review')) {
      payloads.push(JSON.parse(init.body));
      return failing ? response(409, { error: 'too_many_comments', message: 'SECRET' }) : response(200, [{ n: 1 }]);
    }
    return { ...response(200, url.endsWith('/drafts') && failing ? [saved] : []), headers: { get: () => null } };
  });
  Object.assign(c, { generation: 0, S: { toAgent: false, comments: [], drafts: [saved], submissions: {}, draftsLoaded: true },
    reviewFrom: null,
    fields: { general: { value: 'typed text' } }, sending: false, deciding: false, name: 'Tester',
    finishButton: { disabled: false, isConnected: true }, flushDeletes: async () => true,
    reviewCount: () => c.S.drafts.length, liveDrafts: () => c.S.drafts, noteFile() {}, render() {},
    toast: text => notices.push(text), nameRefused: () => false });
  reviewAction(c);
  await c.finish(false); await new Promise(setImmediate);
  assert.equal(notices[0], 'Could not publish comments. This file cannot hold more comments. Remove a new comment and try again.');
  assert.equal(c.fields.general.value, 'typed text'); assert.equal(c.S.drafts[0].text, 'saved draft');
  assert.equal(c.finishButton.disabled, false); assert.equal(payloads[0].agent, undefined);
  failing = false; await c.finish(false); await new Promise(setImmediate);
  assert.equal(notices.at(-1), 'Review published'); assert.equal(c.fields.general.value, '');
  assert.equal(c.S.drafts.length, 0); assert.equal(payloads.length, 2); assert.equal(payloads[1].text, 'typed text');
});

test('stale Workspace review sends the page marker, preserves text and never retries', async () => {
  let calls = 0; const notices = [];
  const c = setup(async (url, init) => {
    calls++;
    assert.equal(url, '/a/fixture/review');
    assert.equal(init.headers['X-Workspace-Session'], 'page-marker');
    assert.equal(JSON.parse(init.body).text, 'unsent review');
    return response(409, { error: 'workspace_session_changed' });
  });
  Object.assign(c, { asAuthor: { 'X-Workspace-Session': 'page-marker' },
    S: { toAgent: false, comments: [], drafts: [], draftsLoaded: true }, fields: { general: { value: 'unsent review' } },
    sending: false, deciding: false, name: 'Alice', finishButton: { disabled: false, isConnected: true },
    flushDeletes: async () => true, reviewCount: () => 0, liveDrafts: () => [], load: () => {},
    toast: text => notices.push(text), nameRefused: () => false });
  reviewAction(c);
  await c.finish(false);
  assert.equal(c.fields.general.value, 'unsent review');
  assert.match(notices.at(-1), /Sign-in changed.*Copy.*reload/);
  await c.finish(false);
  assert.equal(calls, 1);
  assert.equal(c.fields.general.value, 'unsent review');
  assert.match(notices.at(-1), /Sign-in changed.*Copy.*reload/);
});

function refreshAction(context) {
  context.archived ??= false;
  context.historyOpen = () => false;
  context.document.addEventListener ??= () => {};
  context.document.dispatchEvent ??= () => {};
  context.CustomEvent ??= class { constructor(type, options) { this.type = type; this.detail = options?.detail; } };
  context.setTimeout ??= setTimeout;
  context.clearTimeout ??= clearTimeout;
  context.AbortController = AbortController;
  vm.createContext(context);
  vm.runInContext(source.slice(source.indexOf('  let showing = false;'), source.indexOf('  let pollSeq')), context);
}

test('file refresh never adopts another session marker or reloads old input', async () => {
  let reloaded = false, notice = '';
  const fresh = { getElementById: () => ({ dataset: { workspaceMarker: 'new-session', kind: 'html' } }) };
  const c = { showing: false, workspaceMarker: 'old-session', sessionChanged: false,
    fetch: async () => ({ ok: true, text: async () => 'fresh' }),
    DOMParser: class { parseFromString() { return fresh; } },
    document: { querySelector: () => ({}) }, $: () => null,
    sheet: { dataset: { kind: 'html', workspaceMarker: 'old-session' } },
    location: { pathname: '/a/fixture', reload: () => { reloaded = true; } },
    ApiError: class {}, errorCopy: () => 'Sign-in changed. Copy text and reload.',
    toast: text => { notice = text; } };
  refreshAction(c);
  await c.showNewFile();
  assert.equal(c.sessionChanged, true); assert.equal(reloaded, false);
  assert.equal(c.sheet.dataset.workspaceMarker, 'old-session');
  assert.match(notice, /Sign-in changed.*Copy.*reload/);
  fresh.getElementById = () => null;
  c.sessionChanged = false; notice = '';
  await c.showNewFile();
  assert.equal(c.sessionChanged, true); assert.equal(reloaded, false);
  assert.match(notice, /Sign-in changed.*Copy.*reload/);
  assert.equal(c.signedOut, false);
  c.sessionChanged = false;
  c.fetch = async () => ({ ok: true, redirected: true, text: async () => 'sign in' });
  fresh.querySelector = selector => selector === 'form[action="/auth/start"]' ? {} : null;
  await c.showNewFile();
  assert.equal(c.sessionChanged, true);
  assert.equal(c.signedOut, true);
  assert.equal(reloaded, false);
});

test('file refresh 404 preserves unsent text and reports that the file is gone', async () => {
  let calls = 0, reloaded = false, notice = '';
  const c = { showing: false, workspaceMarker: 'old-session', sessionChanged: false,
    fetch: async () => { calls++; return { ok: false, status: 404 }; },
    document: { querySelector: () => ({}) }, $: () => null,
    fields: { general: { value: 'unsent review' } },
    sheet: { dataset: { kind: 'html', workspaceMarker: 'old-session' } },
    location: { pathname: '/a/fixture', reload: () => { reloaded = true; } },
    toast: text => { notice = text; } };
  refreshAction(c);
  await c.showNewFile();
  assert.equal(calls, 1); assert.equal(reloaded, false); assert.equal(c.sessionChanged, false);
  assert.equal(c.fields.general.value, 'unsent review');
  assert.match(notice, /file is no longer available/i);
  assert.doesNotMatch(notice, /sign-in changed/i);
});

test('Show retries transient failures silently, honours Retry-After, waits for input focus and keeps drafts', async () => {
  let now = 0, calls = 0, drafts = 0, serial = 0, onVisibility, swapped = null;
  const timers = new Map(), notices = [], old = 'a'.repeat(22), next = 'b'.repeat(22);
  const advance = async ms => {
    now += ms;
    for (const [id, timer] of timers) {
      if (timer.at > now) continue;
      timers.delete(id);
      await timer.callback();
    }
  };
  const frame = { dataset: {}, addEventListener() {},
    contentWindow: { location: { replace: url => { swapped = url; } } } };
  const document = { visibilityState: 'visible', querySelector: sel => sel === 'main iframe' ? frame : null,
    addEventListener: (event, callback) => { assert.equal(event, 'visibilitychange'); onVisibility = callback; } };
  const sheet = { dataset: { kind: 'html', version: old } };
  const c = {
    document, sheet, workspaceMarker: null, artifact: 'fixture', banner: { hidden: false }, sending: false,
    S: { comments: [] },
    reviewCount: () => drafts, fields: { general: { value: '' }, finalNote: { value: '' }, reply: { value: '' } },
    location: { pathname: '/a/fixture' }, Date: { now: () => now, parse: Date.parse },
    $: () => null, toast: text => notices.push(text), load() {},
    setTimeout: (callback, delay) => { timers.set(++serial, { at: now + delay, callback }); return serial; },
    clearTimeout: id => timers.delete(id),
    fetch: async (_, init) => {
      assert.equal(init.cache, 'no-store');
      assert(init.signal instanceof AbortSignal);
      if (++calls === 1) throw TypeError('connection reset');
      if (calls === 2) return { ok: false, status: 503, headers: new Headers({ 'Retry-After': '5' }) };
      return { ok: true, status: 200, text: async () => '' };
    },
    DOMParser: class { parseFromString() { return { querySelector: () => null,
      getElementById: () => ({ hasAttribute: () => false, dataset: { kind: 'html', version: next } }) }; } },
  };
  refreshAction(c);

  await c.showNewFile();
  assert.equal(calls, 1);
  await c.showNewFile();
  await advance(999);
  assert.equal(calls, 1);
  await advance(1);
  assert.equal(calls, 2);
  assert.equal(sheet.dataset.version, old);
  assert.equal(c.banner.hidden, false);
  assert.equal(swapped, null);
  assert.deepEqual(notices, []);
  await advance(4999);
  assert.equal(calls, 2);
  document.visibilityState = 'hidden';
  onVisibility();
  await advance(1);
  assert.equal(calls, 2);
  drafts = 1;
  document.activeElement = c.fields.general;
  document.visibilityState = 'visible';
  onVisibility();
  await advance(0);
  assert.equal(calls, 2);
  document.activeElement = null;
  await advance(3000);
  assert.equal(calls, 3);
  assert.equal(swapped, `/a/fixture/versions/${next}/raw`);
  assert.equal(sheet.dataset.version, next);
  assert.equal(c.banner.hidden, true);
  assert.deepEqual(notices, []);
  assert.equal(timers.size, 0);
});

test('Show aborts a stalled viewer request and schedules a retry', async () => {
  const timers = new Map(), notices = [];
  let calls = 0, serial = 0;
  const c = {
    document: { visibilityState: 'visible', querySelector: () => null },
    location: { pathname: '/a/fixture' }, $: () => null, toast: text => notices.push(text),
    setTimeout: (callback, delay) => { timers.set(++serial, {callback, delay}); return serial; },
    clearTimeout: id => timers.delete(id),
    fetch: async (_, { signal }) => {
      calls++;
      await new Promise((_, reject) => {
        signal.addEventListener('abort', () => reject(signal.reason), {once:true});
      });
    },
  };
  refreshAction(c);
  const pending = c.showNewFile();
  await c.showNewFile();
  assert.equal(calls, 1);
  assert.equal(timers.size, 1);
  const [timeout] = timers.values();
  assert.equal(timeout.delay, 8000);
  timeout.callback();
  await pending;
  assert.deepEqual(notices, []);
  assert.equal(timers.size, 1);
  assert([...timers.values()][0].delay <= 1000);
});

test('Show loads the page again when the file came back from the archive', async () => {
  const next = 'b'.repeat(22), done = [];
  const c = { sheet: { dataset: { kind: 'html', version: 'a'.repeat(22) } }, archived: true, workspaceMarker: null,
    artifact: 'fixture', S: {}, fields: { compose: {}, reply: { value: '' }, general: {}, finalNote: {} },
    document: { querySelector: () => ({}) }, $: () => null, toast: text => done.push(text),
    location: { pathname: '/a/fixture', reload: () => done.push('reload') },
    fetch: async () => ({ ok: true, status: 200, text: async () => '' }),
    DOMParser: class { parseFromString() { return { querySelector: () => null,
      getElementById: () => ({ hasAttribute: () => false, dataset: { kind: 'html', version: next } }) }; } } };
  refreshAction(c);
  await c.showNewFile();
  assert.deepEqual(done, ['reload']);
});

test('Show adopts the new Drive revision and download while retaining draft text', async () => {
  const old = 'a'.repeat(22), next = 'b'.repeat(22), calls = [];
  let loaded;
  const frame = { dataset: {}, contentWindow: { location: { replace: url => calls.push(url) } },
    addEventListener: (type, callback, options) => { assert.equal(type, 'load'); assert(options.once); loaded = callback; } };
  const download = { href: `/a/fixture/versions/${old}/download` };
  const versions = { href: `/a/fixture/versions/${old}` };
  const sheet = { dataset: { workspaceMarker: 'session', kind: 'html', version: old } };
  const fresh = { querySelector: () => null,
    getElementById: id => id === 'comments' ? { hasAttribute: () => false, dataset: { ...sheet.dataset, version: next } } : null };
  const c = { sheet, workspaceMarker: 'session', artifact: 'fixture', showing: false, sending: false,
    pinVersion: old, S: { comments: [{ pin_history: { origin: 1, extra: 2 } }] },
    reviewCount: () => 1, fields: { general: { value: 'Unsubmitted review' }, finalNote: { value: '' }, reply: { value: '' } },
    banner: { hidden: true }, fileAt: null, placeBanner() {}, toast: message => calls.push(message),
    location: { pathname: '/a/fixture' }, load() {}, $: id => id === 'share-download' ? download : null,
    document: { querySelector: sel => ({ 'main iframe': frame, '[data-versions-link]': versions })[sel] || null },
    fetch: async () => ({ ok: true, text: async () => 'fresh' }),
    DOMParser: class { parseFromString() { return fresh; } } };
  refreshAction(c);
  c.noteFile('same-second', next);
  assert.equal(c.banner.hidden, false); // the first poll already detects a newer ID
  await c.showNewFile();
  assert.equal(c.fields.general.value, 'Unsubmitted review');
  assert.deepEqual(calls, [`/a/fixture/versions/${next}/raw`]);
  assert.equal(sheet.dataset.version, next);
  assert.equal(frame.dataset.reviewRaw, `/a/fixture/versions/${next}/raw`);
  assert.equal(download.href, `/a/fixture/versions/${next}/download`);
  assert.equal(versions.href, `/a/fixture/versions/${next}`);
  assert.equal(c.pinVersion, null);
  assert.equal(c.S.comments[0].pin_history, undefined);
  loaded();
  assert.equal(c.pinVersion, next);
  assert.equal(c.banner.hidden, true);
});

test('Finish review reuses its own submission ID, preserves the regular note and does not assign edits', async () => {
  const requests = [], messages = [], version = 'v'.repeat(22);
  const c = { S: { loaded: true, view: 'close', reviewState: 'closable', toAgent: true, comments: [], drafts: [],
    submissions: { finish: { id: 'ordinary' } } }, reviewFrom: null,
    sheet: { dataset: { version } }, fields: { general: { value: 'separate' }, finalNote: { value: 'final' } },
    crypto: { getRandomValues: bytes => bytes.fill(5) }, btoa: str => Buffer.from(str, 'binary').toString('base64'),
    sending: false, deciding: false, name: 'Alice', finishButton: null, changed() {}, render() {}, load() {},
    reviewCount: () => 0, flushDeletes: async () => true, liveDrafts: () => [], errorCopy: (_, message) => message,
    call: async (method, url, payload) => {
      assert.equal(method, 'POST'); assert.equal(url, '/review');
      requests.push(JSON.parse(JSON.stringify(payload)));
      if (requests.length === 1) throw Error('connection interrupted');
      return [];
    }, toast: notice => messages.push(notice), nameRefused: () => false };
  vm.createContext(c);
  vm.runInContext(source.slice(source.indexOf('  function newRandomId()'), source.indexOf('  const NAME_KEY')), c);
  reviewAction(c);
  await c.finish(true);
  assert.equal(c.S.reviewState, 'closable');
  assert.equal(c.fields.finalNote.value, 'final');
  await c.finish(true);
  assert.equal(c.S.reviewState, 'pending');
  assert.equal(messages.at(-1), 'Review closed');
  assert.deepEqual(requests[0], requests[1]);
  assert.deepEqual(Object.keys(requests[0]).sort(), ['author', 'submission', 'text', 'undo']);
  assert.equal(requests[0].undo, true);
  assert.equal(requests[0].text, 'final');
  assert.equal(c.fields.finalNote.value, '');
  assert.equal(c.fields.general.value, 'separate');
  assert.equal(c.S.submissions.finish.id, 'ordinary');
  assert.deepEqual(requests[0].submission, { id: requests[0].submission.id, version, close: true });
  assert.match(requests[0].submission.id, /^[A-Za-z0-9_-]{22}$/);
});

// The real toast with a fake DOM: what a load's notices do to other messages.
function toastSection() {
  const part = (a, b) => source.slice(source.indexOf(a), source.indexOf(b, source.indexOf(a)));
  const classes = (...on) => { const set = new Set(on); return {
    add: (...c) => c.forEach((x) => set.add(x)), remove: (...c) => c.forEach((x) => set.delete(x)),
    toggle: (c, v) => (v ? set.add(c) : set.delete(c)), contains: (c) => set.has(c) }; };
  const handlers = {};
  const node = () => ({ classList: classes(), dataset: {}, style: {}, hidden: true, textContent: '',
    addEventListener: (type, fn) => { handlers[type] = fn; } });
  const c = { toastBox: node(), toastText: node(), toastUndo: node(), sessionLink: node(),
    document: { addEventListener() {} }, desk: { matches: true }, sessionChanged: false, UNDO_MS: 5000,
    loads: [], load: (opts) => c.loads.push(opts) };
  clocked(c);
  vm.createContext(c);
  vm.runInContext(part('  let undoAction = null;', '  const FOLDED'), c);
  c.press = () => handlers.click();
  return c;
}

test('a load notice never covers another message, and Retry hands Undo back', () => {
  const c = toastSection();
  c.toast('Review closed', { undo: () => {} });
  c.loadNotice('waiting');
  assert.equal(c.toastText.textContent, 'Review closed'); assert.equal(c.toastUndo.textContent, 'Undo');
  c.loadNotice('slow'); // waits for the Undo to go
  assert.equal(c.toastText.textContent, 'Review closed');
  c.hideToast();
  assert.equal(c.toastText.textContent, 'Comments are taking a while to load.');
  assert.equal(c.toastUndo.textContent, 'Retry'); assert.equal(c.toastUndo.hidden, false);
  c.press();
  assert.equal(JSON.stringify(c.loads), '[{"shown":true}]');
  assert.equal(c.toastBox.classList.contains('on'), false);
  c.toast('Draft deleted', { undo: () => {} });
  assert.equal(c.toastUndo.textContent, 'Undo');
  c.loadNotice(null); // not its message
  assert.equal(c.toastBox.classList.contains('on'), true);
});

test('the spinner is the load notice’s own and goes with it', () => {
  const c = toastSection();
  c.loadNotice('waiting');
  assert.equal(c.toastText.textContent, 'Loading comments…');
  assert.equal(c.toastBox.classList.contains('waiting'), true); assert.equal(c.toastUndo.hidden, true);
  c.loadNotice(null);
  assert.equal(c.toastBox.classList.contains('on'), false); assert.equal(c.toastBox.classList.contains('waiting'), false);
  c.loadNotice('slow'); c.loadNotice('slow');
  assert.equal(c.toastUndo.textContent, 'Retry');
  c.toast('Saved');
  assert.equal(c.toastBox.classList.contains('waiting'), false); assert.equal(c.toastUndo.hidden, true);
});

test('a hung load overtaken by a change still offers Retry', async () => {
  let answer;
  const { c, states } = loading((url) => url.endsWith('/comments')
    ? new Promise((resolve) => { answer = () => resolve(fine(url)); }) : fine(url));
  const done = c.load(); await c.advance(1500);
  c.generation++; // a change with no load of its own
  await c.advance(9000);
  assert.deepEqual(states, ['waiting', 'slow']);
  answer(); await c.advance(10); await done;
  assert.deepEqual(states, ['waiting', 'slow', null]);
});

test('a reload of shown comments waits without a spinner, a Retry with one', async () => {
  const { c, states } = loading(async () => { throw new Error('offline'); });
  c.S.loaded = true;
  const quiet = c.load(); await c.advance(60000); await quiet;
  assert.deepEqual(states, ['slow']);
  const again = c.load({ shown: true }); await c.advance(60000); await again;
  assert.deepEqual(states, ['slow', 'waiting', 'slow']);
});

test('Undo under a waiting Retry runs first, then Retry shows', () => {
  const c = toastSection();
  let undone = 0;
  c.toast('Draft deleted', { undo: () => { undone++; } });
  c.loadNotice('slow');
  c.press();
  assert.equal(undone, 1);
  assert.equal(c.toastText.textContent, 'Comments are taking a while to load.');
});

test('a new load drops an older load’s waiting Retry', async () => {
  const { c, states } = loading(async () => { throw new Error('offline'); });
  c.slowWaiting = true;
  const done = c.load(); await c.advance(0);
  assert.equal(c.slowWaiting, false);
  await c.advance(60000); await done;
});

test('a poll that gets an answer loads the comments a load gave up on', async () => {
  const part = (a, b) => source.slice(source.indexOf(a), source.indexOf(b, source.indexOf(a)));
  let loads = 0, renders = 0;
  const c = { document: { visibilityState: 'visible', activeElement: null }, S: { loaded: false, comments: [] },
    pollStopped: false, sending: false, fields: {}, generation: 0, pollSeq: 0,
    loadBusy: false, slowWaiting: false, toastBox: { dataset: { owner: 'load' } },
    fetchComments: async () => ({ comments: [{ n: 1 }], reviewState: null }), applyReviewState: () => false,
    load: () => { loads++; }, render: () => { renders++; }, historyOpen: () => false };
  vm.createContext(c);
  vm.runInContext(part('  async function poll()', '  setInterval(poll'), c);
  await c.poll();
  assert.equal(loads, 1); assert.equal(renders, 0);
  c.toastBox.dataset.owner = ''; c.loadBusy = false;
  await c.poll();
  assert.equal(loads, 1); assert.equal(renders, 1);
});
