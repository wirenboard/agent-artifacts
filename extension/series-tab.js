// The series tab: the frames large, in order, each with an optional caption, the page's title and
// address as published, arrows, dragging and ✕; on the right the screenshot popup's fields and
// Publish series. The file is built at the first Publish series and kept with its Idempotency-Key
// (series.js), so Retry sends the same bytes. Publishing removes the frames it sent; frames added
// meanwhile stay, as a new series.
const api = globalThis.browser ?? chrome;
const store = api.storage.local;
const S = { frames: [], urls: new Map(), agents: [], projects: [], busy: false, error: "", failed: false,
  published: null, limit: 0, shortcut: "Alt+Shift+S" };
const $ = id => document.getElementById(id);
const esc = s => String(s).replace(/[&<>"]/g, c => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" }[c]));
const { size } = Series;
const count = n => `${n} ${n === 1 ? "frame" : "frames"}`;
const svg = d => `<svg class="icon" viewBox="0 0 24 24" aria-hidden="true"><path d="${d}"/></svg>`;
const ICON = { down: svg("M5 9l7 7 7-7"), close: svg("m6 6 12 12M18 6 6 18"),
  open: svg("M14 5h5v5M19 5l-8 8M17 14v4a1 1 0 0 1-1 1H6a1 1 0 0 1-1-1V8a1 1 0 0 1 1-1h4") };
const call = (path, init) => Server.call(S, path, init);
const asAgent = () => ({ "X-Artifacts-Agent": S.agent });
const UNDO_MS = 5000;

const estimate = () => Series.estimate(S.frames);
const titleOf = () => (S.title ?? S.frames[0]?.title ?? "").trim() || "Series";

// --- Drawing --------------------------------------------------------------------------------------
function framesView() {
  if (!S.frames.length) {
    return S.published ? "" : `<div class="empty"><h2>No frames yet</h2><p class="cap">Press ${esc(S.shortcut)} on a page, or choose Add to series in the extension's window or the page's menu.</p></div>`;
  }
  const last = S.frames.length;
  return `<ol>${S.frames.map((f, i) => {
    const n = i + 1, off = S.busy ? "disabled" : "";
    const mark = f.press ? `<span class="press" style="left:${f.press.x * 100}%;top:${f.press.y * 100}%"></span>` : "";
    return `<li class="frame" data-id="${f.id}">
     <div class="frame-head"><span class="frame-no" aria-hidden="true">${n}</span>
      <input class="frame-cap" type="text" value="${esc(f.caption)}" maxlength="200" placeholder="Caption (optional)" aria-label="Caption of frame ${n}" autocomplete="off" ${off}>
      <span class="frame-tools"><button type="button" class="btn up" data-act="up" aria-label="Move frame ${n} up" ${n > 1 && !S.busy ? "" : "disabled"}>${ICON.down}</button>
      <button type="button" class="btn" data-act="down" aria-label="Move frame ${n} down" ${n < last && !S.busy ? "" : "disabled"}>${ICON.down}</button>
      <button type="button" class="btn" data-act="remove" aria-label="Remove frame ${n}" ${off}>${ICON.close}</button></span></div>
     <div class="frame-img" draggable="${!S.busy}"><img src="${S.urls.get(f.id)}" alt="Frame ${n}">${mark}</div>
     <p class="frame-where">${[f.title, f.url].filter(Boolean).map(esc).join(" · ")}</p></li>`;
  }).join("")}</ol>
  <p class="cap hint">Drag a frame to reorder. Captions show above each frame on the published page.</p>`;
}

function publishedView() {
  const p = S.published, rest = S.frames.length;
  const left = rest
    ? `The published frames were cleared from this browser; ${count(rest)} added while publishing ${rest === 1 ? "stays" : "stay"} for a new series.`
    : "The series was cleared from this browser: frames you add start a new one.";
  return `<div class="published"><h2>Published</h2>
   <p class="st" style="margin:0 0 8px">${esc(p.where)}</p>
   <div class="linkrow"><input type="text" id="link" value="${esc(p.link)}" readonly aria-label="Link to the series"></div>
   <div class="acts"><a class="btn${rest ? "" : " pri"}" id="open" href="${esc(p.link)}" target="_blank" rel="noopener">Open ${ICON.open}</a><button type="button" class="btn" data-act="copy">Copy link</button></div>
   <p class="set-note" role="status">${esc(S.copied ?? "")}</p>
   <p class="cap" style="margin:8px 0 0">The agent was not notified. It sees the file in its project. ${left}</p></div>`;
}

function sideView() {
  if (S.published) return publishedView() + (S.frames.length ? formView() : "");
  return S.frames.length ? formView() : "";
}

function formView() {
  if (!S.key) {
    return `<div class="connect"><h2>${S.revoked ? "Connect again" : "Connect to publish"}</h2>
     <p>${S.revoked ? "Access for this extension was revoked." : "The extension is not connected to a server yet."}
     Open Agent Artifacts from the browser's toolbar and connect. Your series is kept.</p></div>`;
  }
  const off = S.busy ? "disabled" : "";
  const opts = (items, cur) => items.map(([v, t]) => `<option value="${esc(v)}" ${v === cur ? "selected" : ""}>${esc(t)}</option>`).join("");
  const bytes = estimate(), over = S.limit && bytes > S.limit;
  const sizes = S.limit ? `${count(S.frames.length)} · ${size(bytes)} of ${size(S.limit)}` : `${count(S.frames.length)} · ${size(bytes)}`;
  return `<form class="account-form" data-form="publish" novalidate>
   <label for="title">Title</label><input id="title" type="text" value="${esc(titleOf())}" maxlength="120" autocomplete="off" ${off}>
   <label for="agent">Agent</label><select id="agent" ${off}>${opts(S.agents.map(a => [a, a]), S.agent)}</select>
   <label for="project">Project</label><select id="project" aria-describedby="project-note" ${off}>${opts([...S.projects.map(p => [p.id, Server.projectName(p)]), ["", "No project"]], S.project)}</select>
   ${S.project ? '<p id="project-note" hidden></p>' : '<p id="project-note" class="field-note">Without a project the file is kept ' + Server.kept(S.ttl) + '.</p>'}
   ${S.error ? `<p class="pub-error" role="alert">${esc(S.error)}</p>` : ""}
   ${S.failed ? '<button type="button" class="btn pri" data-act="retry" style="width:100%;margin-top:4px">Retry</button>'
     : `<button type="submit" class="btn pri" ${S.busy ? 'aria-busy="true" disabled' : ""} ${over || !S.agent ? "disabled" : ""} aria-describedby="sizes" style="width:100%;margin-top:4px">${S.busy ? "Publishing…" : "Publish series"}</button>`}
   <p id="sizes" class="cap sizes${over ? " over" : ""}">${over ? `Over the ${size(S.limit)} limit for one file: remove frames to publish. ` : ""}${sizes}</p>
   <button type="button" class="btn clear" data-act="clear" ${off}>Clear series</button></form>`;
}

// Redraws, keeping focus on the same control of the same frame (or its frame's other arrow).
function render(focus) {
  const a = document.activeElement, li = a?.closest?.(".frame");
  const keep = focus ?? (li ? [li.dataset.id, a.dataset.act ?? "cap"] : a?.id ? "#" + a.id : null);
  const at = a?.selectionStart;
  $("meta").textContent = S.frames.length ? `${count(S.frames.length)} · ${size(estimate())} · kept in this browser until published` : "";
  document.querySelector(".series").classList.toggle("done", !!S.published && !S.frames.length);
  $("frames").innerHTML = framesView();
  $("side").innerHTML = sideView();
  let target = null;
  if (Array.isArray(keep)) {
    const row = $("frames").querySelector(`.frame[data-id="${keep[0]}"]`);
    const pick = act => row?.querySelector(act === "cap" ? ".frame-cap" : `[data-act="${act}"]`);
    target = pick(keep[1]);
    if (target?.disabled) target = pick(keep[1] === "up" ? "down" : "up");
  } else if (keep) target = document.querySelector(keep);
  if (target && !target.disabled) {
    target.focus({ preventScroll: true });
    if (at != null && target.setSelectionRange) target.setSelectionRange(at, at);
  }
}

// --- The series -----------------------------------------------------------------------------------
async function loadFrames() {
  S.frames = await Series.frames();
  const ids = new Set(S.frames.map(f => f.id));
  for (const [id, url] of S.urls) if (!ids.has(id)) { URL.revokeObjectURL(url); S.urls.delete(id); }
  for (const f of S.frames) if (!S.urls.has(f.id)) S.urls.set(f.id, URL.createObjectURL(f.image));
  // A frame added after publishing starts a new series: the Published panel gives way to the form.
  if (S.published && S.frames.some(f => !S.published.left.has(f.id))) S.published = null;
}

let undoAction = null, toastTimer = null;
function toast(text, undo = null) {
  clearTimeout(toastTimer);
  $("toast-text").textContent = text;
  $("toast-undo").hidden = !undo;
  undoAction = undo;
  $("toast").classList.add("on");
  toastTimer = setTimeout(hideToast, undo ? UNDO_MS : 2600);
}
// Undo leaving with focus on it hands focus to the page's heading, not to nowhere.
function hideToast() {
  const had = document.activeElement === $("toast-undo");
  clearTimeout(toastTimer); $("toast").classList.remove("on"); undoAction = null; $("toast-undo").hidden = true;
  if (had) document.querySelector(".series-page h1").focus();
}
$("toast-undo").addEventListener("click", () => { const act = undoAction; hideToast(); act?.(); });
const notBack = n => `A series holds at most ${Series.MAX_FRAMES} frames: ${count(n)} not brought back.`;

async function move(id, by) {
  const at = S.frames.findIndex(f => f.id === id);
  await Series.move(id, at + by);
}
// Focus after ✕ goes to the next frame's ✕ (or the previous one's), with none left to Undo; after Clear
// series to Undo; after Undo to what it brought back.
async function remove(id) {
  const n = S.frames.findIndex(f => f.id === id) + 1, row = $("frames").querySelector(`.frame[data-id="${id}"]`);
  const next = (row?.nextElementSibling ?? row?.previousElementSibling)?.querySelector('[data-act="remove"]');
  next?.focus();
  const gone = await Series.remove([id]);
  toast(`Frame ${n} removed`, () => undo(gone, [id, "remove"]));
  if (!next) $("toast-undo").focus();
}
async function clear() {
  const gone = await Series.clear();
  toast(`Series cleared · ${count(gone.length)}`, () => undo(gone, '[data-act="clear"]'));
  $("toast-undo").focus();
}
async function undo(gone, focus) {
  const out = await Series.restore(gone);
  await loadFrames();
  render(focus);
  if (out) toast(notBack(out));
}

// --- The server -----------------------------------------------------------------------------------
// Read again whenever another page connects, disconnects or changes the server: what is saved, not what
// this tab had.
async function loadAccount() {
  const saved = await store.get(["server", "key", "refresh"]);
  Object.assign(S, { server: saved.server, key: saved.key, refresh: saved.refresh, revoked: !saved.key && S.revoked,
    agents: [], agent: undefined, projects: [], limit: 0, error: "", failed: false });
  if (!S.key) return;
  try {
    const res = await call("/api/v1/account/agents");
    if (!res.ok) throw new Error("agents");
    S.agents = (await res.json()).filter(a => a.active).map(a => a.name);
    const last = (await store.get("last")).last ?? {};
    S.agent = S.agents.includes(last.agent) ? last.agent : S.agents[0];
    if (S.agent) await loadAgent();
    S.error = S.agent ? "" : "No agents are linked to this account yet.";
  } catch (e) {
    if (e.message === "revoked") S.revoked = true;
    else if (e.message !== "changed") S.error = "Could not reach the server. Check the connection and try again."; // "changed": read again
  }
}
// The projects the agent may publish into, its file limit and how long a file outside them is kept
// (GET /me as that agent).
async function loadAgent() {
  const [projects, me] = await Promise.all([call("/api/v1/projects", { headers: asAgent() }), call("/api/v1/me", { headers: asAgent() })]);
  S.projects = projects.ok ? await projects.json() : [];
  const limits = me.ok ? (await me.json()).limits : undefined;
  S.limit = limits?.max_file_bytes ?? 0; S.ttl = limits?.ttl_seconds;
  const last = (await store.get("last")).last ?? {};
  S.project = S.projects.some(p => p.id === last[S.agent]) ? last[S.agent] : "";
}

const dataUrl = blob => new Promise((done, fail) => {
  const r = new FileReader(); r.onload = () => done(r.result); r.onerror = () => fail(r.error); r.readAsDataURL(blob);
});
function fileName(title) {
  const when = new Date(), pad = n => String(n).padStart(2, "0");
  const stamp = `${when.getFullYear()}-${pad(when.getMonth() + 1)}-${pad(when.getDate())} ${pad(when.getHours())}-${pad(when.getMinutes())}`;
  return `${title.replace(/[^\p{L}\p{N} ._-]+/gu, " ").trim().slice(0, 100) || "Series"} ${stamp}.html`;
}

// What an upload's answer means here: a Retry for a failure on the way, a next step of its own for a
// refusal, which a Retry would only repeat (a refused upload makes no file).
function failure(e) {
  const { status = 0, code = "" } = e;
  if (e.message === "busy") return [true, "Could not publish the series. Try again."]; // frames kept coming while it was built
  if (e.message !== "refused" || status >= 500 && status !== 507 || status === 408 || code === "idempotency_in_progress") {
    return [true, "Could not publish the series. Check the connection and try again."];
  }
  if (status === 429) return [true, "Could not publish the series. Wait a minute and try again."];
  if (status === 413) return [false, "The series is over the server's limit for one file. Remove frames and try again."];
  if (code === "quota_exceeded") return [false, `Could not publish the series. The space of ${Server.owner(S)} is full: delete some of its files and try again.`];
  if (code === "storage_full") return [false, "Could not publish the series. The server is out of space. Ask its administrator."];
  if (status === 403) return [false, "Could not publish the series. This agent cannot publish now. Choose another agent."];
  if (status === 404) return [false, "Could not publish the series. The project is no longer available. Choose another project."];
  return [false, "Could not publish the series. Try again."];
}

async function publish() {
  hideToast(); // the series goes as it is: an Undo now would change it on its way
  S.busy = true; S.failed = false; S.error = ""; render();
  const title = titleOf();
  let sent;
  try {
    saveCaption(); await captionSaved;
    // The same choices and frames reuse the file built before, with its key: a Retry is the same request.
    // A new file is built from what is saved, and kept only if no frame came or went meanwhile.
    const sig = JSON.stringify([title, S.agent, S.project]);
    sent = await Series.pending();
    for (let tries = 0; sent?.sig !== sig; tries++) {
      if (tries === 3) throw new Error("busy");
      const frames = await Series.frames();
      const list = await Promise.all(frames.map(async f => ({ ...f, src: await dataUrl(f.image) })));
      const built = { sig, ids: frames.map(f => f.id), key: crypto.randomUUID(), name: fileName(title),
        file: new Blob([Series.html(title, list)], { type: "text/html" }) };
      if (await Series.keep(built)) sent = built;
    }
    if (S.limit && sent.file.size > S.limit) {
      S.busy = false; S.error = `The series is ${size(sent.file.size)}, over the ${size(S.limit)} limit for one file. Remove frames and try again.`;
      return render("#title");
    }
    const form = new FormData();
    form.append("file", sent.file, sent.name);
    form.append("name", sent.name);
    form.append("title", title);
    if (S.project) form.append("project", S.project);
    const res = await call("/api/v1/artifacts", { method: "POST", body: form, headers: { ...asAgent(), "Idempotency-Key": sent.key } });
    if (!res.ok) throw Object.assign(new Error("refused"), { status: res.status, code: (await res.json().catch(() => ({}))).error });
    const link = (await res.json()).url;
    const last = (await store.get("last")).last ?? {};
    await store.set({ last: { ...last, agent: S.agent, [S.agent]: S.project } });
    const left = new Set((await Series.frames()).map(f => f.id).filter(id => !sent.ids.includes(id)));
    S.published = { link, where: Server.published(S), left };
    S.busy = false; S.title = undefined; S.copied = "";
    await Series.remove(sent.ids);
    await loadFrames();
    render("#open");
  } catch (e) {
    S.busy = false;
    if (e.message === "revoked") { S.revoked = true; return render(); }
    if (e.message === "changed") { // connected to another server meanwhile
      await loadAccount();
      S.error = "Could not publish the series. The extension was connected to another server meanwhile. Check the choices and try again.";
      return render("#title");
    }
    const [again, text] = failure(e);
    if (!again) await Series.drop(); // nothing was made: the next Publish builds the file again
    S.failed = again; S.error = text;
    render(again ? '[data-act="retry"]' : "#title");
  } finally {
    if (S.stale && !S.busy) { S.stale = false; await loadAccount(); render(); }
  }
}

async function copyLink() {
  try { await navigator.clipboard.writeText(S.published.link); S.copied = "Link copied."; }
  catch { $("link").select(); S.copied = "Could not copy: select the link above and copy it."; }
  render('[data-act="copy"]');
}

// --- Events ---------------------------------------------------------------------------------------
document.addEventListener("click", e => {
  const t = e.target.closest("[data-act]");
  if (!t || t.disabled) return;
  const id = t.closest(".frame")?.dataset.id;
  ({ up: () => move(id, -1), down: () => move(id, 1), remove: () => remove(id), clear, retry: publish, copy: copyLink })[t.dataset.act]?.();
});
document.addEventListener("submit", e => { e.preventDefault(); if (!S.busy) publish(); });
// A caption is saved a moment after typing stops, and at once when the field is left or the tab hidden.
let captionTimer = null, unsaved = null, captionSaved = Promise.resolve();
const saveCaption = () => { clearTimeout(captionTimer); if (unsaved) captionSaved = Series.caption(...unsaved); unsaved = null; };
document.addEventListener("input", e => {
  if (e.target.id === "title") { S.title = e.target.value; S.failed = false; }
  if (e.target.classList.contains("frame-cap")) {
    const id = e.target.closest(".frame").dataset.id, text = e.target.value;
    S.frames.find(f => f.id === id).caption = text;
    unsaved = [id, text];
    clearTimeout(captionTimer);
    captionTimer = setTimeout(saveCaption, 300);
  }
});
document.addEventListener("focusout", e => { if (e.target.classList?.contains("frame-cap")) saveCaption(); });
document.addEventListener("visibilitychange", () => { if (document.hidden) saveCaption(); });
document.addEventListener("change", async e => {
  if (e.target.id === "agent" || e.target.id === "project") { S.failed = false; S.error = ""; }
  if (e.target.id === "agent") { S.agent = e.target.value; await loadAgent(); render("#agent"); }
  if (e.target.id === "project") { S.project = e.target.value; render("#project"); }
});

// Dragging a frame's picture onto another frame puts it before or after that one.
let dragged = null;
const dropSide = (li, e) => e.clientY > li.getBoundingClientRect().top + li.offsetHeight / 2 ? "after" : "before";
const unmark = () => document.querySelectorAll(".drop-before, .drop-after").forEach(x => x.classList.remove("drop-before", "drop-after"));
document.addEventListener("dragstart", e => {
  const li = e.target.closest?.(".frame");
  if (!li) return;
  if (S.busy) return e.preventDefault(); // the picture itself is draggable too
  dragged = li.dataset.id;
  li.classList.add("dragging");
  e.dataTransfer.effectAllowed = "move";
  e.dataTransfer.setData("text/plain", dragged);
});
document.addEventListener("dragover", e => {
  const li = e.target.closest?.(".frame");
  if (!dragged || !li || li.dataset.id === dragged) return;
  e.preventDefault();
  unmark();
  li.classList.add("drop-" + dropSide(li, e));
});
document.addEventListener("drop", e => {
  const li = e.target.closest?.(".frame");
  if (!dragged || !li || li.dataset.id === dragged) return;
  e.preventDefault();
  const ids = S.frames.map(f => f.id).filter(id => id !== dragged);
  const to = ids.indexOf(li.dataset.id) + (dropSide(li, e) === "after" ? 1 : 0);
  Series.move(dragged, to);
});
document.addEventListener("dragend", () => { document.querySelector(".dragging")?.classList.remove("dragging"); unmark(); dragged = null; });

// Frames added or changed elsewhere (the shortcut, the menu, the popup) show at once; a caption typed
// here is not redrawn under the caret.
api.storage.onChanged.addListener(async (changes, area) => {
  if (area !== "local") return;
  if (changes.key && changes.key.newValue !== S.key || changes.server && changes.server.newValue !== S.server) {
    if (S.busy) S.stale = true; // read again once the upload has its answer
    else { await loadAccount(); render(); }
  }
  if (!changes.series) return;
  // Retry is the same request: once the series has changed, the next one is Publish series.
  if (S.failed && !S.busy && !(await Series.pending())) { S.failed = false; S.error = ""; }
  const before = S.frames.map(f => f.id).join();
  await loadFrames();
  if (S.frames.map(f => f.id).join() === before && document.activeElement?.classList.contains("frame-cap")) {
    $("meta").textContent = `${count(S.frames.length)} · ${size(estimate())} · kept in this browser until published`;
    return;
  }
  render();
});

(async () => {
  const shortcut = (await api.commands.getAll()).find(c => c.name === "add-frame")?.shortcut;
  S.shortcut = shortcut || "the extension's shortcut";
  await loadFrames();
  render();
  await loadAccount();
  render();
})();
