// Comments on the viewer page. The header's bubble, or the strip on a phone,
// opens and closes them. Closed, the content has no pins and works as usual.
// Open, its pins show and a tap on it places a draft pin and opens the sheet
// with a field; while one comment is open, a tap closes it. Drafts stay on
// the server, seen only by this browser's author key, until Finish review
// publishes them all. On a phone the sheet has three heights (strip, content,
// full); on a computer the same views sit in a panel at the right. Names and
// texts come from anyone with the link, so they go in as text nodes only,
// never as HTML.
(() => {
  const sheet = document.getElementById("comments");
  if (!sheet) return;
  const $ = (id) => document.getElementById(id);
  const artifact = sheet.dataset.artifact;
  const workspaceAuthor = sheet.dataset.workspaceAuthor || null;
  const workspaceMarker = sheet.dataset.workspaceMarker || null;
  const toggle = $("comments-toggle");
  const panelHandle = $("panel-handle");
  const stage = sheet.closest(".stage");
  const historyOpen = () => stage.hasAttribute("data-history");
  const visibleSheet = () => historyOpen() ? $("viewer-history") : sheet;
  const strip = $("sheet-strip");
  const stripText = $("strip-text");
  const grip = $("sheet-grip");
  const body = $("sheet-body");
  const foot = $("sheet-foot");
  const image = $("image");
  const imageBox = $("image-box");
  const pinLayer = $("pins");
  const frame = $("frame");
  const dialog = $("name-dialog");
  const nameInput = $("name-input");
  const toastBox = $("toast");
  const toastText = $("toast-text");
  const toastUndo = $("toast-undo");
  const sessionLink = $("toast-session-link");

  // How a comment is tied to the content: "point" on an image, "element"
  // on a page (in the frame, through pins.js), none for the whole file.
  const pinType = sheet.dataset.pin === "point" && image ? "point"
    : sheet.dataset.pin === "element" && frame ? "element" : null;
  // In the archive everything is here to read, drafts too; nothing to write or send.
  const archived = sheet.hasAttribute("data-archived");
  const canPin = () => pinType === "point" || (pinType === "element" && page.ready);

  const desk = window.matchMedia("(min-width: 900px)");
  const UNDO_MS = 5000;
  const draftsText = (n) => `${n} ${n === 1 ? "draft" : "drafts"}`;
  const desktopPanel = () => desk.matches;
  function foldPanel(folded) {
    panelHandle.setAttribute("aria-controls", historyOpen() ? "viewer-history" : "comments");
    if (folded && sheet.contains(document.activeElement)) (document.body.classList.contains("full") ? $("float-button") : toggle).focus({ preventScroll: true });
    document.body.classList.toggle("comments-folded", folded);
    panelHandle.setAttribute("aria-expanded", String(!folded));
    panelHandle.setAttribute("aria-label", folded ? "Show comments panel" : "Hide comments panel");
    if (folded) panelHandle.removeAttribute("aria-keyshortcuts");
    else panelHandle.setAttribute("aria-keyshortcuts", "ArrowLeft ArrowRight");
    panelHandle.title = folded ? "Show comments panel" : "Drag to resize or click to hide comments";
    document.dispatchEvent(new CustomEvent("aa:sheet"));
  }
  document.addEventListener("aa:viewer-full", () => setPanel(false, false, true));


  // --- Browser storage ---------------------------------------------------------
  // Missing or refused: the author key and the name last as long as the page,
  // and the viewer says that drafts will not outlast it.
  let stored = true;
  const storage = {
    get(key) {
      try { return localStorage.getItem(key); } catch { stored = false; return null; }
    },
    set(key, value) {
      try { localStorage.setItem(key, value); } catch { stored = false; }
    },
  };
  function newRandomId() {
    const bytes = crypto.getRandomValues(new Uint8Array(16));
    return btoa(String.fromCharCode(...bytes)).replace(/\+/g, "-").replace(/\//g, "_").slice(0, 22);
  }

  const NAME_KEY = "agent-artifacts:name";
  const AUTHOR_KEY = "agent-artifacts:author-key";
  let authorKey = workspaceAuthor ? null : storage.get(AUTHOR_KEY);
  if (!workspaceAuthor) {
    if (!/^[A-Za-z0-9_-]{22}$/.test(authorKey || "")) {
      authorKey = newRandomId();
      storage.set(AUTHOR_KEY, authorKey);
      if (storage.get(AUTHOR_KEY) !== authorKey) stored = false;
    }
  }
  const asAuthor = workspaceAuthor ? { "X-Workspace-Session": workspaceMarker || "" }
    : { "X-Author-Key": authorKey };
  // A name as the server takes it: one line without control or bidi
  // characters (they could disguise it), at most 64 code points.
  const cleanName = (raw) => [...String(raw)
    .replace(/[\u0000-\u001f\u007f-\u009f\u2028\u2029\u202a-\u202e\u2066-\u2069\ud800-\udfff]+/gu, " ")
    .replace(/\s+/g, " ").trim()].slice(0, 64).join("").trim();
  // null until asked; "" for No name (the server makes it "anonymous").
  let name = workspaceAuthor || storage.get(NAME_KEY);
  if (name !== null) name = cleanName(name);

  // --- State -----------------------------------------------------------------
  const S = {
    // On a phone, comments are open with only the strip in sight: a draft
    // was just saved and the next spot can be tapped.
    low: false,
    // list, item (the one `sel`), compose (a new draft), finish (preview), close
    view: "list",
    // the sheet's height on a phone: strip, m (content), f (full)
    pos: "strip",
    sel: null,
    // the new draft: {anchor, version, retained}; its text is in `fields.compose`
    compose: null,
    // the id of the draft being edited
    edit: null,
    // The draft preview sends to the agent, or only publishes.
    toAgent: true,
    reviewState: sheet.dataset.reviewState || null,
    finishRequest: null,
    reopenId: null,
    submissions: { finish: null, close: null },
    // the list's folded groups (Discussion, Closed) opened by a tap
    opened: new Set(),
    // the list's order of keys while one item is shown, so ‹ › keep it
    // after a decision moves the item to another group; null on the list
    order: null,
    comments: [],
    loaded: false,
    // drafts: the server's, with `gone` while a Delete waits for its Undo
    drafts: [],
  };
  // The displayed version is ready to accept a new pin, except during the
  // content reload after Show. A spot reports the version at placement.
  let pinVersion = sheet.dataset.version || null;
  // Every change bumps it, so an older GET cannot overwrite a newer state.
  let generation = 0;
  // Drafts deleted but not yet sent: id -> timer.
  const pending = new Map();

  // --- The server ----------------------------------------------------------------
  class ApiError extends Error {
    constructor(status, code, nameRejected = false) {
      super();
      this.status = status;
      this.code = code;
      this.nameRejected = nameRejected;
    }
  }

  let sessionChanged = false;
  let signedOut = false;

  // Only these exact validation responses reopen the name prompt; none is displayed.
  const refusedNames = new Set([
    "author must be one line",
    "author must be text without control characters",
    "author is longer than 64 characters",
  ]);
  function errorCopy(e, action) {
    let next = "Try again.";
    if (e.code === "workspace_session_changed") {
      next = "Sign-in changed. Copy any unsent text, then reload this page.";
    } else if (e.status === 0) next = "Check the connection and try again.";
    else if (e.status === 429) next = "Wait a minute and try again.";
    else if (e.status === 404) next = "It may no longer be available. Refresh and try again.";
    else if (e.status === 409) {
      const limits = {
        too_many_drafts: "This file has too many drafts. Delete a draft and try again.",
        too_many_comments: "This file cannot hold more comments. Remove a new comment and try again.",
        too_many_replies: "This comment cannot hold more replies. Remove a reply and try again.",
        review_conflict: "This review may already be closed. Reload to check.",
        draft_review_changed: "The agent replied again. Check the latest reply.",
        review_unavailable: "This version or review is no longer available here.",
        drive_read_only: "Closing reviews is paused. You can still send feedback.",
        archived: "The file is in the archive now. Copy any unsent text, then reload this page.",
      };
      if (typeof e.code === "string" && Object.hasOwn(limits, e.code)) next = limits[e.code];
    }
    return `${action} ${next}`;
  }

  async function call(method, path, payload, keepalive = false) {
    return (await exchange(method, path, payload, keepalive)).data;
  }

  // As call(), with the answer's headers too.
  async function exchange(method, path, payload, keepalive = false) {
    if (sessionChanged) throw new ApiError(409, "workspace_session_changed");
    const init = { method, headers: { ...asAuthor }, cache: "no-store" };
    if (keepalive) init.keepalive = true;
    if (payload !== undefined) {
      init.headers["Content-Type"] = "application/json";
      init.body = JSON.stringify(payload);
    }
    let response;
    try {
      response = await fetch(`/a/${artifact}${path}`, init);
    } catch {
      throw new ApiError(0, "network");
    }
    if (response.status === 204) return { data: null, headers: response.headers };
    let data = null;
    try { data = await response.json(); } catch { /* not JSON, e.g. a proxy's page */ }
    if (response.ok && data !== null) return { data, headers: response.headers };
    const sessionMissing = response.status === 401 && asAuthor["X-Workspace-Session"];
    if (sessionMissing || (response.status === 409 && data?.error === "workspace_session_changed")) {
      sessionChanged = true;
      signedOut = Boolean(sessionMissing);
      throw new ApiError(409, "workspace_session_changed");
    }
    const nameRejected = response.status === 400 && data?.error === "bad_request"
      && refusedNames.has(data.message);
    throw new ApiError(response.status, data?.error, nameRejected);
  }

  // The one way the comments are fetched: by load() and by poll(). The
  // header tells when the file was last uploaded.
  async function fetchComments() {
    const version = sheet.dataset.version;
    const path = version ? `/comments?version=${encodeURIComponent(version)}` : "/comments";
    const { data, headers } = await exchange("GET", path);
    noteFile(headers.get("X-Artifact-Updated"), headers.get("X-Artifact-Version"));
    return {
      comments: data,
      reviewState: headers.get("X-Review-State"),
      finishProgress: headers.get("X-Review-Finish"),
      reopenId: headers.get("X-Review-Reopen"),
    };
  }

  function applyReviewState(state) {
    if (state === S.reviewState) return false;
    S.reviewState = state;
    return true;
  }

  // A slow or briefly failing server is not the person's doing: load() asks
  // again quietly for up to LOAD_PATIENCE_MS (Drive-backed files can take a
  // while). After a second of the first load (or of a Retry) the toast spins
  // with "Loading comments…"; past the patience it says they are taking a
  // while, with Retry. Only a refusal (404, a limit, a changed sign-in) is an
  // error. The notices are the latest load's, even when a change overtook it.
  const LOAD_NOTICE_MS = 1000;
  const LOAD_PATIENCE_MS = 10000;
  const passing = (e) => e.status === 0 || e.status === 408 || e.status >= 500;
  let loading = 0;
  let loadBusy = false;

  async function load({ shown = false } = {}) {
    const mine = ++generation;
    loading = mine;
    loadBusy = true;
    slowWaiting = false; // an older load's Retry: this one decides
    const started = Date.now();
    const current = () => mine === generation;
    const latest = () => mine === loading;
    const spin = setTimeout(() => {
      if (latest() && (shown || !S.loaded)) loadNotice("waiting");
    }, LOAD_NOTICE_MS);
    const slow = setTimeout(() => { if (latest()) loadNotice("slow"); }, LOAD_PATIENCE_MS);
    let found;
    let failed = null;
    for (let wait = 1000; ; wait = Math.min(wait * 2, 4000)) {
      try {
        found = await Promise.all([fetchComments(), call("GET", "/drafts")]);
        break;
      } catch (e) {
        failed = e;
        if (!current() || !passing(e) || Date.now() - started + wait >= LOAD_PATIENCE_MS) break;
        await new Promise((done) => setTimeout(done, wait));
        if (!current()) break;
        failed = null;
      }
    }
    clearTimeout(spin);
    clearTimeout(slow);
    if (latest()) loadBusy = false;
    if (!current()) { // something newer has landed meanwhile
      if (latest()) loadNotice(null);
      return;
    }
    if (failed) {
      if (passing(failed)) loadNotice("slow");
      else {
        loadNotice(null);
        toast(errorCopy(failed, "Could not load comments."), { error: true, ms: 8000 });
      }
      return;
    }
    loadNotice(null);
    const [data, drafts] = found;
    const { comments, reviewState } = data;
    applyReviewState(reviewState);
    if (data.finishProgress || data.reopenId || S.finishRequest || S.reopenId) applyFinishProgress(data);
    S.comments = comments;
    S.loaded = true;
    // Pending deletes and edits go by id, so they hold across this.
    S.drafts = drafts;
    // Only now is "no drafts" known: a poll brings comments, not drafts.
    S.draftsLoaded = true;
    // An item that is no longer there leaves the view.
    if (S.sel && !items().some((i) => i.key === S.sel)) unselect();
    render();
  }

  const changed = () => { generation++; };

  // --- Items -----------------------------------------------------------------
  // What to show is derived in comments-model.js; the browser's part (the
  // seen replies kept in storage, a pin's spot on the page) stays here.
  const seenKey = `aa-seen:${artifact}`;
  const seenPrefix = `${seenKey}:`;
  const seen = {};
  const validCount = (value) => Number.isSafeInteger(value) && value >= 0;
  function mergeSeen(n, count) {
    if (!/^\d+$/.test(n) || !validCount(count) || count <= (seen[n] || 0)) return false;
    seen[n] = count;
    return true;
  }
  // Acknowledgements are append-only by comment and count: concurrent tabs
  // cannot overwrite a newer count, even when acknowledging the same thread.
  function mergeSeenKey(key) {
    if (typeof key !== "string" || !key.startsWith(seenPrefix)) return false;
    const match = /^(\d+):(\d+)$/.exec(key.slice(seenPrefix.length));
    return match ? mergeSeen(match[1], Number(match[2])) : false;
  }
  try {
    const legacy = JSON.parse(localStorage.getItem(seenKey) || "{}");
    if (legacy && typeof legacy === "object" && !Array.isArray(legacy)) {
      for (const [n, count] of Object.entries(legacy)) mergeSeen(n, count);
    }
  } catch { /* unavailable or invalid legacy storage */ }
  try {
    for (let i = 0; i < localStorage.length; i++) {
      const key = localStorage.key(i);
      if (key && key.startsWith(seenPrefix) && localStorage.getItem(key) === "1") mergeSeenKey(key);
    }
  } catch { /* unavailable storage; keep what was read */ }
  const model = commentsModel(S, { pending, seen });
  const {
    liveDrafts, draftById, isComment, actsOn, decisionOn, repliesOn,
    reviewCount, items, itemOf, when, acceptable, acceptAllShown, groups, ordered, keptOrder, groupCounts,
  } = model;
  function markSeen(c) {
    if (!model.markSeen(c)) return;
    try { localStorage.setItem(`${seenPrefix}${c.n}:${seen[c.n]}`, "1"); } catch { /* kept for the page */ }
  }
  window.addEventListener("storage", (event) => {
    try { if (event.storageArea !== localStorage || event.newValue !== "1") return; }
    catch { return; }
    if (mergeSeenKey(event.key)) render();
  });

  // An item's pin is drawn when its anchor fits this content.
  const pinnable = (anchor) => Boolean(anchor && pinType && anchor.type === pinType);
  const lost = (it) => pinType === "element" && pinnable(it.anchor)
    && ((page.ready && page.missing.has(it.key)) || page.off);
  // Its element is on the page but not shown: another screen of an app, a
  // closed tab. Not an error, just not here now.
  const away = (it) => lost(it) && !page.off && page.hidden.has(it.key);
  const lostText = (it) => (!away(it) ? "spot not found"
    : it.anchor.screen ? `on “${short(it.anchor.screen, 32)}”` : "on another screen");
  const lostClass = (it) => (away(it) ? " away" : lost(it) && !page.off ? " lost" : "");

  // Where an item is, in a few words.
  function draftVersionNote(it) {
    if (!it.draft || !it.anchor || !sheet.dataset.version) return null;
    if (!it.d.version) return "Pin version unknown";
    return it.d.version === sheet.dataset.version ? null : "Pinned on another version";
  }

  function where(it) {
    const versionNote = draftVersionNote(it);
    if (versionNote) return versionNote.toLowerCase();
    if (!it.anchor) return "about the whole file";
    if (it.anchor.type === "point") return "on the image";
    return it.anchor.text ? `“${short(it.anchor.text, 24)}”` : "on the page";
  }
  const short = (s, n) => ([...s].length > n ? `${[...s].slice(0, n - 1).join("").trimEnd()}…` : s);

  // --- Small DOM helpers ---------------------------------------------------------
  function el(tag, className, text) {
    const node = document.createElement(tag);
    if (className) node.className = className;
    if (text !== undefined) node.textContent = text;
    return node;
  }

  function button(label, onClick, className = "btn") {
    const b = el("button", className, label);
    b.type = "button";
    b.addEventListener("click", onClick);
    return b;
  }

  const ICONS = {
    send: "M12 19V5M6 11l6-6 6 6",
    left: "M15 5l-7 7 7 7",
    right: "M9 5l7 7-7 7",
    down: "M5 9l7 7 7-7",
  };
  // On a phone every view's title line ends with a fold button, at the
  // far right and far from Finish review at the bottom.
  function foldButton() {
    const b = button("", () => {
      setPanel(false, true);
    }, "chev fold");
    b.append(icon("down"));
    b.setAttribute("aria-label", desk.matches ? "Close comments" : "Fold the sheet");
    b.title = "Fold";
    return b;
  }
  function titled(text, className = "ttl") {
    const head = el("div", "head handle");
    head.append(el("h2", className, text), foldButton());
    return head;
  }

  function icon(name) {
    const ns = "http://www.w3.org/2000/svg";
    const svg = document.createElementNS(ns, "svg");
    svg.setAttribute("class", "icon");
    svg.setAttribute("viewBox", "0 0 24 24");
    svg.setAttribute("aria-hidden", "true");
    const path = document.createElementNS(ns, "path");
    path.setAttribute("d", ICONS[name]);
    svg.append(path);
    return svg;
  }

  // The badge at a pin's corner, the same as pins.js draws in the page.
  const { mark, badge: badgeEl, inside } = pinMarks;

  function miniPin(it) {
    const tone = { own: " own", other: "", agent: " ag" }[it.tone] || "";
    const pin = el("span", `pin mini${tone}${it.fill !== "solid" ? ` ${it.fill}` : ""}`);
    // About the whole file: ≡ for a person's; the agent's keeps its star.
    pin.append(it.anchor || pinMarks.isStar(it.label) ? inside(it.label) : document.createTextNode("≡"));
    if (it.badge) pin.append(badgeEl(it.badge));
    pin.setAttribute("aria-hidden", "true");
    return pin;
  }

  // A field is one line while empty and grows with its text, up to its
  // style's max-height.
  function grow(area) {
    if (area.matches(".sheet[data-full-editor] textarea")
        || (!desk.matches && area.closest(".editing-draft") && CSS.supports("field-sizing", "content"))) {
      area.style.height = "";
      return;
    }
    area.style.height = "auto";
    area.style.height = `${Math.max(area.scrollHeight, 40)}px`;
  }

  function typingAtEnd(area) {
    return area.selectionStart === area.value.length;
  }

  function growWhileTyping(area) {
    if (desk.matches || document.activeElement !== area) {
      grow(area);
      return;
    }
    const box = area.closest(".sbody, .sfoot");
    const scroll = box.scrollTop;
    const fieldScroll = area.scrollTop;
    const previousHeight = area.offsetHeight;
    const before = area.getBoundingClientRect();
    const viewport = box.getBoundingClientRect();
    const followEnd = typingAtEnd(area) && before.bottom >= viewport.top && before.bottom <= viewport.bottom + 1;
    // The measurement briefly shrinks the scroller. Keep its position and
    // follow a new line at the end, including when the field reaches its cap.
    grow(area);
    const added = followEnd ? Math.max(0, area.offsetHeight - previousHeight) : 0;
    box.scrollTop = scroll + added;
    area.scrollTop = typingAtEnd(area) ? area.scrollHeight : fieldScroll;
  }

  // The fields are made once and kept, so a redraw keeps what is typed.
  function field(placeholder, label, className = "") {
    const area = el("textarea", className);
    area.rows = 1;
    area.maxLength = 2000;
    area.placeholder = placeholder;
    area.setAttribute("aria-label", label);
    return area;
  }
  const fields = {
    compose: field("Comment", "Comment"),
    edit: field("Comment", "Edit the draft"),
    general: field("General comment", "General comment, optional"),
    finalNote: field("Final note", "Final note, optional"),
    reply: field("Reply…", "Reply"),
  };
  // The comment the reply field writes to.
  let replyFor = null;
  let savingDraft = false;
  let savingReply = false;
  const replyButton = button("", () => addReply(), "send");
  replyButton.append(icon("send"));
  replyButton.setAttribute("aria-label", "Reply");
  replyButton.title = "Reply";
  const sendButton = button("", () => addDraft(), "send");
  sendButton.append(icon("send"));
  sendButton.setAttribute("aria-label", "Add");
  sendButton.title = "Add";

  // --- Toast -------------------------------------------------------------------
  // One for the page: the viewer's menu (viewer.js) shows its messages here
  // too. With `undo` it has a button, Undo unless `label` says otherwise;
  // `ms: 0` keeps it until something replaces it; `waiting` spins.
  let undoAction = null;
  let toastTimer = null;
  function toast(message, { undo = null, ms = undo ? UNDO_MS : 2600, error = false, label = "Undo",
    waiting = false, owner = "" } = {}) {
    if (sessionChanged) {
      showSessionNotice();
      return;
    }
    clearTimeout(toastTimer);
    toastText.textContent = message;
    toastBox.classList.toggle("error", error);
    toastBox.classList.toggle("waiting", waiting);
    toastBox.dataset.owner = owner;
    undoAction = undo;
    toastUndo.textContent = label;
    toastUndo.hidden = !undo;
    toastBox.classList.add("on");
    dockToast();
    toastTimer = ms ? setTimeout(hideToast, ms) : null;
  }

  // The toast of a load that takes long (see load()): spinning while it
  // waits, then "taking a while" with Retry; gone once the load lands. It
  // never covers another message: the spinner is then left out, and Retry
  // waits until that message has gone.
  let slowWaiting = false;
  function loadNotice(state) {
    const ours = toastBox.dataset.owner === "load";
    const other = toastBox.classList.contains("on") && !ours;
    if (!state) {
      slowWaiting = false;
      if (ours) hideToast();
    } else if (state === "waiting") {
      if (!other) toast("Loading comments…", { ms: 0, waiting: true, owner: "load" });
    } else if (other) {
      slowWaiting = true;
    } else if (!(ours && undoAction)) { // not again: the live region would read it twice
      toast("Comments are taking a while to load.",
        { undo: () => load({ shown: true }), label: "Retry", ms: 0, owner: "load" });
    }
  }

  function showSessionNotice() {
    clearTimeout(toastTimer);
    const unsent = keeps() || (S.compose && fields.compose.value.trim()) ||
      fields.general.value.trim() || fields.finalNote.value.trim();
    const message = signedOut ? "You’re signed out." : "Your sign-in changed.";
    toastText.textContent = unsent ? message + " Copy any unsent text." : message;
    sessionLink.textContent = signedOut ? "Sign in" : "Reload page";
    sessionLink.href = signedOut ? `/auth/login?return=${encodeURIComponent(location.pathname)}` : location.href;
    if (unsent) sessionLink.target = "_blank";
    else sessionLink.removeAttribute("target");
    undoAction = null;
    toastUndo.hidden = true;
    sessionLink.hidden = false;
    toastBox.classList.remove("error", "waiting");
    toastBox.classList.add("on", "session-notice");
    dockToast();
  }

  sessionLink.addEventListener("click", (event) => {
    if (signedOut || sessionLink.target === "_blank" ||
        event.altKey || event.ctrlKey || event.metaKey || event.shiftKey) return;
    event.preventDefault();
    location.reload();
  });

  function hideToast() {
    if (sessionChanged) return;
    clearTimeout(toastTimer);
    toastBox.classList.remove("on", "waiting");
    toastBox.dataset.owner = "";
    undoAction = null;
    toastUndo.hidden = true;
    if (slowWaiting) {
      slowWaiting = false;
      loadNotice("slow");
    }
  }

  toastUndo.addEventListener("click", () => {
    const action = undoAction;
    // A Retry waiting behind this message comes after its action, not before.
    const deferred = slowWaiting;
    slowWaiting = false;
    hideToast();
    if (action) action();
    if (deferred) loadNotice("slow");
  });

  document.addEventListener("aa:toast", (e) => {
    const { message, error = false } = e.detail || {};
    if (typeof message === "string") toast(message, { error, ms: error ? 10000 : 2500 });
  });

  document.addEventListener("aa:workspace-session", (event) => {
    sessionChanged = true;
    signedOut = event.detail.signedOut;
    showSessionNotice();
  });
  document.addEventListener("aa:sheet", dockToast);

  // On a phone right above the sheet, or under the header when the sheet
  // takes the whole height; beside the panel the style sheet places it.
  function dockToast() {
    toastBox.style.top = "";
    toastBox.style.bottom = "";
    if (desk.matches) return;
    const shown = visibleSheet();
    if (!shown.hidden && shown.dataset.pos === "f") {
      const header = document.querySelector("body > header");
      let top = header && header.getClientRects().length ? header.getBoundingClientRect().bottom : 0;
      // In full screen, under the floating menu button when it is up there.
      const float = $("float-button");
      if (float && !float.hidden && float.getBoundingClientRect().top < 100) {
        top = Math.max(top, float.getBoundingClientRect().bottom);
      }
      toastBox.style.top = `${top + 10}px`;
      toastBox.style.bottom = "auto";
      return;
    }
    const top = shown.hidden ? window.innerHeight : shown.getBoundingClientRect().top;
    toastBox.style.bottom = `${Math.max(0, window.innerHeight - top) + 8}px`;
  }

  // The list's groups that start folded: nothing in them waits for the person.
  const FOLDED = new Set(["talk", "closed"]);

  // --- Drawing -------------------------------------------------------------------
  function render() {
    if (historyOpen()) return;
    // A field with the focus is put back with its caret after the redraw,
    // and a group's title line with the focus gets it back.
    const active = document.activeElement;
    const kept = Object.values(fields).includes(active) ? active : null;
    const keptGroup = active && active.classList.contains("sec-fold") ? active.dataset.group : null;
    const keptHeading = active && active.matches(".sbody > .handle");
    const message = active?.matches(".comment-markdown a") && body.contains(active)
      ? active.closest(".comment-markdown") : null;
    const keptLink = message ? [...message.querySelectorAll("a")].indexOf(active) : -1;
    const keptSlot = foot.contains(active) ? active?.dataset.reviewSlot : null;
    const keptRecipient = active?.matches('.towhom .opt') ? active.agent : null;
    const caret = kept ? [kept.selectionStart, kept.selectionEnd] : null;
    const fieldScroll = kept?.scrollTop;

    const expanded = panelOpen();
    sheet.hidden = desk.matches ? !expanded : !expanded && document.body.classList.contains("full");
    sheet.dataset.pos = desk.matches ? "panel" : S.pos;
    document.body.classList.toggle("commenting", placing());
    document.body.classList.toggle("comments-open", expanded);
    toggle.setAttribute("aria-expanded", String(expanded));
    toggle.title = expanded ? "Hide comments" : "Show comments";
    document.querySelector('[data-act="comments"]').setAttribute("aria-expanded", String(expanded));
    if (desktopComposeKeys()) fields.compose.setAttribute("aria-describedby", "compose-key-hint");
    else fields.compose.removeAttribute("aria-describedby");

    renderStrip();
    // On a phone the strip alone shows nothing else.
    const open = desk.matches || S.pos !== "strip";
    if (S.view === "compose" && !S.compose) S.view = "list";
    delete sheet.dataset.fullEditor;
    if (!desk.matches && S.pos === "f") {
      if (S.view === "compose") sheet.dataset.fullEditor = "compose";
      if (S.view === "finish" || S.view === "close") sheet.dataset.fullEditor = "review";
      if (S.view === "item" && S.edit) sheet.dataset.fullEditor = "draft";
    }
    // Off one item, ‹ › take the list's order afresh next time.
    if (S.view !== "item") S.order = null;
    // Folded, the list starts again with its groups folded.
    if (!desk.matches && S.pos === "strip") S.opened.clear();
    const [content, footer] = open ? views[S.view]() : [[], []];
    body.replaceChildren(...content);
    foot.replaceChildren(...footer);
    for (const area of body.querySelectorAll("textarea")) grow(area);
    for (const area of foot.querySelectorAll("textarea")) grow(area);
    if (kept && kept.isConnected) {
      kept.focus({ preventScroll: true });
      kept.setSelectionRange(...caret);
      kept.scrollTop = fieldScroll;
    }
    if (keptHeading) {
      const heading = body.querySelector(".handle");
      if (heading) { heading.tabIndex = -1; heading.focus({ preventScroll: true }); }
    }
    if (keptGroup) {
      const head = body.querySelector(`.sec-fold[data-group="${keptGroup}"]`);
      if (head) head.focus({ preventScroll: true });
    }
    if (keptLink >= 0) {
      const sameMessage = [...body.querySelectorAll(".comment-markdown")]
        .find(node => node.dataset.message === message.dataset.message);
      const link = sameMessage?.querySelectorAll("a")[keptLink];
      if (link?.href === active.href && link.textContent === active.textContent) link.focus({ preventScroll: true });
    }
    if (keptSlot) foot.querySelector(`[data-review-slot="${keptSlot}"]`)?.focus({ preventScroll: true });
    if (keptRecipient !== null) [...foot.querySelectorAll('.towhom .opt')]
      .find((choice) => choice.agent === keptRecipient)?.focus({ preventScroll: true });
    // A field being typed in hides what would sit under the finger (the
    // item's review action, the choice of where to send).
    const typing = document.activeElement === fields.reply;
    foot.classList.toggle("typing", typing);
    drawPins();
    syncPicking();
    dockToast();
    // The floating menu button of full screen (viewer.js) keeps off the sheet.
    document.dispatchEvent(new CustomEvent("aa:sheet"));
  }

  let pointerKind = matchMedia("(pointer: coarse)").matches ? "touch" : "mouse";
  // How a comment is placed, for the pointer in use. Its node has the class
  // spot-hint, so the word follows a change of pointer.
  const pinHint = (end = "to comment.") => `${pointerKind === "touch" ? "Tap" : "Click"} a spot ${end}`;
  document.addEventListener("pointerdown", updatePointer, true);
  document.addEventListener("pointermove", updatePointer, true);
  function updatePointer(e) {
    const kind = e.pointerType === "touch" ? "touch" : "mouse";
    if (kind === pointerKind) return;
    pointerKind = kind;
    for (const node of sheet.querySelectorAll(".spot-hint")) {
      node.textContent = node.textContent.replace(/^(Tap|Click)/, kind === "touch" ? "Tap" : "Click");
    }
  }

  // The strip: what waits for the person, in bold, then their drafts and
  // what the agent has; words only, the pins are in the list.
  function renderStrip() {
    const pendingCount = !S.loaded ? Number(sheet.dataset.count) : 0;
    const review = reviewCount();
    const n = groupCounts();
    // The same count on what opens comments: the bubble, the floating ≡ and
    // the menu's item (site.css draws it).
    const needs = n.need ? `${n.need} need you` : "";
    toggle.setAttribute("aria-label", needs ? `Comments, ${needs}` : "Comments");
    const float = $("float-button");
    const item = document.querySelector('[data-act="comments"]');
    for (const place of [toggle, float, item.querySelector(".fan-sq")]) {
      if (needs) place.dataset.need = n.need > 99 ? "99+" : n.need;
      else delete place.dataset.need;
    }
    $("comment-attention").textContent = needs;
    for (const control of [float, item]) {
      if (needs) control.setAttribute("aria-describedby", "comment-attention");
      else control.removeAttribute("aria-describedby");
    }
    if (S.low && !desk.matches && S.pos === "strip") {
      const hint = el("span", "spot-hint", pinHint(review ? "to add more." : "to comment."));
      stripText.replaceChildren(...(review ? [`${draftsText(review)} · `] : []), hint);
      strip.replaceChildren(stripText, button("Done", () => setPanel(false, true)));
      return;
    }
    const more = desk.matches || review ? "" : " ›";
    const many = (k) => `${k} ${k === 1 ? "comment" : "comments"}`;
    const parts = [];
    if (pendingCount) parts.push(many(pendingCount));
    if (n.need) parts.push(el("b", null, `${n.need} need you`));
    if (review) parts.push(draftsText(review));
    // With Review drafts at its side the line has no room for the agent's part.
    if (n.agent && !review) parts.push(`${n.agent} in progress`);
    const line = [];
    parts.forEach((p, i) => line.push(...(i ? [" · ", p] : [p])));
    const plain = !parts.length;
    if (!plain) line.push(more);
    else if (S.comments.length) line.push(`${many(S.comments.length)}${more}`);
    else line.push(desk.matches || archived || finishPending() ? "No comments yet" : "Add a comment ›");
    stripText.replaceChildren(...line);
    for (const child of [...strip.children]) if (child !== stripText) child.remove();
    if (review && !archived && !finishPending() && !desk.matches && !["finish", "close"].includes(S.view)) {
      strip.append(button("Review drafts", (e) => { e.stopPropagation(); openFinish("finish", "strip"); }, "btn pri"));
    }
  }

  const views = {
    list() {
      const pending = !S.loaded && Number(sheet.dataset.count) > 0;
      const review = reviewCount();
      const all = items();
      const drafts = all.filter((i) => i.draft).length;
      const spot = placing() && !pending;
      // With nothing to list, the title itself says what to do.
      const first = spot && !all.length && !S.reviewState;
      const title = pending ? "Loading comments…" : S.reviewState ? "Comments"
        : all.length ? `Comments · ${all.length}` : first ? pinHint("to comment") : "No comments yet";
      const out = [titled(title, first ? "ttl spot-hint" : "ttl")];
      const result = reviewResultNote();
      if (result) out.push(result);
      if (spot && !first) out.push(el("p", "note spot-hint", pinHint()));
      for (const g of groups()) {
        const head = `${g.title} · ${g.items.length}`;
        if (FOLDED.has(g.id)) {
          // Shown open while one of its items is selected, so its row lights up.
          const open = S.opened.has(g.id) || g.items.some((i) => i.key === S.sel);
          const b = button("", () => {
            if (open) {
              S.opened.delete(g.id);
              if (g.items.some((i) => i.key === S.sel)) S.sel = null;
            } else S.opened.add(g.id);
            render();
          }, "sec sec-fold");
          b.dataset.group = g.id;
          b.append(el("span", null, head), icon(open ? "down" : "right"));
          b.setAttribute("aria-expanded", String(open));
          out.push(b);
          if (!open) continue;
        } else if (g.id === "need") {
          const sec = el("div", "sec-row");
          sec.append(el("p", "sec", head));
          const accept = acceptAllButton();
          if (accept) sec.append(accept);
          out.push(sec);
        } else out.push(el("p", "sec", head));
        for (const it of g.items) out.push(row(it, status(it)));
      }
      if (!stored && (spot || drafts)) out.push(el("p", "note", "This browser keeps nothing: your drafts last only while this page is open."));
      // Once the drafts are known the review step is here: without any it holds the general comment alone.
      const actions = S.draftsLoaded || S.reviewState || review || fields.general.value.trim();
      return [out, actions && !archived && !finishPending() ? [finishBar(review)] : []];
    },

    item() {
      const it = itemOf(S.sel);
      if (!it) return views.list();
      const fullDraftEditor = sheet.dataset.fullEditor === "draft";
      // ‹ › and the rows under it go in the list's order, as it was.
      const all = inOrder();
      const at = all.findIndex((i) => i.key === it.key);
      const nav = el("div", "nav handle");
      nav.append(
        button("‹ All", () => go("list"), "btn all"),
        button(`${at + 1} of ${all.length} · ${where(it)}`, () => go("list", "m"), "lbl"),
      );
      const prev = button("", () => step(-1), "chev");
      prev.append(icon("left"));
      prev.setAttribute("aria-label", "Previous");
      const next = button("", () => step(1), "chev");
      next.append(icon("right"));
      next.setAttribute("aria-label", "Next");
      nav.append(prev, next, foldButton());

      const out = [nav, ...(it.draft ? [draftMsg(it)] : thread(it))];
      // Only full height includes the other items.
      if (!desk.matches && S.pos === "f" && !fullDraftEditor) {
        const others = all.filter((o) => o.key !== it.key);
        if (others.length) {
          const heading = el("p", "sec full-only", "Others");
          out.push(heading);
        }
        for (const o of others) {
          const other = row(o, status(o));
          other.classList.add("full-only");
          out.push(other);
        }
      }
      // Review actions stay below the selected item, as on the list.
      const review = reviewCount();
      const footer = [];
      if (archived) return [out, footer];
      const accepting = !it.draft && (decisionOn(it.c.n) || {}).kind === "accept";
      // A typed reply stays in view, to be sent or cleared, also when the comment takes no new one.
      const typed = !it.draft && it.c.n === replyFor && fields.reply.value.trim();
      if (!it.draft && !S.edit && (typed || (!it.c.rejected_by && !accepting))) footer.push(replyPill(it));
      if (!S.edit && !finishPending() && (S.reviewState || review)) footer.push(finishBar(review));
      return [out, footer];
    },

    compose() {
      const c = S.compose;
      const head = el("div", "head handle");
      head.append(el("p", "cap ttl", "New draft"),
        button("Discard", () => {
          if (savingDraft) { toast("Still saving. Try again."); return; }
          c.retained = true;
          dropCompose(false);
          go("list", "m");
        }));
      const out = [head];
      if (!stored) out.push(el("p", "note", "This browser keeps nothing: your drafts last only while this page is open."));
      const pill = el("div", "pill");
      pill.append(fields.compose, sendButton);
      sendButton.disabled = savingDraft || !fields.compose.value.trim();
      const footer = [pill];
      if (desktopComposeKeys()) {
        const hint = el("p", "note");
        hint.id = "compose-key-hint";
        hint.append(el("span", null, "Enter: save draft."), " ", el("span", null, "Shift+Enter: new line."));
        footer.push(hint);
      }
      // On a phone the field is the sheet's footer, so it stays at the
      // bottom edge, right above the keyboard.
      return [out, footer];
    },

    finish() {
      const drafts = items().filter((i) => i.draft);
      // One row per comment: a new one, or one decided or replied to.
      const touched = items().filter((i) => i.c && actsOn(i.c.n).length);
      const count = drafts.length + touched.length;
      // What waits for the person's yes and is not decided yet comes first,
      // so none is left behind: the agent's answers, and colleagues'
      // comments awaiting approval. Then what this review changes, what is
      // accepted last.
      const undecided = items().filter((i) => i.c && !actsOn(i.c.n).length && (i.c.by_agent
        ? i.c.agent === "asked" || model.proposalCanApprove(i.c)
        : ["done", "wrote", "asked"].includes(i.c.agent) || i.pend));
      const accepting = (i) => (decisionOn(i.c.n) || {}).kind === "accept";
      const out = [titled(count ? `Review drafts · ${count}` : "General comment"), ...reviewVersion()];
      if (undecided.length) {
        const sec = el("div", "sec-row");
        sec.append(el("p", "sec", `Not decided yet · ${undecided.length}`));
        const all = acceptAllButton("link");
        if (all) sec.append(all);
        out.push(sec);
        for (const it of undecided) out.push(row(it, status(it)));
        out.push(el("p", "sec", "In this review"));
      }
      for (const it of drafts) out.push(row(it, where(it)));
      for (const it of touched.filter((i) => !accepting(i))) out.push(row(it, status(it)));
      for (const it of touched.filter(accepting)) out.push(row(it, status(it)));
      const general = el("div", "general");
      general.append(fields.general);
      out.push(general);
      return [out, [toWhom(), submitActions(false)]];
    },

    close() {
      const count = reviewCount();
      const open = S.comments.filter((c) => !c.rejected_by && decisionOn(c.n)?.kind !== "accept").length;
      const out = [titled("Finish review"), ...reviewVersion()];
      if (!canFinishReview()) {
        out.push(reviewResultNote() || el("p", "note", "This review can no longer be finished from here."));
      } else {
        out.push(el("p", "empty", "The outcome will be added to the review notes. No new edit request is sent."));
        if (open) out.push(el("p", "note", `Open comments · ${open}. Finishing does not accept them.`));
        if (count) out.push(el("p", "note", count === 1 ? "1 draft will be published." : `${count} drafts will be published.`));
      }
      if (canFinishReview() || fields.finalNote.value.trim()) {
        const note = el("div", "general");
        note.append(fields.finalNote);
        out.push(note);
      }
      return [out, [submitActions(true)]];
    },
  };

  let finishButton = null;
  let reviewFrom = null;
  // A publication on its way: no second one, and the choice holds.
  let sending = false;
  const sendLabel = () => S.toAgent ? "Send comments" : "Publish comments";
  const finishPending = () => S.finishRequest?.state === "pending";
  const canFinishReview = () => !finishPending() && !S.reopenId && S.reviewState?.split(":", 1)[0] === "closable";
  // Sending publishes every draft of this browser on the server: not before the person has seen them.
  const sendBlocked = (closing) => sending || finishPending() || (closing ? !canFinishReview() || !S.loaded
    : !S.draftsLoaded || (!reviewCount() && !fields.general.value.trim()));

  function submitLabel(closing) {
    if (closing) return sending ? "Finishing…" : "Finish review";
    return sending ? S.toAgent ? "Sending…" : "Publishing…" : sendLabel();
  }

  function paintSubmission(closing, controls = foot) {
    if (!finishButton) return;
    finishButton.textContent = submitLabel(closing);
    finishButton.disabled = sendBlocked(closing);
    finishButton.setAttribute("aria-busy", String(sending));
    for (const control of controls.querySelectorAll(".towhom button, [data-review-slot='first']")) {
      control.disabled = sending;
    }
  }

  function submitActions(closing) {
    const back = button("Back", returnFromReview);
    finishButton = button("", () => finish(closing), "btn pri");
    const actions = reviewActions(back, finishButton);
    paintSubmission(closing, actions);
    return actions;
  }

  // Where the review goes: to the agent (the default) or only published.
  function toWhom() {
    const box = el("div", "towhom");
    const seg = el("div", "seg");
    seg.setAttribute("role", "radiogroup");
    seg.setAttribute("aria-label", "Where the comments go");
    const show = () => {
      for (const b of seg.children) b.setAttribute("aria-checked", String(b.agent === S.toAgent));
    };
    for (const [agent, label] of [[true, "Send to agent"], [false, "Only publish"]]) {
      // Changed in place, not by render(), so focus stays on the option.
      const b = button(label, () => {
        if (sending) return;
        S.toAgent = agent;
        finishButton.textContent = sendLabel();
        show();
      }, "opt");
      b.agent = agent;
      b.disabled = sending;
      b.setAttribute("role", "radio");
      seg.append(b);
    }
    show();
    box.append(seg);
    return box;
  }

  // A new comment's draft, alone in the item view.
  function draftMsg(it) {
    const editing = S.edit === it.d.id;
    const msg = el("div", editing ? "msg unsent editing-draft" : "msg unsent");
    const bd = el("div", "bd");
    const who = el("span", "who", "Your draft");
    who.append(el("span", "when", when(it.d.updated_at)));
    bd.append(who);
    if (editing) bd.append(...editor(it.d));
    else {
      bd.append(el("div", "text", it.text));
      const versionNote = draftVersionNote(it);
      if (versionNote) bd.append(el("span", "st", versionNote));
      else if (lost(it)) bd.append(el("span", `st${lostClass(it)}`, page.off ? `on ${where(it)}` : `${lostText(it)} · ${where(it)}`));
      if (!archived) bd.append(draftActions(it.d));
    }
    msg.append(miniPin(it), bd);
    return msg;
  }

  function draftActions(d) {
    const acts = el("div", "acts");
    acts.append(button("Edit", () => startEdit(d)), button("Delete", () => deleteDraft(d)));
    return acts;
  }

  function editor(d) {
    const acts = el("div", "acts");
    acts.append(button("Save", () => saveEdit(d), "btn pri"), button("Cancel", () => {
      S.edit = null;
      render();
    }));
    return [fields.edit, acts];
  }

  function publishedText(text, message) {
    const node = el("div", "text comment-markdown");
    node.dataset.message = message;
    commentMarkdown.render(node, text);
    return node;
  }

  // A published comment as a small chat: the comment, its replies, the
  // person's decision and unsent replies, and what can be done next.
  function thread(it) {
    const c = it.c;
    const out = [];
    const head = el("div", "msg");
    const bd = el("div", "bd");
    const who = el("span", "who", c.by_agent ? "Agent" : c.author);
    who.append(el("span", "when", when(c.created_at)));
    bd.append(who, publishedText(c.text, c.n));
    const notes = [];
    const history = pinMarks.historyText(c.pin_history);
    if (history) notes.push(history);
    // Its spot not found in a picture that changed: one note says both.
    else if (page.unsure?.has(it.key)) notes.push("picture changed: the spot may have moved");
    // With the agent, the replaced file is its answer, not news.
    else if (c.before_replace && !c.agent) notes.push("written before the file was replaced");
    if (lost(it)) notes.push(page.off ? `on ${where(it)}` : `${lostText(it)} · ${where(it)}`);
    if (notes.length) bd.append(el("span", `st${lostClass(it)}`, notes.join(" · ")));
    // On a picture: what was under the pin then, when the file has changed
    // since or the pin is not drawn on what is shown (spots.js).
    if (c.anchor?.spot && typeof spots !== "undefined" && (c.before_replace || lost(it))) {
      const then = el("span", "spot-then");
      const picture = spots.draw(c.anchor, 96);
      picture.setAttribute("role", "img");
      picture.setAttribute("aria-label", "What was under the pin when the comment was written");
      then.append(picture, el("span", "", "Under the pin then"));
      bd.append(then);
    }
    if (c.approved_by) bd.append(el("span", "ref", `✓ Approved by ${c.approved_by}`));
    else if (c.rejected_by) bd.append(el("span", "ref", `✕ Rejected by ${c.rejected_by}`));
    else if (model.proposalCanApprove(c)) bd.append(el("span", "ref", "Awaiting approval"));
    else if (it.pend) bd.append(el("span", "ref", "Awaiting approval · not sent to the agent"));
    head.append(miniPin(it), bd);
    out.push(head);
    const earlier = model.earlierAccept(c.n);
    if (earlier?.accept_replies === 0) out.push(el("p", "note", "Accept was drafted before the latest reply."));
    let answerNumber = 0;
    for (const [i, r] of c.replies.entries()) {
      const m = el("div", `msg${!r.mine && !r.agent ? " colleague-reply" : ""}`);
      const rb = el("div", "bd");
      const rw = el("span", "who", r.agent ? "Agent" : r.mine ? "You" : r.author);
      rw.append(el("span", "when", when(r.created_at)));
      rb.append(rw, publishedText(r.text, `${c.n}:${i}`));
      if (r.agent && ++answerNumber === earlier?.accept_replies) {
        rb.append(el("span", "ref", "Accept drafted for this reply"));
      }
      const av = r.agent ? el("span", "ai") : el("span", `av${r.mine ? " own" : ""}`, model.initial(r.author));
      if (r.agent) av.append(mark("star"));
      m.append(av, rb);
      out.push(m);
    }
    const dec = decisionOn(c.n);
    if (dec) {
      const line = el("div", "dec");
      const said = { approve: ["✓ Accepted", "goes with your review"], reject: ["✕ Rejected", "goes with your review"],
        accept: ["✓ Accepted", "closes with your review"] }[dec.kind];
      line.append(el("b", dec.kind === "reject" ? "no" : "", said[0]), el("span", "", said[1]));
      if (!archived) line.append(button("Undo", () => undoDecision(dec), "undo"));
      out.push(line);
    }
    for (const d of repliesOn(c.n)) {
      const editing = S.edit === d.id;
      const m = el("div", editing ? "msg unsent editing-draft" : "msg unsent");
      const rb = el("div", "bd");
      const rw = el("span", "who", "Your reply");
      rw.append(el("span", "when", when(d.updated_at)));
      rb.append(rw);
      if (editing) rb.append(...editor(d));
      else {
        rb.append(el("div", "text", d.text));
        if (!archived) rb.append(draftActions(d));
      }
      const av = el("span", "av own", "↩");
      m.append(av, rb);
      out.push(m);
    }
    // Buttons only on the selected comment, and only what fits its state.
    if (!dec && !c.rejected_by && !archived) {
      const acts = el("div", "acts thread-acts");
      if (model.proposalCanApprove(c)) {
        acts.append(button("✓ Accept", () => decide(c, "approve"), "btn pri"));
      } else if (!c.by_agent && it.pend) {
        acts.append(button("✓ Accept", () => decide(c, "approve"), "btn pri"),
          button("✕ Reject", () => decide(c, "reject")));
      } else if (!c.by_agent && (c.agent === "done" || c.agent === "wrote") && !repliesOn(c.n).length) {
        acts.append(button("✓ Accept", () => decide(c, "accept"), "btn pri"));
      }
      if (acts.children.length) out.push(acts);
    }
    return out;
  }

  function replyPill(it) {
    const c = it.c;
    fields.reply.placeholder = c.by_agent || c.agent ? "Reply to the agent…" : c.mine ? "Add a reply…" : `Reply to ${c.author}…`;
    fields.reply.setAttribute("aria-label", fields.reply.placeholder.replace("…", ""));
    replyFor = c.n;
    const pill = el("div", "pill reply-editor");
    pill.append(fields.reply, replyButton);
    replyButton.disabled = savingReply || !fields.reply.value.trim();
    return pill;
  }

  // A row's second line, with where its pin is when that is not shown.
  function status(it) {
    return model.status(it, draftVersionNote(it) || (lost(it) && !page.off ? lostText(it) : null));
  }

  function row(it, line) {
    const r = el("button", `it${it.draft && S.view !== "finish" ? " dr" : ""}${S.sel === it.key && S.view === "list" ? " cur" : ""}`);
    r.type = "button";
    r.dataset.key = it.key;
    const tx = el("span", "tx");
    tx.append(el("span", "main", (it.anchor ? "" : "About the whole file: ") + it.text));
    const st = el("span", `st${lostClass(it)}`);
    const [lead, rest] = Array.isArray(line) ? line : [null, line];
    if (lead) st.append(lead[0] ? el("b", lead[0], lead[1]) : lead[1], " · ");
    st.append(rest);
    const history = pinMarks.historyText(it.c?.pin_history);
    if (history) st.append(" · ", history);
    tx.append(st);
    r.append(miniPin(it), tx);
    r.addEventListener("click", () => openItem(it.key));
    return r;
  }

  function reviewActions(first, second) {
    const bar = el("div", "foot2 review-actions");
    if (first) { first.dataset.reviewSlot = "first"; bar.append(first); }
    if (second) { second.dataset.reviewSlot = "second"; bar.append(second); }
    return bar;
  }

  function reviewVersion() {
    const version = sheet.dataset.version;
    if (!version || !S.reviewState) return [];
    const note = el("p", "note");
    const link = el("a", "review-summary-link", "Reviewed version");
    link.href = `/a/${artifact}/versions/${version}`;
    link.target = "_blank";
    link.rel = "noopener noreferrer";
    note.append(link);
    return [note];
  }

  function finishBar(count) {
    if (S.reopenId && !count && !fields.general.value.trim()) {
      const reopen = button(reopening ? "Reopening…" : "Reopen review", reopenReview, "btn pri");
      reopen.disabled = reopening;
      reopen.setAttribute("aria-busy", String(reopening));
      return reviewActions(null, reopen);
    }
    // On content that takes no pins the general comment is the way to start.
    const start = !items().length && (!pinType || page.off);
    const preview = button(count ? `Review drafts · ${count}` : "General comment…",
      () => openFinish("finish"), count || start ? "btn pri" : "btn");
    preview.dataset.reviewTrigger = "finish";
    const close = canFinishReview()
      ? button("Finish review…", () => openFinish("close")) : null;
    if (close) close.dataset.reviewTrigger = "close";
    const reopen = S.reopenId ? button(reopening ? "Reopening…" : "Reopen review", reopenReview) : null;
    if (reopen) reopen.disabled = reopening;
    return reviewActions(close || reopen, preview);
  }

  function reviewResultNote() {
    if (finishPending()) return el("p", "note", "Closing review…");
    const state = S.reviewState || "";
    const final = /^ready:([A-Za-z0-9_-]{1,1024})$/.exec(state);
    const notes = /^(?:closable|open|pending):(notes|updating)(?::([A-Za-z0-9_-]{1,1024}))?$/.exec(state);
    const pending = state === "pending" || state.startsWith("pending:");
    const id = final?.[1] || notes?.[2];
    const text = final ? "Review finished. " : pending ? "Review finished. The outcome is pending. "
      : notes?.[1] === "updating" ? "Review notes update pending. " : "";
    if (!id) return text ? el("p", "note", text.trimEnd()) : null;
    const note = el("p", "note", text);
    const link = el("a", "review-summary-link", "Read review notes");
    link.href = `https://docs.google.com/document/d/${id}/edit`;
    link.target = "_blank";
    link.rel = "noopener noreferrer";
    note.append(link);
    return note;
  }

  // --- Pins ----------------------------------------------------------------------
  // What is drawn: the listed items with a pin here, and the new draft's spot.
  function pinList() {
    const shown = items().filter((it) => pinnable(it.anchor) && !draftVersionNote(it)).map((it) => ({
      key: it.key, label: it.label, anchor: it.anchor, tone: it.tone, fill: it.fill, badge: it.badge,
      history: it.c?.pin_history, replaced: model.beforeReplace(it, fileAt),
      lit: S.sel === it.key && (S.view === "item"
        || (S.view === "list" && (desk.matches || S.pos !== "strip"))),
    }));
    if (S.compose && pinnable(S.compose.anchor) && (!sheet.dataset.version || S.compose.version === sheet.dataset.version)) {
      shown.push({ key: "new", label: "", anchor: S.compose.anchor, tone: "own", fill: "line", badge: "", lit: true });
    }
    return shown;
  }

  // A tap on a pin opens its item. On a phone with the list open, its row
  // lights up and comes into view instead, and the sheet stays. On the new
  // draft's pin, its field.
  function tapPin(key) {
    if (historyOpen() || !panelOpen()) return;
    if (key !== "new" && itemOf(key) && protectRetainedCompose()) return;
    if (key === "new") {
      if (S.compose) {
        if (S.view !== "compose" || S.pos === "strip") go("compose", "m");
        fields.compose.focus({ preventScroll: true });
      }
      return;
    }
    if (!itemOf(key)) return;
    if (desk.matches) {
      const fromFrame = frame && document.activeElement === frame;
      if (openItem(key) && fromFrame) {
        body.querySelector('.fold[aria-label="Close comments"]')?.focus({ preventScroll: true });
      }
      return;
    }
    if (S.view === "list" && S.pos !== "strip") {
      if (S.compose) dropCompose(false);
      S.sel = key;
      render();
      showRow(key);
    } else openItem(key);
  }

  function showRow(key) {
    const r = body.querySelector(`.it[data-key="${CSS.escape(key)}"]`);
    if (r) r.scrollIntoView({ block: "nearest" });
  }

  // Whether a typed reply or edit kept the comment when the pins were last
  // sent to the frame.
  let kept = false;
  // Drawn over the image or in the page's frame by comments-pins.js.
  // render(), canPin() and lost() read `page`, which exists only from this
  // line on: nothing above it may call render() while the script first runs.
  const { page, drawPins, fitPins, reveal, revealSoon, syncPicking } = commentsPins({
    pinType, image, imageBox, imageLink: $("image-link"), pinLayer, frame,
    pins: () => historyOpen() || !panelOpen() ? [] : pinList(),
    picking: () => !historyOpen() && placing() && (!dialog || dialog.hidden),
    onPin: tapPin,
    onSpot: place,
    onEscape: escape,
    onToggle: () => {
      if (!dialog || dialog.hidden) setPanel(!panelOpen());
    },
    desktop: desk,
    onBlank: () => { if (!historyOpen()) blank(); },
    // What the frame was last told is kept, see keptChanged.
    hold: () => { kept = keeps(); return !kept; },
    // The list and the item say which spots were not found; a field being
    // typed in is not redrawn for that.
    onChange: (spotsOnly) => {
      if (!spotsOnly || !Object.values(fields).includes(document.activeElement)) render();
    },
  });

  // Settings (menu-dialogs.js) changed how pins look: drawn again, and the
  // page's frame told.
  document.addEventListener("aa:look", () => drawPins());
  let foldedBeforeHistory = null;
  document.addEventListener("aa:history", (event) => {
    if (historyOpen()) {
      foldedBeforeHistory = panelIsFolded();
      foldPanel(false);
      document.body.classList.remove("commenting");
      drawPins();
      syncPicking();
      return;
    }
    if (foldedBeforeHistory !== null && desk.matches) foldPanel(foldedBeforeHistory);
    foldedBeforeHistory = null;
    render();
    if (event.detail?.openLatest) showNewFile();
    else armRefreshRetry();
  });

  // --- Navigation ------------------------------------------------------------------
  // Every view opens at its intrinsic middle height.
  const DEFAULT_POS = { list: "m", item: "m", compose: "m", finish: "m", close: "m" };

  function go(view, pos) {
    S.low = false;
    S.view = view;
    if (!desk.matches) S.pos = pos || DEFAULT_POS[view];
    if (view !== "item") S.edit = null;
    render();
    // Back on the list, the lit row is brought into view.
    if (view === "list" && S.sel) requestAnimationFrame(() => showRow(S.sel));
  }

  function unselect() {
    S.sel = null;
    S.edit = null;
    if (S.view === "item") S.view = "list";
  }

  // A new draft kept when comments were closed stays protected when they
  // open again, also after leaving full screen or changing the viewport.
  function protectRetainedCompose() {
    if (!S.compose?.retained || !fields.compose.value) return false;
    if (desk.matches && !panelOpen()) setPanel(true);
    if (S.view !== "compose" || (!desk.matches && S.pos === "strip")) go("compose", "m");
    fields.compose.focus({ preventScroll: true });
    toast("Save or discard the draft first");
    return true;
  }

  function openItem(key) {
    if (protectRetainedCompose()) return;
    // An edit with typed changes is not dropped by moving to another item.
    const replied = key === `c${replyFor}`;
    if (!replied && replyFirst()) return;
    if (S.edit && S.sel !== key) {
      const d = draftById(S.edit);
      if (d && fields.edit.value !== d.text) {
        toast("Save or cancel the edit first");
        return;
      }
    }
    if (S.compose) dropCompose(false);
    if (S.sel !== key) S.edit = null;
    if (!replied) fields.reply.value = "";
    S.sel = key;
    // Entering one item: the list's order is kept while stepping.
    if (S.view !== "item" || !S.order) S.order = ordered().map((i) => i.key);
    const opened = itemOf(key);
    if (document.visibilityState === "visible" && opened && opened.c) markSeen(opened.c);
    // One comment: the sheet fits it. Pulled up with the others under it,
    // it keeps its height and the chosen one comes to the top.
    const keep = S.view === "item" && (S.pos === "f");
    go("item", keep ? S.pos : "m");
    if (keep) body.scrollTop = 0;
    else toChatEnd();
    revealSoon(key);
    return true;
  }

  // A typed reply stays with its comment: nothing else opens and no new
  // comment starts before it is sent or cleared. Where its field is not in
  // view, its comment opens, unless that would drop the text of a new draft.
  function replyFirst() {
    const key = `c${replyFor}`;
    if (!fields.reply.value.trim() || !itemOf(key)) return false;
    if (S.view !== "item" && !(S.compose && fields.compose.value.trim())) {
      openItem(key);
      fields.reply.focus({ preventScroll: true });
    }
    toast("Send or clear the reply first");
    return true;
  }

  // At middle height a comment's chat shows its end: the message being answered sits
  // right above the reply field.
  function toChatEnd() {
    const it = itemOf(S.sel);
    if (!desk.matches && S.view === "item" && S.pos === "m" && it && !it.draft) body.scrollTop = body.scrollHeight;
  }

  // The items in the order kept for one item, or the list's.
  const inOrder = () => (S.order ? keptOrder(S.order) : ordered());

  function step(by) {
    const all = inOrder();
    if (!all.length) return;
    const at = all.findIndex((i) => i.key === S.sel);
    openItem(all[(at + by + all.length) % all.length].key);
  }

  // Back to the strip on a phone, to the list on a computer.
  function fold() {
    // A typed reply would be left without its comment, and the next item
    // would refuse to open: it is sent or cleared first.
    const editing = S.edit && draftById(S.edit);
    const dirty = editing && fields.edit.value !== editing.text;
    if (fields.reply.value.trim() || dirty) {
      toast(dirty ? "Save or cancel the edit first" : "Send or clear the reply first");
      render();
      return;
    }
    const restoreFocus = sheet.contains(document.activeElement);
    S.sel = null;
    S.edit = null;
    S.view = "list";
    S.pos = "strip";
    S.low = false;
    render();
    if (desk.matches) return;
    if (restoreFocus) focusFoldTarget();
    remindDrafts();
  }

  function focusFoldTarget() {
    const target = stripText.getClientRects().length ? stripText : $("float-button");
    if (target && target.getClientRects().length) target.focus({ preventScroll: true });
  }

  // A typed reply or a changed edit keeps the selected comment.
  function keeps() {
    const editing = S.edit && draftById(S.edit);
    return Boolean(fields.reply.value.trim() || (editing && fields.edit.value !== editing.text));
  }

  // A tap on the content while one comment is open lets go of it: on a
  // phone the sheet folds, on a computer the panel shows the list. With a
  // reply typed or an edit changed it does nothing, quietly: the person may
  // only be reading the page, and the page then gets its taps (the frame is
  // told not to hold them).
  function blank() {
    if (!panelOpen() || placing() || sending || !S.sel || keeps()) return;
    fold();
  }

  // --- The name --------------------------------------------------------------------
  let afterName = null;
  function askName(then) {
    afterName = then;
    dialog.hidden = false;
    syncPicking();
    nameInput.focus();
  }

  function closeName(value) {
    dialog.hidden = true;
    const then = afterName;
    afterName = null;
    if (value === null) {
      const target = finishButton && finishButton.isConnected && !finishButton.disabled
        ? finishButton : body.querySelector(".handle") || stripText;
      if (!target.hasAttribute("tabindex") && target !== finishButton) target.tabIndex = -1;
      target.focus({ preventScroll: true });
      syncPicking();
      return;
    }
    name = cleanName(value);
    storage.set(NAME_KEY, name);
    syncPicking();
    if (then) then();
  }

  $("name-form")?.addEventListener("submit", (e) => {
    e.preventDefault();
    closeName(nameInput.value);
  });
  $("name-skip")?.addEventListener("click", () => closeName(""));
  // The name changed in Settings (menu-dialogs.js): for the next drafts.
  document.addEventListener("aa:name", (e) => {
    const value = e.detail && e.detail.name;
    if (workspaceAuthor || typeof value !== "string") return;
    name = cleanName(value);
    storage.set(NAME_KEY, name);
  });
  dialog?.addEventListener("click", (e) => { if (e.target === dialog) closeName(null); });

  // --- Open and closed -------------------------------------------------------------
  // A new draft with text waits for comments to open again; an empty field,
  // often a tap that missed, goes.
  function keepCompose() {
    if (!S.compose) return;
    if (fields.compose.value.trim()) { S.compose.retained = true; return; }
    dropCompose(true);
    if (S.view === "compose") S.view = "list";
  }

  const panelOpen = () => desk.matches ? !panelIsFolded() : S.pos !== "strip" || S.low;
  // A tap on the content places a comment: whenever comments are open,
  // except over one comment, where it closes that one (see blank), and
  // while a review is being sent, whose answer brings the list.
  const placing = () => panelOpen() && S.view !== "item" && !archived && !sending && !finishPending() && canPin();
  function paintPlacing() {
    document.body.classList.toggle("commenting", placing());
    syncPicking();
  }

  function setPanel(open, focusStrip = false, quiet = false) {
    if (historyOpen()) { if (desk.matches) foldPanel(!open); return; }
    const restoreFocus = !open && (focusStrip || sheet.contains(document.activeElement));
    const closes = !open && panelOpen();
    if (!open) keepCompose();
    else if (undoAction === reviewDrafts) hideToast();
    S.low = false;
    if (desk.matches) foldPanel(!open);
    else if (!open) S.pos = "strip";
    else if (S.pos === "strip") S.pos = DEFAULT_POS[S.view];
    render();
    if (restoreFocus && !desk.matches) focusFoldTarget();
    if (closes && !quiet) remindDrafts();
  }

  // Full screen has no strip to show unsent drafts, so closing comments
  // there says it once. Another message with an action is not replaced.
  function remindDrafts() {
    const drafts = reviewCount();
    if (!drafts || archived || finishPending() || undoAction || !document.body.classList.contains("full")) return;
    toast(`${draftsText(drafts)}, not sent yet`, { undo: reviewDrafts, label: "Review drafts" });
  }
  function reviewDrafts() {
    setPanel(true);
    openFinish("finish");
  }

  const coarsePointer = matchMedia("(pointer: coarse)");
  const desktopComposeKeys = () => desk.matches && !coarsePointer.matches;
  toggle.addEventListener("click", () => setPanel(!panelOpen()));

  // --- Desktop panel handle: visibility and width ------------------------------
  const panelIsFolded = () => document.body.classList.contains("comments-folded");
  const panelStyle = document.body.style;
  const preferredWidth = "--panel-preferred";
  const collapseZone = 32;
  const widthOfPanel = () => Math.round(visibleSheet().getBoundingClientRect().width);
  const setPanelWidth = (width) => panelStyle.setProperty(preferredWidth, `${width}px`);
  let panelDrag = null;
  let skipPanelClick = false;

  panelHandle.addEventListener("pointerdown", (e) => {
    if (!e.isPrimary || e.button !== 0 || !desk.matches) return;
    skipPanelClick = false;
    if (panelIsFolded()) return;
    panelDrag = { id: e.pointerId, start: e.clientX, width: widthOfPanel(),
      previous: panelStyle.getPropertyValue(preferredWidth), moved: false };
    panelHandle.setPointerCapture(e.pointerId);
  });
  const atPanelEdge = (x) => stage.getBoundingClientRect().right - x <= collapseZone;
  function dragPanelTo(x) {
    if (!panelDrag.moved && Math.abs(x - panelDrag.start) < 4) return;
    panelDrag.moved = true;
    stage.classList.add("panel-resizing");
    stage.classList.toggle("panel-snap", atPanelEdge(x));
    setPanelWidth(panelDrag.width + panelDrag.start - x);
  }
  panelHandle.addEventListener("pointermove", (e) => {
    if (panelDrag?.id === e.pointerId) dragPanelTo(e.clientX);
  });
  function finishPanelDrag(cancel, x) {
    const drag = panelDrag;
    if (!drag) return;
    if (!cancel) dragPanelTo(x);
    panelDrag = null;
    stage.classList.remove("panel-resizing", "panel-snap");
    if (panelHandle.hasPointerCapture(drag.id)) panelHandle.releasePointerCapture(drag.id);
    if (!drag.moved) return;
    skipPanelClick = true;
    const fold = !cancel && atPanelEdge(x);
    if (cancel || fold) {
      if (drag.previous) panelStyle.setProperty(preferredWidth, drag.previous);
      else panelStyle.removeProperty(preferredWidth);
    } else setPanelWidth(widthOfPanel());
    if (fold) setPanel(false);
  }
  panelHandle.addEventListener("pointerup", (e) => {
    if (panelDrag?.id === e.pointerId) finishPanelDrag(false, e.clientX);
  });
  for (const event of ["pointercancel", "lostpointercapture"]) {
    panelHandle.addEventListener(event, (e) => {
      if (panelDrag?.id === e.pointerId) finishPanelDrag(true);
    });
  }
  desk.addEventListener("change", () => finishPanelDrag(true));
  panelHandle.addEventListener("click", (e) => {
    if (!desk.matches || (skipPanelClick && e.detail !== 0)) return;
    setPanel(!panelOpen());
  });
  panelHandle.addEventListener("keydown", (e) => {
    if (e.key === "Escape" && panelDrag) { e.preventDefault(); finishPanelDrag(true); return; }
    if (!desk.matches || panelDrag || panelIsFolded() || e.altKey || e.ctrlKey || e.metaKey || e.shiftKey) return;
    if (e.key !== "ArrowLeft" && e.key !== "ArrowRight") return;
    e.preventDefault();
    setPanelWidth(widthOfPanel() + (e.key === "ArrowLeft" ? 24 : -24));
    setPanelWidth(widthOfPanel());
  });
  panelHandle.hidden = false;

  // --- A new draft -----------------------------------------------------------------
  function place(anchor) {
    if (historyOpen() || !placing()) return;
    if (sheet.dataset.version && !pinVersion) return; // The previous file may still be visible during Show.
    if (S.compose) {
      // Moving the spot keeps what is typed.
      S.compose.anchor = anchor;
      S.compose.version = pinVersion;
      if (S.view !== "compose" || S.pos === "strip") go("compose", "m");
      else drawPins();
    } else {
      if (replyFirst()) return;
      S.compose = { anchor, version: pinVersion };
      S.sel = null;
      go("compose", "m");
    }
    fields.compose.focus({ preventScroll: true });
    revealSoon("new");
  }

  // Drops the new draft; typed text comes back with Undo unless `quiet`.
  function dropCompose(quiet) {
    const kept = { compose: S.compose, text: fields.compose.value };
    S.compose = null;
    fields.compose.value = "";
    if (quiet || (!kept.text.trim() && !(kept.compose.retained && kept.text))) return;
    const restore = () => {
      const editing = S.edit && draftById(S.edit);
      if (kept.compose.retained && ((S.compose && fields.compose.value) || fields.reply.value ||
          (editing && fields.edit.value !== editing.text) || fields.general.value)) {
        toast("Save or discard your changes first", { undo: restore });
        return;
      }
      S.compose = kept.compose;
      fields.compose.value = kept.text;
      if (desktopPanel() && document.body.classList.contains("comments-folded")) foldPanel(false);
      go("compose", "m");
      fields.compose.focus({ preventScroll: true });
    };
    toast("Draft discarded", { undo: restore });
  }

  // The server refused the name (one kept from an older version, say): it
  // is forgotten and asked again; the text stays where it is.
  function nameRefused(e) {
    if (workspaceAuthor || !e.nameRejected) return false;
    nameInput.value = name || nameInput.value;
    name = null;
    try { localStorage.removeItem(NAME_KEY); } catch { /* not kept anyway */ }
    toast("That name cannot be used. Give another one.", { error: true, ms: 6000 });
    return true;
  }

  async function addDraft() {
    const c = S.compose;
    const text = fields.compose.value;
    if (!c || !text.trim() || savingDraft) return false;
    savingDraft = true;
    sendButton.disabled = true;
    try {
      const data = { author: name, text, anchor: c.anchor };
      if (c.anchor && c.version) data.version = c.version;
      const draft = await call("POST", "/drafts", data);
      changed();
      S.drafts.push(draft);
      if (S.compose === c && fields.compose.value !== text) {
        render();
        return true;
      }
      if (S.compose === c) {
        S.compose = null;
        fields.compose.value = "";
      }
      S.view = "list";
      // On a phone the sheet gets out of the way of the next spot, unless
      // comments were closed meanwhile.
      S.low = !desk.matches && panelOpen();
      S.pos = "strip";
      render();
      strip.classList.remove("pulse");
      void strip.offsetWidth;
      strip.classList.add("pulse");
      return true;
    } catch (e) {
      if (!nameRefused(e)) toast(errorCopy(e, "Could not save the draft."), { error: true, ms: 8000 });
      return false;
    } finally {
      savingDraft = false;
      sendButton.disabled = savingDraft || !fields.compose.value.trim();
    }
  }

  // --- Decisions and replies on a published comment ----------------------------------
  // A decision replaces the person's earlier one on the comment (the server
  // does the same); Undo deletes it at once.
  let deciding = false;
  function decisionDraft(c, kind) {
    const draft = { kind, of: c.n };
    if (kind === "accept") draft.accept_replies = c.replies.filter(r => r.agent).length;
    return draft;
  }
  async function decide(c, kind) {
    if (deciding) return;
    deciding = true;
    try {
      const draft = await call("POST", "/drafts", { author: name, ...decisionDraft(c, kind) });
      changed();
      S.drafts = S.drafts.filter((d) => isComment(d) || d.of !== c.n || d.kind === "reply");
      S.drafts.push(draft);
      render();
    } catch (e) {
      if (!nameRefused(e)) toast(errorCopy(e, "Could not save the decision."), { error: true, ms: 8000 });
    } finally {
      deciding = false;
    }
  }

  // Small enough to share a title line: a pill there, a link by a section.
  function acceptAllButton(look = "pill") {
    if (archived || !acceptAllShown()) return null;
    const n = acceptable().length;
    const b = button(look === "pill" ? `✓ All · ${n}` : `Accept all · ${n}`, () => acceptAll(),
      look === "pill" ? "all-pill" : "all-link");
    b.setAttribute("aria-label", `Accept all ${n} waiting`);
    return b;
  }
  // Each becomes an acceptance draft, as if accepted one by one, in one call:
  // the server makes all of them or none. One Undo takes them all back.
  async function acceptAll() {
    if (deciding || sending) return;
    const decisions = acceptable().map(([c, kind]) => decisionDraft(c, kind));
    if (!decisions.length) return;
    deciding = true;
    // A load already on its way would bring the drafts from before.
    changed();
    let made;
    try {
      made = await call("POST", "/drafts/batch", { author: name, decisions });
    } catch (e) {
      if (!nameRefused(e)) toast(errorCopy(e, "Nothing accepted."), { error: true, ms: 8000 });
      return;
    } finally {
      deciding = false;
    }
    changed();
    const replaced = new Set(made.map(d => d.of));
    S.drafts = S.drafts.filter(d => isComment(d) || d.kind === "reply" || !replaced.has(d.of));
    S.drafts.push(...made);
    render();
    const approved = made.filter((d) => d.kind === "approve").length;
    const accepted = made.length - approved;
    toast([accepted && `Accepted ${accepted}`, approved && `approved ${approved}`].filter(Boolean).join(", ")
      .replace(/^a/, "A"), { undo: () => undoAll(made) });
  }

  // Deletes the drafts Accept all made, in one call; one already gone (a
  // review sent meanwhile, say) is skipped by the server.
  async function undoAll(made) {
    if (deciding || sending) {
      toast("Still saving. Try again.", { undo: () => undoAll(made) });
      return;
    }
    const ids = new Set(made.map((d) => d.id));
    deciding = true;
    changed();
    try {
      await call("POST", "/drafts/delete", { ids: [...ids] });
    } catch (e) {
      toast(errorCopy(e, "Not undone."), { error: true, ms: 8000 });
      return;
    } finally {
      deciding = false;
    }
    changed();
    S.drafts = S.drafts.filter((x) => !ids.has(x.id));
    render();
  }

  async function undoDecision(d) {
    try {
      await call("DELETE", `/drafts/${d.id}`);
    } catch (e) {
      if (e.status !== 404) {
        toast(errorCopy(e, "Could not undo the decision."), { error: true, ms: 8000 });
        return;
      }
    }
    changed();
    S.drafts = S.drafts.filter((x) => x.id !== d.id);
    render();
  }

  async function addReply() {
    const n = replyFor;
    const text = fields.reply.value;
    if (n === null || !text.trim() || savingReply) return;
    savingReply = true;
    replyButton.disabled = true;
    try {
      const draft = await call("POST", "/drafts", { author: name, kind: "reply", of: n, text });
      changed();
      S.drafts.push(draft);
      if (replyFor === n && fields.reply.value === text) fields.reply.value = "";
      // Replying means "not yet": an acceptance of the same comment goes.
      const dec = decisionOn(n);
      if (dec && dec.kind === "accept") await undoDecision(dec);
      // Sent: the keyboard goes and Finish review comes back, the usual next
      // step; a tap on the field writes another reply.
      fields.reply.blur();
      render();
      toChatEnd();
    } catch (e) {
      if (!nameRefused(e)) toast(errorCopy(e, "Could not save the reply."), { error: true, ms: 8000 });
    } finally {
      savingReply = false;
      replyButton.disabled = savingReply || !fields.reply.value.trim();
    }
  }

  // --- Editing and deleting a draft -------------------------------------------------
  function startEdit(d) {
    S.edit = d.id;
    fields.edit.value = d.text;
    render();
    fields.edit.focus();
    const end = fields.edit.value.length;
    fields.edit.setSelectionRange(end, end);
  }

  async function saveEdit(d) {
    const id = d.id;
    const text = fields.edit.value;
    if (!text.trim()) {
      toast("Write something, or delete the draft.", { error: true });
      return;
    }
    if (text === d.text) {
      S.edit = null;
      render();
      return;
    }
    try {
      const saved = await call("PATCH", `/drafts/${id}`, { text });
      changed();
      const now = draftById(id);
      if (now) Object.assign(now, saved);
      if (S.edit === id) S.edit = null;
      render();
      toast("Saved");
    } catch (e) {
      toast(errorCopy(e, "Could not save the draft."), { error: true, ms: 8000 });
    }
  }

  // Hidden at once; the DELETE goes when the Undo time ends, so Undo keeps
  // the draft's id and its place. All by id: a reload replaces the objects.
  let deleteUndo = null;
  function deleteDraft(d) {
    const id = d.id;
    flushDeletes();
    changed();
    pending.set(id, setTimeout(() => sendDelete(id), UNDO_MS));
    if (S.sel === `d${id}`) {
      if (desk.matches) { unselect(); render(); } else fold();
    } else {
      render();
    }
    deleteUndo = () => {
      if (!pending.has(id)) return;
      clearTimeout(pending.get(id));
      pending.delete(id);
      changed();
      render();
    };
    toast("Draft deleted", { undo: deleteUndo });
  }

  // True once the draft is gone from the server (or was already).
  async function sendDelete(id, keepalive = false) {
    if (!pending.has(id)) return true;
    clearTimeout(pending.get(id));
    try {
      await call("DELETE", `/drafts/${id}`, undefined, keepalive);
    } catch (e) {
      if (e.status !== 404) {
        // Not deleted: it comes back.
        pending.delete(id);
        changed();
        render();
        toast(errorCopy(e, "Could not delete the draft."), { error: true, ms: 8000 });
        return false;
      }
    }
    pending.delete(id);
    changed();
    S.drafts = S.drafts.filter((x) => x.id !== id);
    render();
    return true;
  }

  // Sends the deletes still waiting for their Undo; true if all went.
  async function flushDeletes(keepalive = false) {
    const waiting = [...pending.keys()];
    if (waiting.length && undoAction && undoAction === deleteUndo) hideToast();
    const sent = await Promise.all(waiting.map((id) => sendDelete(id, keepalive)));
    return sent.every(Boolean);
  }
  window.addEventListener("pagehide", () => { flushDeletes(true); });

  // --- Review publication --------------------------------------------------------
  let finishTimer;
  let reopening = false;

  function setFinishProgress(progress, stagedHere = false) {
    const previous = S.finishRequest;
    S.finishRequest = progress ? { ...progress, until: Date.now() + progress.undo_ms } : null;
    clearTimeout(finishTimer);
    if (progress?.state === "pending") {
      if (previous?.id !== progress.id || previous.state !== "pending") {
        keepCompose();
        S.low = false;
        if (S.view === "close" && (stagedHere || S.submissions.close?.id === progress.id)) {
          fields.finalNote.value = "";
          S.view = "list";
          S.sel = null;
          S.pos = "m";
        }
        if (progress.undo_ms > 0) toast("Review closed", { undo: undoFinish, ms: progress.undo_ms });
      }
      finishTimer = setTimeout(load, progress.undo_ms + 1200);
      return;
    }
    if (previous?.state === "pending" && undoAction === undoFinish) hideToast();
    if (progress?.state === "failed" && (previous?.id !== progress.id || previous.state !== "failed")) {
      restoreFinish(progress.id);
    }
    if (progress?.state === "published" && previous?.state === "pending") reviewFrom = null;
  }

  function applyFinishProgress({ finishProgress, reopenId }) {
    const before = S.finishRequest;
    const beforeReopen = S.reopenId;
    S.reopenId = reopenId || null;
    const match = /^(pending|undone|published|failed):([A-Za-z0-9_-]{22}):(\d{1,5})$/.exec(finishProgress || "");
    const progress = match ? { state: match[1], id: match[2], undo_ms: Number(match[3]) } : null;
    setFinishProgress(progress);
    return before?.state !== progress?.state || before?.id !== progress?.id || beforeReopen !== S.reopenId;
  }

  async function restoreFinish(id) {
    try {
      const saved = await call("GET", `/review/finish/${id}`);
      if (S.finishRequest?.id !== id || saved.state !== "failed") return;
      if (!fields.finalNote.value.trim()) fields.finalNote.value = saved.text || "";
      S.submissions.close = null;
      toast("Could not finish the review. Your drafts and final note are available to retry.", { error: true, ms: 8000 });
      render();
    } catch (e) {
      toast(errorCopy(e, "Could not check the review."), { error: true });
    }
  }

  async function undoFinish() {
    if (!finishPending()) return;
    const { id } = S.finishRequest;
    const path = `/review/finish/${id}`;
    let restored;
    try {
      restored = await call("DELETE", path);
    } catch (e) {
      if (e.status === 0 || e.status >= 500) {
        try {
          const known = await call("GET", path);
          if (known.state === "undone") restored = known;
          else setFinishProgress(known);
        } catch { /* The same Undo remains available until its deadline. */ }
      }
      if (!restored) {
        const remaining = finishPending() ? S.finishRequest.until - Date.now() : 0;
        toast(errorCopy(e, "Could not undo here."), remaining > 0
          ? { undo: undoFinish, ms: remaining, error: true } : { error: true });
        load();
        return;
      }
    }
    changed();
    setFinishProgress(restored);
    S.submissions.close = null;
    if (!fields.finalNote.value.trim()) fields.finalNote.value = restored.text || "";
    const origin = reviewFrom;
    reviewFrom = null;
    // Back to where the review began, unless a reply typed meanwhile keeps its comment.
    S.sel = (fields.reply.value.trim() ? `c${replyFor}` : origin?.sel) || null;
    go(S.sel ? "item" : "list", origin?.pos || "m");
    toast("Review reopened. Drafts restored.");
    load();
  }

  async function reopenReview() {
    if (reopening || !S.reopenId) return;
    reopening = true;
    render();
    try {
      await call("POST", "/review/reopen", { closure: S.reopenId });
      changed();
      S.reopenId = null;
      toast("Review reopened");
    } catch (e) {
      toast(errorCopy(e, "Could not reopen the review."), { error: true });
    } finally {
      reopening = false;
      await load();
    }
  }

  async function openFinish(view, trigger = view) {
    if (sending || finishPending()) return;
    const from = S.view === "item" && trigger !== "strip" ? "item" : "list";
    if (from === "item" && keeps()) {
      fields.reply.focus({ preventScroll: true });
      toast("Send or clear the reply first");
      return;
    }
    const pos = S.pos;
    // What is typed for a new draft is added first, not lost.
    if (S.compose && fields.compose.value.trim()) {
      if (!(await addDraft())) return;
    } else if (S.compose) {
      dropCompose(true);
    }
    reviewFrom = { from, pos, trigger, sel: from === "item" ? S.sel : null };
    go(view, "m");
    const heading = body.querySelector(".handle");
    if (heading) { heading.tabIndex = -1; heading.focus({ preventScroll: true }); }
  }

  function returnFromReview() {
    if (sending) return;
    const { from, pos, trigger } = reviewFrom || { from: "list", pos: "m", trigger: "finish" };
    reviewFrom = null;
    go(from, pos);
    const origin = trigger === "strip" ? strip.querySelector("button")
      : foot.querySelector(`[data-review-trigger="${trigger}"]`);
    (origin || body.querySelector(".handle button") || toggle).focus({ preventScroll: true });
  }

  async function finish(closing) {
    if (sendBlocked(closing)) return;
    // Not while a decision is on its way: the review would go without it.
    if (deciding) {
      toast("Still saving your decisions. Try again.");
      return;
    }
    if (name === null) {
      if (dialog.hidden) askName(() => finish(closing));
      return;
    }
    const area = closing ? fields.finalNote : fields.general;
    const version = S.reviewState && sheet.dataset.version;
    sending = true;
    area.readOnly = true;
    paintSubmission(closing);
    paintPlacing();
    try {
      if (!(await flushDeletes())) {
        // A draft meant to go would be published: nothing goes, the text stays.
        const message = sessionChanged
          ? errorCopy(new ApiError(409, "workspace_session_changed"), "Could not delete a draft.")
          : "Could not delete a draft. Try again.";
        toast(message, { error: true, ms: 8000 });
        return;
      }
      const general = area.value;
      const payload = { author: name || "" };
      // Omitted when empty: the review is then the drafts alone.
      if (general.trim()) payload.text = general;
      if (S.toAgent && !closing) payload.agent = true;
      if (S.reviewState && version) {
        const kind = closing ? "close" : "finish";
        const scope = JSON.stringify([version, payload]);
        if (S.submissions[kind]?.scope !== scope) S.submissions[kind] = { id: newRandomId(), scope };
        payload.submission = { id: S.submissions[kind].id, version, close: closing };
        if (closing) payload.undo = true;
      }
      const drafts = liveDrafts();
      const onlyProposalApprovals = !general.trim() && drafts.length > 0 && drafts.every((d) =>
        d.kind === "approve" && S.comments.some((c) => c.n === d.of && c.by_agent));
      const sent = S.toAgent && !onlyProposalApprovals && !closing;
      const made = await call("POST", "/review", payload);
      if (closing && !Array.isArray(made)) {
        S.submissions.close = null;
        changed();
        setFinishProgress(made, true);
        if (made.state === "published" && area.value === general) {
          area.value = "";
          S.sel = null;
          S.view = "list";
        }
        render();
        load();
        return;
      }
      if (!closing) S.toAgent = true;
      S.submissions[closing ? "close" : "finish"] = null;
      if (closing) S.reviewState = S.reviewState?.replace(/^closable/, "pending") || "pending";
      reviewFrom = null;
      changed();
      // The comments it made or touched take their new state; accepted ones
      // are closed and leave.
      const byN = new Map(made.map((c) => [c.n, c]));
      const accepted = new Set(liveDrafts().filter((d) => d.kind === "accept").map((d) => d.of));
      S.comments = [...S.comments.filter((c) => !accepted.has(c.n)).map((c) => byN.get(c.n) || c),
        ...made.filter((c) => !S.comments.some((o) => o.n === c.n))];
      S.drafts = [];
      if (area.value === general) area.value = "";
      S.low = false;
      S.compose = null;
      S.sel = null;
      S.view = "list";
      S.pos = "strip";
      render();
      toast(closing ? "Review closed" : sent ? "Review sent to the agent" : "Review published");
      // The server's word on what each comment is now (an acceptance it
      // dropped, say).
      load();
    } catch (e) {
      const id = closing && S.submissions.close?.id;
      if (id && (e.status === 0 || e.status >= 500)) {
        await load();
        if (S.finishRequest?.id === id && ["pending", "published"].includes(S.finishRequest.state)) return;
      }
      if (!nameRefused(e)) toast(errorCopy(e, closing ? "Could not finish the review." : "Could not publish comments."),
        { error: true, ms: 8000 });
      // The drafts on the server may differ now (one gone, say).
      load();
    } finally {
      sending = false;
      area.readOnly = false;
      paintPlacing();
      if (finishButton?.isConnected) paintSubmission(S.view === "close");
    }
  }

  // --- Fields ------------------------------------------------------------------
  fields.compose.addEventListener("input", () => {
    growWhileTyping(fields.compose);
    sendButton.disabled = savingDraft || !fields.compose.value.trim();
  });
  // The frame holds back a tap only while the comment would let go: told
  // again when typing changes that.
  const keptChanged = () => {
    const now = keeps();
    if (now !== kept) { kept = now; drawPins(); }
  };
  fields.edit.addEventListener("input", () => { growWhileTyping(fields.edit); keptChanged(); });
  // While a reply is typed, Finish review steps aside: no tap meant for the
  // send arrow lands on it.
  fields.reply.addEventListener("focus", () => {
    foot.classList.add("typing");
    toChatEnd();
  });
  fields.reply.addEventListener("blur", () => foot.classList.remove("typing"));
  // The send arrow keeps the focus in the field: nothing moves under the
  // finger, and the keyboard stays up.
  replyButton.addEventListener("mousedown", (e) => e.preventDefault());
  fields.reply.addEventListener("input", () => {
    growWhileTyping(fields.reply);
    keptChanged();
    replyButton.disabled = savingReply || !fields.reply.value.trim();
  });
  // Enter sends only with a hardware keyboard. On a touch screen the
  // keyboard's Enter is a new line, as in the draft's own editor; the send
  // arrow and Add send.
  const sendsOnEnter = (e) => e.key === "Enter" && !e.shiftKey && !e.isComposing
    && !coarsePointer.matches;
  fields.reply.addEventListener("keydown", (e) => {
    if ((desk.matches && e.key === "Enter" && (e.ctrlKey || e.metaKey) && !e.isComposing && !e.repeat)
        || (!desk.matches && sendsOnEnter(e))) {
      e.preventDefault();
      addReply();
    }
  });
  fields.general.addEventListener("input", () => {
    growWhileTyping(fields.general);
    const done = finishButton;
    if (done && done.isConnected) done.disabled = sendBlocked(false);
  });
  fields.finalNote.addEventListener("input", () => growWhileTyping(fields.finalNote));
  fields.compose.addEventListener("keydown", (e) => {
    if (e.key !== "Enter" || e.defaultPrevented || e.isComposing || e.keyCode === 229) return;
    if (!desk.matches) {
      if (sendsOnEnter(e)) { e.preventDefault(); addDraft(); }
      return;
    }
    if (e.altKey) return;
    if (e.ctrlKey || e.metaKey) {
      // Browsers do not consistently insert a newline for the modified key.
      // Use the editor's native undo stack where insertText is supported.
      e.preventDefault();
      const field = fields.compose;
      const start = field.selectionStart, end = field.selectionEnd;
      if (field.value.length - (end - start) >= field.maxLength) return;
      if (!document.execCommand?.("insertText", false, "\n")) {
        field.setRangeText("\n", start, end, "end");
        field.dispatchEvent(new InputEvent("input", { bubbles: true, inputType: "insertLineBreak" }));
      }
    } else if (!e.shiftKey && !coarsePointer.matches) {
      e.preventDefault();
      if (!e.repeat) addDraft();
    }
  });
  fields.edit.addEventListener("keydown", (e) => {
    if (e.key === "Enter" && (e.ctrlKey || e.metaKey)) {
      e.preventDefault();
      const d = draftById(S.edit);
      if (d) saveEdit(d);
    }
  });

  // --- The sheet: tap and drag -------------------------------------------------------
  // The drag itself is in sheet-drag.js; resize without changing the active view.
  const drag = sheetDrag({
    sheet, strip, grip, desk,
    pos: () => S.pos,
    open() { setPanel(true); },
    // A drag changes the height only: what the sheet shows stays.
    snap(best) {
      if (best === "strip") setPanel(false);
      else go(S.view, best);
    },
    // A tap on the grip steps the height and keeps the view. A tap on the
    // title line does the same on the list; on one comment it goes back to
    // the list; on a new draft's caption or the Finish title it does nothing.
    tap(onGrip) {
      if (!onGrip) {
        if (S.view === "item") { go("list", "m"); return; }
        if (S.view !== "list") return;
      }
      go(S.view, S.pos === "m" ? "f" : "m");
    },
  });

  stripText.setAttribute("role", "button");
  stripText.tabIndex = 0;
  stripText.addEventListener("keydown", (e) => {
    if (e.key === "Enter" || e.key === " ") {
      e.preventDefault();
      stripText.click();
    }
  });
  grip.addEventListener("keydown", (e) => {
    if (e.key === "Enter" || e.key === " ") {
      e.preventDefault();
      go(S.view, S.pos === "m" ? "f" : "m");
    }
  });
  strip.addEventListener("click", (e) => {
    if (e.target.closest("button") || drag.dragged()) return;
    setPanel(true);
    if (e.detail === 0) {
      const target = desk.matches ? body.querySelector(".handle") : grip;
      if (target) { if (desk.matches) target.tabIndex = -1; target.focus({ preventScroll: true }); }
    }
  });

  // --- Keys, resizes, coming back ---------------------------------------------------
  function escape() {
    if (historyOpen()) return;
    if (dialog && !dialog.hidden) closeName(null);
    else if (!panelOpen()) return;
    else if (S.view === "compose" && S.compose && !fields.compose.value.trim()) {
      // The empty field of a tap that missed: back to the list.
      dropCompose(true);
      go("list");
      (body.querySelector(".handle button") || toggle).focus({ preventScroll: true });
    } else if (desk.matches || S.low || S.view === "compose" || keeps()) setPanel(false, true);
    else if (S.edit) {
      S.edit = null;
      render();
    } else {
      fold();
      if (S.pos === "strip") focusFoldTarget();
    }
  }
  document.addEventListener("keydown", (e) => {
    if (dialog && !dialog.hidden && e.key === "Tab") {
      const controls = [...dialog.querySelectorAll("input, button")].filter((el) => !el.disabled);
      const i = controls.indexOf(document.activeElement);
      if (i < 0 || (e.shiftKey && i === 0) || (!e.shiftKey && i === controls.length - 1)) {
        e.preventDefault();
        controls[e.shiftKey ? controls.length - 1 : 0].focus();
      }
    }
    if (e.key === "Escape" && !e.defaultPrevented && !e.isComposing) escape();
  });

  if (typeof ResizeObserver !== "undefined") {
    new ResizeObserver(() => {
      dockToast();
      document.dispatchEvent(new CustomEvent("aa:sheet"));
    }).observe(sheet);
  }

  // Some mobile browsers resize only the visual viewport for the keyboard.
  // Ignore pinch zoom, and remove the override when returning to desktop.
  const visual = window.visualViewport;
  let visualFrame = 0;
  function syncVisualHeight() {
    const usable = visual && !desk.matches && Math.abs(visual.scale - 1) < 0.01;
    const height = usable ? Math.round(visual.height) : 0;
    if (height > 0) document.body.style.setProperty("--visual-height", `${height}px`);
    else document.body.style.removeProperty("--visual-height");
    document.body.classList.toggle("visual-compact", height > 0 && height <= 400);
    cancelAnimationFrame(visualFrame);
    const area = document.activeElement;
    if (height && Object.values(fields).includes(area)) {
      visualFrame = requestAnimationFrame(() => {
        if (document.activeElement !== area || !typingAtEnd(area)) return;
        const scroller = area.closest(".sbody, .sfoot");
        const room = Math.min(visual.offsetTop + visual.height, scroller.getBoundingClientRect().bottom);
        const areaBox = area.getBoundingClientRect();
        const covered = areaBox.bottom - room;
        if (covered > 1) scroller.scrollTop += covered / (areaBox.height / area.offsetHeight || 1);
        area.scrollTop = area.scrollHeight;
      });
    }
  }
  if (visual) visual.addEventListener("resize", syncVisualHeight);
  window.addEventListener("resize", syncVisualHeight);
  desk.addEventListener("change", syncVisualHeight);
  syncVisualHeight();

  // The keyboard or a turned phone resizes the page: the pin being written
  // about stays in sight above the sheet.
  let resizeFrame = 0;
  window.addEventListener("resize", () => {
    cancelAnimationFrame(resizeFrame);
    resizeFrame = requestAnimationFrame(() => {
      fitPins();
      dockToast();
      if (S.compose) reveal("new");
      else if (S.view === "item" && S.sel) {
        reveal(S.sel);
        if (document.activeElement === fields.reply) toChatEnd();
      }
    });
  });
  desk.addEventListener("change", () => {
    if (historyOpen()) { foldPanel(false); return; }
    const wasOpen = document.body.classList.contains("comments-open");
    S.low = false;
    foldPanel(desk.matches && !wasOpen);
    if (!desk.matches) {
      if (!wasOpen) S.pos = "strip";
      else if (S.pos === "strip") S.pos = DEFAULT_POS[S.view];
    }
    render();
  });
  // Others may have commented while this tab was in the background.
  document.addEventListener("visibilitychange", () => {
    if (!historyOpen() && document.visibilityState === "visible") load();
  });

  // --- Live: the agent's progress and a replaced file ---------------------------
  // The comments are fetched again every few seconds while the page is in
  // sight, so the badges move without a reload. A replaced file is not
  // swapped under the person's finger: a banner offers to show it.
  let fileAt = null;
  const banner = el("div", "banner");
  banner.hidden = true;
  banner.setAttribute("role", "status");
  banner.append(el("span", "", "The file was updated"), button("Show", () => showNewFile(), "btn pri"));
  document.body.append(banner);
  const bannerHeader = document.querySelector("body > header");
  function placeBanner() {
    const bottom = bannerHeader && bannerHeader.getBoundingClientRect().bottom;
    // When the header is hidden, let CSS position the banner in full screen.
    banner.style.top = bottom ? `${bottom + 15}px` : "";
  }
  window.addEventListener("resize", placeBanner);
  new MutationObserver(placeBanner).observe(document.body, { attributes: true, attributeFilter: ["class"] });
  if (bannerHeader) {
    new MutationObserver(placeBanner).observe(bannerHeader, { childList: true, subtree: true, characterData: true });
    if (typeof ResizeObserver !== "undefined") new ResizeObserver(placeBanner).observe(bannerHeader);
  }
  placeBanner();
  // Only the content is loaded again, not the page: a reload would end full
  // screen and fold the sheet. The page is fetched for the file's new name
  // and size; a file of another kind (an image now, say) needs the page
  // itself. The new file's time is taken from the next answer.
  let showing = false;

  const holdingInput = () => sending || Object.values(fields).includes(document.activeElement);

  let refreshRetry = null;
  let refreshTimer = null;
  function armRefreshRetry() {
    clearTimeout(refreshTimer);
    refreshTimer = null;
    if (!refreshRetry || document.visibilityState !== "visible") return;
    const delay = Math.max(0, refreshRetry.at - Date.now());
    refreshTimer = setTimeout(() => {
      refreshTimer = null;
      if (!refreshRetry || document.visibilityState !== "visible") return;
      if (Date.now() < refreshRetry.at) { armRefreshRetry(); return; }
      if (holdingInput()) {
        refreshRetry.at = Date.now() + 3000;
        armRefreshRetry();
      } else return showNewFile(true);
    }, Math.min(delay, 2 ** 31 - 1));
  }

  function retryFileRefresh(response) {
    const delay = Math.min(30000, (refreshRetry?.delay || 500) * 2);
    const hint = response?.headers.get("Retry-After");
    const retryAfter = /^\d+$/.test(hint || "") ? Number(hint) * 1000 : Date.parse(hint) - Date.now();
    refreshRetry = { delay, at: Date.now() + Math.max(delay, Number.isFinite(retryAfter) ? retryAfter : 0) };
    armRefreshRetry();
  }
  document.addEventListener("visibilitychange", armRefreshRetry);

  async function showNewFile(automatic = false) {
    if (historyOpen() || showing || (refreshRetry && Date.now() < refreshRetry.at)) return;
    clearTimeout(refreshTimer);
    refreshTimer = null;
    const content = document.querySelector("main iframe");
    const img = $("image");
    const controller = new AbortController();
    const timeout = setTimeout(() => controller.abort(), 8000);
    let fresh;
    let signInPage = false;
    showing = true;
    try {
      const r = await fetch(location.pathname, { cache: "no-store", signal: controller.signal });
      if (r.status === 408 || r.status === 429 || (r.status >= 500 && r.status <= 599)) {
        retryFileRefresh(r);
        return;
      }
      if (!r.ok) {
        refreshRetry = null;
        if (r.status === 404) toast("This file is no longer available. Copy any unsent text.", { error: true, ms: 10000 });
        else toast("Could not load the new file. Try again.", { error: true });
        return;
      }
      fresh = new DOMParser().parseFromString(await r.text(), "text/html");
      signInPage = r.redirected && !!fresh.querySelector('form[action="/auth/start"]');
      refreshRetry = null;
    } catch {
      retryFileRefresh();
      return;
    } finally {
      clearTimeout(timeout);
      showing = false;
    }
    if (historyOpen()) return;
    const sheetThere = fresh && fresh.getElementById("comments");
    if (workspaceMarker && (!sheetThere || sheetThere.dataset.workspaceMarker !== workspaceMarker)) {
      sessionChanged = true;
      signedOut = Boolean(signInPage);
      toast(errorCopy(new ApiError(409, "workspace_session_changed"), "Could not refresh the file."),
        { error: true, ms: 10000 });
      return;
    }
    if (automatic && holdingInput()) {
      retryFileRefresh();
      return;
    }
    const nextVersion = sheetThere?.dataset.version;
    let nextRaw = null;
    if (sheet.dataset.version) {
      if (!/^[A-Za-z0-9_-]{22}$/.test(nextVersion || "")) {
        toast("Could not load the new file. Try again.", { error: true });
        return;
      }
      if (nextVersion === sheet.dataset.version) {
        banner.hidden = true;
        return;
      }
      nextRaw = `/a/${artifact}/versions/${nextVersion}/raw`;
    }
    if ((!content && !img) || !sheetThere || sheetThere.dataset.kind !== sheet.dataset.kind ||
        sheetThere.hasAttribute("data-archived") !== archived) {
      const editing = S.edit && draftById(S.edit);
      if ((S.compose && fields.compose.value) || fields.reply.value || fields.general?.value ||
          fields.finalNote?.value || (editing && fields.edit.value !== editing.text)) {
        toast("Save or discard your changes before showing the new file", { error: true, ms: 6000 });
        return;
      }
      location.reload();
      return;
    }
    for (const sel of ["header h1", "header .meta:not(.pm)", "header .meta.pm .pt"]) {
      const now = document.querySelector(sel);
      const then = fresh.querySelector(sel);
      if (now && then) {
        if (sel === "header .meta:not(.pm)") {
          now.replaceChildren(...then.childNodes);
          localDates.apply(now);
        } else now.textContent = then.textContent;
        if (then.title) now.title = then.title;
      }
    }
    const projectButton = document.querySelector("#files-button");
    const freshProjectButton = fresh.querySelector("#files-button");
    if (projectButton && freshProjectButton) projectButton.title = freshProjectButton.title;
    if (fresh.title) document.title = fresh.title;
    banner.hidden = true;
    fileAt = null;
    if (nextRaw) {
      sheet.dataset.version = nextVersion;
      pinVersion = null;
      (content || img).addEventListener("load", () => {
        if (sheet.dataset.version === nextVersion) pinVersion = nextVersion;
      }, { once: true });
      for (const comment of S.comments) delete comment.pin_history;
      const versionList = fresh.querySelector("#viewer-history .history-list");
      if (versionList) document.dispatchEvent(new CustomEvent("aa:version-list", { detail: versionList }));
      const versionLink = document.querySelector("[data-versions-link]");
      if (versionLink) versionLink.href = `/a/${artifact}/versions/${nextVersion}`;
      const label = $("viewer-version");
      const freshLabel = fresh.getElementById("viewer-version");
      if (label && freshLabel) {
        label.dataset.number = freshLabel.dataset.number;
        label.replaceChildren(...freshLabel.childNodes);
      }
      const download = $("share-download");
      if (download) download.href = `/a/${artifact}/versions/${nextVersion}/download`;
      const link = $("image-link");
      if (link) link.href = nextRaw;
    }
    // Replaced, not pushed: Back still leaves the viewer in one step.
    // Without a #fragment, which would only move within the old content.
    if (content) {
      if (nextRaw) content.dataset.reviewRaw = nextRaw;
      content.contentWindow.location.replace(nextRaw || content.src.split("#")[0]);
    } else {
      const again = fresh.getElementById("image");
      if (again) img.alt = again.alt;
      img.src = nextRaw || `${img.src.split("?")[0]}?v=${Date.now()}`;
    }
    load();
  }
  // Compare Drive revision IDs rather than times; an upload can occur
  // between opening the page and the very first discussion poll.
  function noteFile(at, latest) {
    if (sheet.dataset.version && latest) {
      document.dispatchEvent(new CustomEvent("aa:latest-version", { detail: latest }));
      if (latest !== sheet.dataset.version) { placeBanner(); banner.hidden = false; }
    } else if (at && fileAt === null) fileAt = at;
    else if (at && at !== fileAt) { placeBanner(); banner.hidden = false; }
  }
  let pollSeq = 0;
  let pollStopped = false;
  async function poll() {
    if (historyOpen() || pollStopped || document.visibilityState !== "visible" || sending || S.edit || S.compose) return;
    // Not while something is typed: a redraw would take the keyboard away.
    if (Object.values(fields).includes(document.activeElement)) return;
    // A poll never cancels a load or a change: it checks they did not land.
    const mine = generation;
    const seq = ++pollSeq;
    let data;
    try {
      data = await fetchComments();
    } catch (e) {
      if (e.status === 404 || e.code === "workspace_session_changed") pollStopped = true;
      if (e.code === "workspace_session_changed") {
        toast(errorCopy(e, "Could not load comments."), { error: true, ms: 10000 });
      }
      return;
    }
    if (mine !== generation || seq !== pollSeq || !Array.isArray(data?.comments)) return;
    // The server answers again: a load that gave up loads now, drafts too.
    if (!loadBusy && (slowWaiting || toastBox.dataset.owner === "load")) {
      load();
      return;
    }
    const stateChanged = applyReviewState(data.reviewState);
    const progressChanged = (data.finishProgress || data.reopenId || S.finishRequest || S.reopenId)
      && applyFinishProgress(data);
    if (progressChanged && S.finishRequest?.state === "published") {
      await load();
      return;
    }
    const statusChanged = stateChanged || progressChanged;
    if (S.loaded && !statusChanged && JSON.stringify(data.comments) === JSON.stringify(S.comments)) return;
    S.loaded = true;
    S.comments = data.comments;
    if (S.sel && !items().some((i) => i.key === S.sel)) unselect();
    render();
  }
  setInterval(poll, 8000);

  foldPanel(desktopPanel());
  render();
  load();
})();
