// Signs in: the popup closes when the sign-in window opens, so this page finishes the job.
// OAuth with PKCE (S256), the same exchange as artifacts_cli.py login; the account key is kept
// in storage.local and never shown to pages. It also takes the frames of a series: the shortcut,
// the page's context menu and the popup's Add frame and In 3 s.
if (typeof importScripts === "function") importScripts("series.js"); // Chrome's worker; Firefox lists it in the manifest
const api = globalThis.browser ?? chrome;
const b64url = bytes => btoa(String.fromCharCode(...bytes)).replace(/\+/g, "-").replace(/\//g, "_").replace(/=+$/, "");
const random = n => b64url(crypto.getRandomValues(new Uint8Array(n)));
const BLUE = "#0a64d8", RED = "#cf291d"; // --blue and --red of the light theme

async function connect(server) {
  const redirect = api.identity.getRedirectURL();
  const verifier = random(48), state = random(16);
  const challenge = b64url(new Uint8Array(await crypto.subtle.digest("SHA-256", new TextEncoder().encode(verifier))));
  const url = new URL("/oauth/authorize", server);
  url.search = new URLSearchParams({ response_type: "code", client_id: "artifacts-extension", redirect_uri: redirect,
    state, code_challenge: challenge, code_challenge_method: "S256" });
  const back = new URL(await api.identity.launchWebAuthFlow({ url: url.href, interactive: true }));
  if (back.searchParams.get("state") !== state || !back.searchParams.get("code")) throw new Error("denied");
  const res = await fetch(new URL("/oauth/token", server), { method: "POST", body: new URLSearchParams({
    grant_type: "authorization_code", code: back.searchParams.get("code"), redirect_uri: redirect,
    client_id: "artifacts-extension", code_verifier: verifier }) });
  const token = await res.json();
  if (!res.ok || !token.account_key) throw new Error("no key");
  await api.storage.local.set({ server, key: token.access_token, refresh: token.refresh_token });
}

const pause = ms => new Promise(done => setTimeout(done, ms));
const count = async () => (await api.storage.local.get("series")).series?.count ?? 0;

// The visible area of the tab, added as the next frame. The shortcut, the menu and the popup's click
// give the extension activeTab for that page. The badge blinks; "!" in red when nothing was added.
async function addFrame(tab, given) { // given: the popup's preview of that visible area
  let frame = null, why = "capture";
  try {
    if ((await count()) >= Series.MAX_FRAMES) why = "full";
    else {
      const shot = given?.startsWith("data:image/png;base64,") ? given : await api.tabs.captureVisibleTab(tab.windowId, { format: "png" });
      frame = await Series.add({ image: await (await fetch(shot)).blob(), title: tab.title, url: tab.url });
      if (!frame) why = "full";
    }
  } catch (e) { console.error(e); }
  if (frame) {
    await Series.badge(await count(), BLUE);
    await pause(400);
    await Series.badge(await count());
    return { ok: true };
  }
  await Series.badge(0, RED);
  await api.action.setBadgeText({ text: "!" });
  await pause(1500);
  await Series.badge(await count());
  return { ok: false, why };
}

// The badge counts 3-2-1 in blue, then the frame is taken: a menu opened meanwhile is in it.
let countdown = null;
async function addLater(tab) {
  if (countdown) return { ok: false, why: "busy" };
  countdown = tab.id;
  try {
    for (const n of [3, 2, 1]) {
      await api.action.setBadgeBackgroundColor({ color: BLUE });
      await api.action.setBadgeText({ text: String(n) });
      await pause(1000);
    }
    const [now] = await api.tabs.query({ active: true, windowId: tab.windowId });
    return await addFrame(now ?? tab);
  } finally { countdown = null; }
}

async function openSeries() {
  const url = api.runtime.getURL("series.html");
  const [open] = await api.tabs.query({ url });
  if (open) {
    await api.tabs.update(open.id, { active: true });
    await api.windows.update(open.windowId, { focused: true });
  } else await api.tabs.create({ url });
}

// The page's context menu, made again on install, update and start: Firefox keeps an event page's
// menus only while it runs. More than one item: the browser puts them under Agent Artifacts.
async function menus() {
  await new Promise(done => { // Chrome takes a callback, Firefox's browser.* only gives a promise
    try { const r = api.contextMenus.removeAll(done); r?.then?.(done, done); } catch { api.contextMenus.removeAll().then(done, done); }
  });
  for (const [id, title] of [["add", "Add to series"], ["add-later", "Add to series in 3 s"], ["open", "Open series"]]) {
    api.contextMenus.create({ id, title, contexts: ["all"] }, () => void api.runtime.lastError);
  }
}
api.runtime.onInstalled.addListener(menus);
api.runtime.onStartup?.addListener(async () => { await menus(); await Series.badge(await count()); });

api.contextMenus.onClicked.addListener((info, tab) => {
  if (info.menuItemId === "add") addFrame(tab);
  else if (info.menuItemId === "add-later") addLater(tab);
  else if (info.menuItemId === "open") openSeries();
});
api.commands.onCommand.addListener(async (command, tab) => {
  if (command !== "add-frame") return;
  tab ??= (await api.tabs.query({ active: true, currentWindow: true }))[0];
  if (tab) addFrame(tab);
});

api.runtime.onMessage.addListener((msg, sender, reply) => {
  const run = {
    connect: () => connect(msg.server).then(() => ({ ok: true })),
    add: () => addFrame(msg.tab, msg.shot),
    "add-later": () => addLater(msg.tab),
    "open-series": () => openSeries().then(() => ({ ok: true })),
  }[msg.type];
  if (!run || sender.id !== api.runtime.id) return false;
  run().then(reply, e => reply({ ok: false, error: String(e.message || e) }));
  return true;
});
