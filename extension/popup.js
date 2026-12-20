// The popup: one state object, one render, events by delegation. Markup and copy follow the
// accepted wireframes and the product's site.css classes.
const api = globalThis.browser ?? chrome;
const store = api.storage.local;
const PRESET_SERVER = ""; // build.py --server puts a server here: the field shows it until one is saved
const FULL = !!api.runtime.getBrowserInfo; // Firefox only: Chrome has no whole-page capture without debugging access
// sent: the Idempotency-Key and file name of the upload in flight, kept for Retry, dropped when a choice changes.
const S = { view: "loading", mode: "visible", agents: [], projects: [], sent: null, busy: false, frames: [] };
const app = document.getElementById("app");
const esc = s => String(s).replace(/[&<>"]/g, c => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" }[c]));
// Markup as nodes. Scripts in it never run, and text from outside goes through esc().
const nodes = html => new DOMParser().parseFromString(html, "text/html").body.childNodes;
const host = u => { try { return new URL(u).host; } catch { return ""; } };
const frames = n => `${n} ${n === 1 ? "frame" : "frames"}`;
const ICON = {
  settings: '<svg class="icon" viewBox="0 0 24 24" aria-hidden="true"><path d="M4 7h9M17 7h3M4 17h3M11 17h9"/><circle cx="15" cy="7" r="2"/><circle cx="9" cy="17" r="2"/></svg>',
  open: '<svg class="icon" viewBox="0 0 24 24" aria-hidden="true"><path d="M14 5h5v5M19 5l-8 8M17 14v4a1 1 0 0 1-1 1H6a1 1 0 0 1-1-1V8a1 1 0 0 1 1-1h4"/></svg>',
};
const note = (id, text) => text ? `<p id="${id}" class="field-note" role="status">${esc(text)}</p>` : "";
const serverField = (id, cap = "") => `<label for="${id}">Server</label>
  <input id="${id}" type="text" value="${esc(S.draft ?? S.server ?? "")}" placeholder="art.example.org" autocomplete="off" spellcheck="false"
  ${S.note ? `aria-invalid="true" aria-describedby="${id}-note"` : ""}>${note(id + "-note", S.note)}${cap}`;

const VIEWS = {
  first: () => `<h1>Connect to a server</h1><p>Enter the server that has your account.</p>
    <form class="account-form" data-form="connect" novalidate>${serverField("server")}<button type="submit" class="btn pri">Connect</button></form>`,
  connecting: () => `<h1>Connecting…</h1><p role="status">Continue in the window that opened.</p>
    <div class="acts"><button type="button" class="btn" data-go="first">Cancel</button></div>`,
  none: () => `<h1>This server has no accounts</h1><p>The extension needs a server with accounts. Check the server or try another one.</p>
    <div class="acts"><button type="button" class="btn pri" data-go="first">Change server</button></div>`,
  revoked: () => `<h1>Connect again</h1><p>Access for this extension was revoked. Connect again to publish. Your screenshot is kept.</p>
    <div class="acts"><button type="button" class="btn pri" data-act="reconnect">Connect again</button></div>`,
  settings: () => `<h1>Settings</h1>
    <div class="account-access"><ul>
     <li><span class="account-item">Server<span class="st">${esc(host(S.server))}</span></span>${S.editing ? "" : '<button type="button" class="btn" data-act="edit" aria-label="Change server">Change</button>'}</li>
     <li><span class="account-item">Account<span class="st">This account</span></span></li></ul></div>
    ${S.editing ? `<form class="account-form" data-form="server" novalidate>${serverField("server2",
      '<p class="cap">After you change it, the browser asks for access to the new server. Then connect again.</p>')}
      <div class="acts"><button type="button" class="btn" data-act="cancel">Cancel</button><button type="submit" class="btn pri">Save</button></div></form>`
    : `<div class="acts"><button type="button" class="btn" data-act="disconnect" aria-label="Disconnect from ${esc(host(S.server))}">Disconnect</button><button type="button" class="btn pri" data-go="capture">Back</button></div>`}`,
  published: () => `<h1>Published</h1>
    <p class="st" style="margin:0 0 8px">${esc(Server.published(S))}</p>
    <div class="linkrow"><input type="text" id="link" value="${esc(S.link)}" readonly aria-label="Link to the file"></div>
    <div class="acts"><a class="btn pri" href="${esc(S.link)}" target="_blank" rel="noopener">Open ${ICON.open}</a><button type="button" class="btn" data-act="copy">Copy link</button></div>
    <p class="set-note" role="status">${esc(S.copied ?? "")}</p>
    <p class="cap" style="margin:8px 0 0">The agent was not notified. It sees the file in its project.</p>`,
  series() {
    const n = S.frames.length;
    return `<div class="head"><h1>Series · ${frames(n)}</h1><button type="button" class="btn" data-go="settings" aria-label="Settings">${ICON.settings}</button></div>
    <ol class="thumbs" aria-label="Frames">${S.frames.map((f, i) => `<li><img src="${S.urls[i]}" alt="Frame ${i + 1}"><span aria-hidden="true">${i + 1}</span></li>`).join("")}</ol>
    <div class="acts"><button type="button" class="btn" data-act="add">Add frame</button><button type="button" class="btn" data-act="later" aria-label="Add frame in 3 seconds">In 3 s</button></div>
    <button type="button" class="btn pri" data-act="review" style="width:100%;margin-top:16px">Review and publish</button>
    <p class="cap" style="margin:8px 0 0">Kept in this browser until published. ${frames(n)} · ${Series.size(Series.estimate(S.frames))}</p>`;
  },
  capture() {
    const off = S.busy ? "disabled" : "", full = S.mode === "full";
    const cap = FULL ? (api.tabs.captureTab ? "" : "Full page asks once for access to all sites: Firefox captures the whole page only with it.")
      : "Chrome allows Full page only with debugging access, which the extension does not ask for. The visible area is captured.";
    const opts = (items, cur) => items.map(([v, t]) => `<option value="${esc(v)}" ${v === cur ? "selected" : ""}>${esc(t)}</option>`).join("");
    return `<div class="head"><h1>Publish screenshot</h1><button type="button" class="btn" data-go="settings" aria-label="Settings" ${off}>${ICON.settings}</button></div>
    <div class="seg" role="radiogroup" aria-label="Capture">
     <button type="button" class="opt" role="radio" aria-checked="${!full}" tabindex="${full ? -1 : 0}" data-mode="visible" ${off}>Visible area</button>
     <button type="button" class="opt" role="radio" aria-checked="${full}" tabindex="${full ? 0 : -1}" data-mode="full" ${FULL && !S.busy ? "" : "disabled"} ${cap ? 'aria-describedby="full-cap"' : ""}>Full page</button></div>
    ${cap ? `<p id="full-cap" class="cap" style="margin-top:6px">${cap}</p>` : ""}
    <div class="shot"><div class="vp" ${full ? 'tabindex="0" role="group" aria-label="Full page preview, scrollable"' : 'style="overflow:hidden"'}>
     ${S.shot ? `<img src="${S.shot}" alt="Screenshot preview" style="display:block;width:100%">` : ""}</div></div>
    <div class="acts series-start"><button type="button" class="btn" data-act="add" ${off}>Add to series</button></div>
    <form class="account-form" data-form="publish" novalidate>
     <label for="agent">Agent</label><select id="agent" name="agent" ${S.opening ? "disabled" : off}>${opts(S.agents.map(a => [a, a]), S.agent)}</select>
     <label for="project">Project</label><select id="project" name="project" aria-describedby="project-note" ${S.loading ? "disabled" : off}>${opts(Server.choices(S), S.project)}</select>
     <p id="project-note" class="field-note" ${Server.note(S) ? "" : "hidden"}>${esc(Server.note(S))}</p>
     <label for="title">Title</label><input id="title" type="text" name="title" value="${esc(S.title ?? "")}" maxlength="120" autocomplete="off" ${off}>
     ${S.error ? `<p class="pub-error" role="alert">${esc(S.error)}</p>` : ""}
     ${S.failed ? '<button type="button" class="btn pri" data-act="retry" style="width:100%;margin-top:4px">Retry</button>'
       : `<button type="submit" class="btn pri" ${S.busy ? 'aria-busy="true" disabled' : ""} ${S.shot && !S.loading && S.project !== "@ask" ? "" : "disabled"} style="width:100%;margin-top:4px">${S.busy ? "Publishing…" : "Publish"}</button>`}
     ${S.busy ? `<p class="cap" role="status" style="margin:8px 0 0">Publishing to ${esc(host(S.server))} as ${esc(S.agent)}.</p>` : ""}
    </form>`;
  },
};

function render(focus) {
  const el = document.activeElement, keep = el?.id || (el?.dataset?.mode && `[data-mode="${el.dataset.mode}"]`);
  const at = el?.selectionStart, to = el?.selectionEnd;
  app.replaceChildren(...nodes(`<div class="join account-page">${VIEWS[S.view]?.() ?? ""}</div>`));
  const target = focus ? app.querySelector(focus) : keep && app.querySelector(keep[0] === "[" ? keep : "#" + keep);
  if (!target || target.disabled) return;
  target.focus();
  if (at != null && target.id === el.id) target.setSelectionRange?.(at, to); // an answer came while typing
}
function toast(text) {
  app.append(...nodes(`<div class="toast on"><div class="toast-box"><span class="toast-text" role="status">${esc(text)}</span></div></div>`));
  const t = app.lastElementChild;
  setTimeout(() => t.remove(), 2600);
}
const go = (view, focus) => { S.view = view; S.note = ""; S.editing = false; S.draft = undefined; render(focus ?? "input:not([readonly]), .btn.pri"); };

// The server: the account key, refreshed once on a 401 (server.js).
const call = (path, init) => Server.call(S, path, init);

// The server whose account page is open: that page names its own origin in a meta tag. Read on the click on the
// toolbar button (activeTab), only while no server is saved and the build names none, only on https, and taken only
// when the tag names the page's own origin. A tab that is still loading or stuck gives up after half a second.
async function pageServer() {
  try {
    const [tab] = await api.tabs.query({ active: true, currentWindow: true });
    const url = new URL(tab.url);
    if (url.protocol !== "https:") return undefined;
    const read = api.scripting.executeScript({ target: { tabId: tab.id }, injectImmediately: true,
      func: () => document.querySelector('meta[name="agent-artifacts-server"]')?.content ?? "" });
    const [{ result } = {}] = await Promise.race([read, new Promise(done => setTimeout(done, 500, []))]);
    return result && new URL(result).origin === url.origin ? url.origin : undefined;
  } catch { return undefined; }
}

async function shoot() {
  S.shot = undefined; S.error = "";
  try {
    const [tab] = await api.tabs.query({ active: true, currentWindow: true });
    S.title ??= tab.title ?? "";
    const full = S.mode === "full";
    let options = { format: "png" };
    if (full) {
      const [{ result: size }] = await api.scripting.executeScript({ target: { tabId: tab.id },
        func: () => ({ width: document.documentElement.scrollWidth, height: Math.min(document.documentElement.scrollHeight, 16000) }) });
      options.rect = { x: 0, y: 0, ...size };
    }
    S.shot = await (full ? api.tabs.captureTab(tab.id, options) : api.tabs.captureVisibleTab(tab.windowId, options));
  } catch (e) {
    console.error(e);
    S.error = "Could not capture this page. Open a normal web page and try again.";
  }
}

async function openCapture() {
  S.view = "capture"; S.failed = false; S.error = ""; S.opening = S.loading = true;
  render();
  try {
    const res = await call("/api/v1/account/agents");
    if (!res.ok) throw new Error("agents");
    S.agents = (await res.json()).filter(a => a.active).map(a => a.name);
    const last = (await store.get("last")).last ?? {};
    S.agent = S.agents.includes(last.agent) ? last.agent : S.agents[0];
    if (S.agent) await Server.loadAgent(S);
    if (!S.shot) await shoot();
    S.error ||= S.agent ? "" : "No agents are linked to this account yet.";
  } catch (e) {
    if (e.message === "revoked") return go("revoked");
    S.error = "Could not reach the server. Check the connection and try again.";
  }
  S.opening = S.loading = false;
  render();
}

async function connect(server) {
  const origin = new URL(server).origin;
  const granted = api.permissions.request({ origins: [origin + "/*"] }); // first: Firefox wants it inside the click, before any await
  S.server = origin; await store.set({ server: origin });
  if (!await granted) { S.note = "The extension needs access to this server. Allow it and connect again."; S.view = "first"; return render("input"); }
  let status;
  try { status = (await fetch(origin + "/oauth/authorize")).status; } catch { S.note = "Could not reach the server. Check the link and try again."; return render("input"); }
  if (status === 404) return go("none"); // the sign-in routes exist only on a server with accounts
  go("connecting");
  const done = await api.runtime.sendMessage({ type: "connect", server: origin });
  if (S.view !== "connecting") return;
  if (!done?.ok) { S.note = "The extension was not connected. Try again."; return go("first"); }
  Object.assign(S, await store.get(["key", "refresh"]));
  go("settings"); toast("Connected");
}

// "<title> 2026-12-10 14-05.png": the time it was first sent, letters, digits and a few signs kept.
function fileName(title, ext) {
  const when = new Date(), pad = n => String(n).padStart(2, "0");
  const stamp = `${when.getFullYear()}-${pad(when.getMonth() + 1)}-${pad(when.getDate())} ${pad(when.getHours())}-${pad(when.getMinutes())}`;
  return `${title.replace(/[^\p{L}\p{N} ._-]+/gu, " ").trim().slice(0, 100)} ${stamp}.${ext}`;
}

async function publish() {
  if (S.loading || S.project === "@ask") return;
  S.busy = true; S.failed = false; S.error = ""; render();
  try {
    const bytes = await (await fetch(S.shot)).blob();
    S.sent ??= { key: crypto.randomUUID(), name: fileName(S.title || "Screenshot", "png") };
    S.link = await Server.upload(S, { ...S.sent, file: bytes, title: S.title || "Screenshot" });
    const last = (await store.get("last")).last ?? {};
    await store.set({ last: { ...last, agent: S.agent, [S.agent]: S.project } });
    S.copied = ""; S.busy = false; S.sent = null;
    return go("published", ".btn.pri");
  } catch (e) {
    S.busy = false;
    if (e.message === "revoked") return go("revoked");
    [S.failed, S.error] = Server.failure(S, e, "screenshot");
    if (!S.failed) S.sent = null; // nothing was made: the next Publish is a new request
    render(".btn.pri");
  }
}

async function copyLink() {
  try { await navigator.clipboard.writeText(S.link); S.copied = "Link copied."; }
  catch { app.querySelector("#link").select(); S.copied = "Could not copy: select the link above and copy it."; }
  render('[data-act="copy"]');
}

async function disconnect() {
  const { key } = S;
  await store.remove(["key", "refresh"]);
  S.key = S.refresh = undefined;
  go("first"); toast("Disconnected.");
  try { await fetch(S.server + "/oauth/revoke", { method: "POST", body: new URLSearchParams({ token: key }) }); } catch { /* the key stays listed in the account; Disconnect there */ }
}

// The series: frames are taken by the background script, which keeps the activeTab of this click.
async function loadSeries() {
  S.urls?.forEach(u => URL.revokeObjectURL(u));
  S.frames = await Series.frames();
  S.urls = S.frames.map(f => URL.createObjectURL(f.image));
}
async function openMain() {
  await loadSeries();
  if (!S.frames.length) return openCapture();
  S.view = "series"; render();
}
async function addFrame() {
  const [tab] = await api.tabs.query({ active: true, currentWindow: true });
  const shot = S.view === "capture" && S.mode === "visible" ? S.shot : undefined; // the preview is that frame
  const done = await api.runtime.sendMessage({ type: "add", tab, shot });
  if (!done?.ok) return toast(done?.why === "full" ? `A series holds at most ${Series.MAX_FRAMES} frames.`
    : "Could not capture this page. Open a normal web page and try again.");
  await loadSeries();
  if (S.view !== "series") { S.view = "series"; render(".btn.pri"); } else render('[data-act="add"]');
}
async function addLater() {
  const [tab] = await api.tabs.query({ active: true, currentWindow: true });
  api.runtime.sendMessage({ type: "add-later", tab });
  window.close(); // the page is free for a menu or a tooltip; the badge counts 3-2-1
}
async function review() {
  await api.runtime.sendMessage({ type: "open-series" });
  window.close();
}

const ACTIONS = {
  edit: () => { S.editing = true; S.draft = S.server; render("#server2"); },
  cancel: () => { S.editing = false; S.note = ""; render('[data-act="edit"]'); },
  retry: publish, copy: copyLink, disconnect,
  add: addFrame, later: addLater, review,
  reconnect: () => connect(S.server),
};
app.addEventListener("click", async e => {
  const t = e.target.closest("[data-go],[data-act],[data-mode]");
  if (!t || t.disabled) return;
  if (t.dataset.go) { if (t.dataset.go === "capture" && S.view === "settings") return openMain(); go(t.dataset.go); }
  else if (t.dataset.act) ACTIONS[t.dataset.act]();
  else if (t.dataset.mode !== S.mode) {
    // Firefox gives tabs.captureTab only with access to all sites: asked here, inside the click, on first use.
    if (t.dataset.mode === "full" && !api.tabs.captureTab && !await api.permissions.request({ origins: ["<all_urls>"] })) return;
    S.sent = null; S.mode = t.dataset.mode; render(); await shoot(); render();
  }
});
app.addEventListener("change", async e => {
  S.sent = null; // other choices are another upload: a retry keeps the key only while they stay
  if (S.shot && (e.target.id === "agent" || e.target.id === "project")) { S.failed = false; S.error = ""; }
  if (e.target.id === "agent") {
    S.agent = e.target.value;
    const loaded = Server.loadAgent(S);
    render("#agent");
    try { await loaded; } catch (e) {
      if (e.message === "revoked") return go("revoked");
      S.error = "Could not reach the server. Check the connection and try again.";
    }
    render(); // the focus may be in the title by now
  }
  if (e.target.id === "project") { S.project = e.target.value; render("#project"); }
});
app.addEventListener("input", e => {
  if (e.target.id === "title") { S.title = e.target.value; S.sent = null; }
  if (e.target.id.startsWith("server")) S.draft = e.target.value;
});
app.addEventListener("keydown", e => { // arrows move inside the Capture group, as in the product's segmented controls
  const o = e.target.closest?.(".seg .opt");
  if (!o || !/^Arrow/.test(e.key)) return;
  const all = [...o.closest(".seg").querySelectorAll(".opt:not(:disabled)")];
  e.preventDefault(); all[(all.indexOf(o) + (/Right|Down/.test(e.key) ? 1 : all.length - 1)) % all.length].click();
});
app.addEventListener("submit", e => {
  e.preventDefault();
  if (e.target.dataset.form === "publish") return publish();
  const id = e.target.dataset.form === "connect" ? "server" : "server2";
  let value = (e.target.querySelector("#" + id)?.value ?? "").trim(); // what the field shows, typed or not
  if (value && !/^[a-z][a-z0-9+.-]*:\/\//i.test(value)) value = "https://" + value; // an address typed without the scheme
  const allowed = /^https:\/\/[^\s/]+\S*$/i.test(value) || /^http:\/\/(localhost|127\.0\.0\.1)(:\d+)?(\/|$)/i.test(value);
  const name = (() => { try { return new URL(value).hostname; } catch { return ""; } })();
  // A host that both the URL parser and a match pattern take: host:abc or a * in it would stop connect() silently.
  if (!allowed || !/^(\[[0-9a-f:.]+\]|[\w-]+(\.[\w-]+)*)$/.test(name)) {
    S.note = "Enter the server address, like art.example.org."; return render("#" + id);
  }
  if (e.target.dataset.form === "connect") return connect(value);
  if (host(value) === host(S.server)) { S.editing = false; render(); return toast("Saved"); }
  S.key = S.refresh = undefined; store.remove(["key", "refresh"]);
  connect(value);
});

// Frames added meanwhile (the shortcut, the menu, the series tab) show at once.
api.storage.onChanged.addListener(async (changes, area) => {
  if (area !== "local" || !changes.series || S.view !== "series") return;
  await loadSeries();
  if (S.frames.length) render(); else openCapture();
});

(async () => {
  Object.assign(S, await store.get(["server", "key", "refresh"]));
  // A build's server comes first: no page may stand in for the server it was made for.
  if (!S.key && !S.server) S.server = PRESET_SERVER || await pageServer();
  S.key ? openMain() : go("first");
})();
