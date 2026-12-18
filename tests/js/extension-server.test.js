// What the extension's popup and series tab load, send and say (extension/server.js), against a stub
// server. The pages themselves are checked in tests/browser/extension-popup.cjs and extension-series.cjs.
const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');

const source = fs.readFileSync(path.join(__dirname, '../../extension/server.js'), 'utf8');

// `answers`: path -> [status, body], or a function that gives it or throws. The requests made are kept in `sent`.
function load(answers = {}, saved = {}) {
  const sent = [];
  const c = {
    FormData, URLSearchParams, Object, Math,
    chrome: { storage: { local: { get: async () => saved } } },
    fetch: async (url, init) => {
      const at = new URL(url).pathname, answer = answers[at];
      sent.push({ at, ...init });
      const [status, body] = typeof answer === 'function' ? await answer(init) : answer;
      return { ok: status < 400, status, json: async () => { if (body === undefined) throw new Error('no JSON'); return body; } };
    },
  };
  vm.createContext(c);
  vm.runInContext(source, c);
  return { Server: c.Server, sent };
}
const state = (more = {}) => ({ server: 'https://art.example.org', key: 'k', agent: 'laptop', projects: [], project: '', ...more });
const OWN = { id: 'own', title: 'Launch' }, PEERS = { id: 'peers', title: 'Launch', agent: 'pc' };

test('another agent\'s project names its owner, and its file is that agent\'s', () => {
  const { Server } = load();
  assert.deepEqual([OWN, PEERS].map(p => Server.projectName(state(), p)), ['Launch', 'Launch · pc']);
  const S = state({ projects: [OWN, PEERS], ttl: 172800 });
  assert.deepEqual(['own', 'peers', ''].map(project => Server.published({ ...S, project })),
    ['laptop · Launch', 'pc · Launch', 'laptop · No project, kept 48 hours']);
});

test('a lifetime is never said longer than it is', () => {
  const { Server } = load();
  assert.deepEqual([3600, 5400, 7199, 172800, undefined].map(Server.kept),
    ['1 hour', '1 hour', '1 hour', '48 hours', 'for a limited time']);
});

test('the chosen agent\'s projects, last choice and limits are read as that agent', async () => {
  const answers = { '/api/v1/projects': [200, [OWN, PEERS]], '/api/v1/me': [200, { limits: { max_file_bytes: 10, ttl_seconds: 3600 } }] };
  const { Server, sent } = load(answers, { last: { laptop: 'peers' } });
  const S = state();
  await Server.loadAgent(S);
  assert.deepEqual([S.projects, S.project, S.limit, S.ttl], [[OWN, PEERS], 'peers', 10, 3600]);
  assert.deepEqual(sent.map(r => r.headers['X-Artifacts-Agent']), ['laptop', 'laptop']);

  // A refused answer leaves no project chosen and nothing of the agent before.
  const refused = load({ '/api/v1/projects': [403, {}], '/api/v1/me': [403, {}] }, { last: { laptop: 'peers' } });
  await refused.Server.loadAgent(S);
  assert.deepEqual([[...S.projects], S.project, S.limit, S.ttl], [[], '', 0, undefined]);
});

test('a failed or late answer leaves no other agent\'s projects in the form', async () => {
  const offline = () => { throw new TypeError('Failed to fetch'); };
  const before = { projects: [OWN, PEERS], project: 'own', limit: 10, ttl: 3600 };
  // The limits alone can be missing: the projects are there.
  const noLimits = state(before);
  await load({ '/api/v1/projects': [200, [PEERS]], '/api/v1/me': offline }).Server.loadAgent(noLimits);
  assert.deepEqual([noLimits.projects, noLimits.project, noLimits.limit, noLimits.ttl], [[PEERS], '', 0, undefined]);
  const none = state(before);
  await assert.rejects(load({ '/api/v1/projects': offline, '/api/v1/me': offline }).Server.loadAgent(none), { message: 'Failed to fetch' });
  assert.deepEqual([[...none.projects], none.project, none.limit, none.loading], [[], '', 0, false]);
  // pc is chosen, then laptop again before pc's answer.
  let late;
  const answers = { '/api/v1/me': [200, {}], '/api/v1/projects': ({ headers }) => headers['X-Artifacts-Agent'] === 'laptop' ? [200, [OWN, PEERS]]
    : new Promise(done => { late = () => done([200, [{ id: 'own', title: 'Launch', agent: 'laptop' }, { id: 'peers', title: 'Launch' }]]); }) };
  const { Server } = load(answers), S = state({ agent: 'pc' });
  const first = Server.loadAgent(S);
  assert.equal(S.loading, true, 'nothing is published until the projects are here');
  S.agent = 'laptop';
  await Server.loadAgent(S);
  assert.equal(S.loading, false);
  late(); await first;
  assert.deepEqual(S.projects, [OWN, PEERS]);
  // The same with a failure that comes late.
  S.agent = 'pc'; answers['/api/v1/projects'] = offline;
  const failed = Server.loadAgent(S);
  S.agent = 'laptop';
  await failed;
  assert.deepEqual(S.projects, [OWN, PEERS]);
});

test('an upload goes as the chosen agent, into the chosen project, with its own key', async () => {
  const { Server, sent } = load({ '/api/v1/artifacts': [201, { url: 'https://art.example.org/a/1' }] });
  const file = { file: new Blob(['x']), name: 'a.png', title: 'A', key: 'once' };
  assert.equal(await Server.upload(state({ project: 'peers' }), file), 'https://art.example.org/a/1');
  await Server.upload(state(), file);
  assert.deepEqual([sent[0].headers['X-Artifacts-Agent'], sent[0].headers['Idempotency-Key']], ['laptop', 'once']);
  assert.deepEqual([sent[0].body.get('file').name, await sent[0].body.get('file').text()], ['a.png', 'x']);
  assert.deepEqual(sent.map(r => [r.body.get('project'), r.body.get('name'), r.body.get('title')]), [['peers', 'a.png', 'A'], [null, 'a.png', 'A']]);
});

test('a person with a folder of their own sees where a file goes, the account\'s default first', async () => {
  const projects = [{ ...OWN, place: 'shared' }, { ...PEERS, place: 'own' }];
  const open = async (places, last) => {
    const { Server } = load({ '/api/v1/projects': [200, projects], '/api/v1/me': [200, { limits: { ttl_seconds: null }, places }] }, { last: { laptop: last } });
    const S = state();
    await Server.loadAgent(S);
    return [S.project, Array.from(Server.choices(S), ([, text]) => text), Server.note(S), S, Server];
  };
  const kept = 'Without a project the file is kept until deleted.', own = 'No project · my folder', shared = 'No project · shared folder';
  const folder = { own_folder_url: 'https://drive.example/f' }, rest = ['Launch', 'Launch · pc · my folder'];
  for (const places of [undefined, { default: 'shared', own_folder_url: null }]) { // an older server; no own folder
    assert.deepEqual((await open(places)).slice(0, 3), ['', ['Launch', 'Launch · pc', 'No project'], kept]);
  }
  assert.deepEqual((await open({ ...folder, default: 'own' })).slice(0, 3), ['@own', [own, shared, ...rest], kept + ' You set who can open it in Google Drive.']);
  assert.deepEqual((await open({ ...folder, default: 'shared' }, '@own')).slice(0, 3), ['@shared', [shared, own, ...rest], kept]);
  assert.deepEqual((await open({ ...folder, default: 'ask' }, 'peers')).slice(0, 3), ['peers', [own, shared, ...rest], '']);
  const [project, choices, note, S, Server] = await open({ ...folder, default: 'ask' });
  assert.deepEqual([project, choices[0], note], ['@ask', 'Choose a project or a folder', 'Your account asks each time where to save a file.']);
  assert.deepEqual(['@own', '@shared', 'peers'].map(project => Server.published({ ...S, project })),
    [`laptop · ${own}, kept until deleted`, `laptop · ${shared}, kept until deleted`, 'pc · Launch']);
});

test('the chosen folder is sent, and one that is gone is never replaced without a word', async () => {
  const file = { file: new Blob(['x']), name: 'a.png', title: 'A', key: 'once' };
  const { Server, sent } = load({ '/api/v1/artifacts': [201, { url: 'u' }] });
  for (const project of ['@own', '@shared', 'peers']) await Server.upload(state({ project }), file);
  assert.deepEqual(sent.map(r => [r.body.get('place'), r.body.get('project')]), [['own', null], ['shared', null], [null, 'peers']]);

  const refused = async (error, places) => {
    const { Server } = load({ '/api/v1/artifacts': [409, { error }], '/api/v1/projects': [200, [OWN]], '/api/v1/me': [200, { places }] }, { last: { laptop: 'own' } });
    const S = state({ project: '@own', places: { default: 'own', own_folder_url: 'f' } });
    const e = await Server.upload(S, file).catch(e => e);
    return [S.project, ...Server.failure(S, e, 'screenshot')];
  };
  assert.deepEqual(await refused('no_own_folder', { default: 'shared', own_folder_url: null }), ['', false,
    'Could not publish the screenshot. Your own folder is no longer used. Without a project the file now goes to the shared folder.']);
  assert.deepEqual(await refused('place_required', { default: 'ask', own_folder_url: 'f' }), ['@ask', false, 'Could not publish the screenshot. Choose where to save it.']);
});

test('a failure says what to do next, and offers Retry only where it can help', async () => {
  const said = async (status, body, S = state({ projects: [OWN, PEERS], project: 'peers' }), what = 'screenshot') => {
    const { Server } = load({ '/api/v1/artifacts': [status, body] });
    try { await Server.upload(S, { file: new Blob(['x']), name: 'a', title: 'A', key: 'k' }); } catch (e) { return [...Server.failure(S, e, what)]; }
    return null;
  };
  const could = 'Could not publish the screenshot. ', full = who => [false, `${could}The space of ${who} is full: delete some of its files and try again.`];
  assert.deepEqual(await said(507, { error: 'quota_exceeded', agent: 'nas' }), full('nas'), 'the server names the agent');
  assert.deepEqual(await said(507, { error: 'quota_exceeded' }), full('pc'), 'a server before 0.12.0 does not name the agent');
  assert.deepEqual(await said(507, { error: 'quota_exceeded' }, state()), full('laptop'));
  assert.deepEqual(await said(507, { error: 'storage_full' }), [false, could + 'The server is out of space. Ask its administrator.']);
  assert.deepEqual(await said(413, {}), [false, 'The screenshot is over the server\'s limit for one file.']);
  assert.deepEqual(await said(413, {}, state(), 'series'), [false, 'The series is over the server\'s limit for one file. Remove frames and try again.']);
  assert.deepEqual(await said(403, {}), [false, could + 'This agent cannot publish now. Choose another agent.']);
  assert.deepEqual(await said(404, {}), [false, could + 'The project is no longer available. Choose another project.']);
  assert.deepEqual(await said(409, { error: 'archived' }), await said(404, {}), 'put in the archive after the window opened');
  assert.deepEqual(await said(400, {}), [false, could + 'Try again.']);
  assert.deepEqual(await said(429, {}), [true, could + 'Wait a minute and try again.']);
  for (const [status, body] of [[502, undefined], [408, {}], [409, { error: 'idempotency_in_progress' }]]) {
    assert.deepEqual(await said(status, body), [true, could + 'Check the connection and try again.'], String(status));
  }
  const { Server } = load();
  assert.deepEqual([...Server.failure(state(), new TypeError('Failed to fetch'), 'screenshot')], [true, could + 'Check the connection and try again.']);
  assert.deepEqual([...Server.failure(state(), new Error('busy'), 'series')], [true, 'Could not publish the series. Try again.']);
});

test('without a lifetime on the server a file is kept until deleted', async () => {
  const { Server } = load({ '/api/v1/projects': [200, []], '/api/v1/me': [200, { limits: { max_file_bytes: 10, ttl_seconds: null } }] });
  const S = state();
  await Server.loadAgent(S);
  assert.equal(Server.published(S), 'laptop · No project, kept until deleted');
});
