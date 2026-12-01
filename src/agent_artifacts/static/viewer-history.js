// Browse exact Drive revisions in the viewer. Keep the live file and its
// editor mounted so closing history returns to the same work in this tab.
(() => {
  const $ = id => document.getElementById(id);
  const panel = $("viewer-history");
  if (!panel) return;
  const stage = panel.closest(".stage");
  const desk = matchMedia("(min-width: 900px)");
  const live = $("comments");
  const frame = stage.querySelector("main");
  const toggle = $("versions-toggle");
  const comments = $("comments-toggle");
  const handle = $("panel-handle");
  const menu = document.querySelector("[data-versions-link]");
  const download = $("share-download");
  const heading = panel.querySelector("h2");
  const grip = panel.querySelector(".grip");
  const strip = panel.querySelector(".strip");
  const stripButton = strip.querySelector("button");
  const list = panel.querySelector(".history-list");
  const loadDates = historyDates(list, live.dataset.artifact, live.dataset.workspaceMarker);
  const capture = panel.querySelector(".history-capture");
  const latestButton = panel.querySelector(".history-latest");
  const fold = panel.querySelector(".fold");
  const base = `/a/${live.dataset.artifact}/versions/`;
  let request = null;
  let loadingRow = null;
  let previousFocus = null;
  let exact = null;
  let exactPins = null;
  let latest = list.dataset.latest;
  let announcedLatest = latest;
  let liveNumber = "";
  let liveDownload = "";
  let tab = "list";
  let pos = "m";

  function showNumber(number) {
    const label = $("viewer-version");
    label.dataset.number = number;
    label.querySelector(".version-text").textContent = `· Version ${number}`;
    label.querySelector(".version-compact").textContent = `· v${number}`;
  }

  function expanded() {
    return !panel.hidden && (desk.matches ? !document.body.classList.contains("comments-folded") : pos !== "strip");
  }

  function paint() {
    panel.dataset.pos = desk.matches ? "panel" : pos;
    toggle.setAttribute("aria-pressed", String(expanded() && tab === "list"));
    comments.setAttribute("aria-expanded", String(expanded() && tab === "comments"));
    heading.textContent = tab === "list" ? "Versions" : "Comments";
    panel.setAttribute("aria-label", tab === "list" ? "Version history" : "Recorded comments");
    list.hidden = tab !== "list";
    capture.hidden = tab !== "comments";
    latestButton.hidden = !exact;
    fold.hidden = desk.matches;
    stripButton.textContent = tab === "list" ? "Versions" : "Comments";
    document.dispatchEvent(new CustomEvent("aa:sheet"));
  }

  function show(next, focus = true) {
    tab = next;
    if (desk.matches && !expanded()) handle.click();
    if (pos === "strip") pos = "m";
    paint();
    panel.querySelector(".sbody").scrollTop = 0;
    if (focus) heading.focus({ preventScroll: true });
  }

  function markVersion(rows, revision) {
    const links = [...rows.querySelectorAll("a")];
    const current = links.find(link => link.getAttribute("href") === base + revision);
    for (const link of links) {
      link.classList.toggle("cur", link === current);
      if (link === current) link.setAttribute("aria-current", "true");
      else link.removeAttribute("aria-current");
    }
  }

  function clearLoadingRow() {
    if (!loadingRow) return;
    loadingRow.removeAttribute("aria-disabled");
    loadingRow.querySelector(".history-loading").remove();
    loadingRow = null;
    list.querySelector('[aria-current]')?.classList.add("cur");
  }

  function showLoadingRow(revision) {
    clearLoadingRow();
    const row = [...list.querySelectorAll("a")].find(link => link.getAttribute("href") === base + revision);
    const error = list.querySelector(".history-error");
    if (error?.contains(document.activeElement)) row?.focus({ preventScroll: true });
    error?.remove();
    if (!row) return null;
    list.querySelector('[aria-current]')?.classList.remove("cur");
    const status = document.createElement("span");
    status.className = "st history-loading";
    status.setAttribute("role", "status");
    row.append(status);
    row.setAttribute("aria-disabled", "true");
    status.textContent = "Loading…";
    loadingRow = row;
    return row;
  }

  function close(openLatest = false, focus = true) {
    request?.abort();
    request = null;
    clearLoadingRow();
    exactPins?.abort();
    exactPins = null;
    exact?.remove();
    exact = null;
    panel.hidden = true;
    panel.removeAttribute("aria-busy");
    frame.hidden = false;
    stage.classList.toggle("zooms", Boolean(live.dataset.pin));
    delete stage.dataset.history;
    showNumber(liveNumber);
    if (download) download.href = liveDownload;
    toggle.setAttribute("aria-pressed", "false");
    document.dispatchEvent(new CustomEvent("aa:history", { detail: { openLatest } }));
    const target = [previousFocus, toggle, $("float-button")].find(node => node?.getClientRects().length);
    if (focus) target?.focus({ preventScroll: true });
  }

  function open() {
    if (!panel.hidden) {
      if (!expanded()) show("list");
      else if (tab === "list" && !exact) close();
      else if (tab === "list") show("comments");
      else show("list");
      return;
    }
    previousFocus = document.activeElement;
    liveNumber = $("viewer-version").dataset.number;
    liveDownload = download?.getAttribute("href") || "";
    pos = "m";
    panel.hidden = false;
    stage.dataset.history = "";
    document.dispatchEvent(new CustomEvent("aa:history"));
    markVersion(list, live.dataset.version);
    show("list");
    loadDates();
    if (announcedLatest !== latest || !list.querySelector("a")) read(live.dataset.version, false);
  }

  // Keep the displayed file in place while the new frame or image loads.
  async function loadContent(main, signal) {
    main.hidden = true;
    const resource = main.querySelector("iframe, img");
    // Removing the temporary node on abort also restores the live frame's
    // position before a caller switches back to it.
    const discard = () => main.remove();
    signal.addEventListener("abort", discard, { once: true });
    const ready = resource && new Promise((resolve, reject) => {
      resource.addEventListener("load", resolve, { once: true, signal });
      resource.addEventListener("error", reject, { once: true, signal });
      signal.addEventListener("abort", () => reject(signal.reason), { once: true });
    });
    stage.prepend(main);
    try {
      await ready;
      return !signal.aborted;
    } catch {
      discard();
      return false;
    }
  }

  function prepareFile(row, revision, signal) {
    const template = [...stage.querySelectorAll("template[data-history-preview]")]
      .find(node => node.dataset.historyPreview === row.dataset.preview);
    const main = template.content.firstElementChild.cloneNode(true);
    const ids = [...main.querySelectorAll("[id]")].map(node => [node, node.id]);
    for (const [node] of ids) node.removeAttribute("id");
    const raw = base + revision + "/raw";
    const resource = main.querySelector("iframe, img");
    if (resource) resource.src = raw;
    const link = main.querySelector("a");
    if (link) {
      link.href = raw;
      resource.alt = row.dataset.filename;
    }
    return { main, ids, ready: loadContent(main, signal) };
  }

  async function choose(revision, parsed, metadata, prepared, signal) {
    if (revision === latest) { close(true); return; }
    const discussion = parsed.getElementById("historical-discussion");
    const pins = JSON.parse(parsed.getElementById("historical-pins").textContent);
    if (!discussion || !await prepared.ready || signal.aborted) throw new Error("Missing version content");
    const { main, ids } = prepared;
    capture.replaceChildren(...[...discussion.children]
      .filter(node => node.tagName !== "SUMMARY" && !node.classList.contains("note"))
      .map(node => document.importNode(node, true)));
    const note = document.createElement("p");
    note.className = "note";
    note.textContent = `Comments recorded on version ${metadata.number} · Read only`;
    capture.prepend(note);
    exactPins?.abort();
    exact?.remove();
    exact = main;
    exactPins = new AbortController();
    frame.hidden = true;
    stage.classList.toggle("zooms", Boolean(metadata.pin));
    for (const [node, id] of ids) node.id = "history-" + id;
    exact.hidden = false;
    showNumber(metadata.number);
    if (download) download.href = base + revision + "/download";
    show("comments");
    historyPins({ panel, discussion: capture, content: exact, pinType: metadata.pin, saved: pins,
      signal: exactPins.signal, focusDiscussion: () => show("comments", false) });
  }

  async function read(revision, selecting) {
    if (loadingRow?.getAttribute("href") === base + revision) return;
    request?.abort();
    const controller = new AbortController();
    request = controller;
    const timeout = setTimeout(() => controller.abort("timeout"), 8000);
    let prepared = null;
    try {
      if (selecting) {
        panel.removeAttribute("aria-busy");
        const row = showLoadingRow(revision);
        if (!row) throw new Error("Missing version row");
        prepared = prepareFile(row, revision, controller.signal);
      } else panel.setAttribute("aria-busy", "true");
      const response = await fetch(base + revision + "?pane=1", { cache: "no-store", signal: controller.signal });
      const parsed = new DOMParser().parseFromString(await response.text(), "text/html");
      if (request !== controller) return;
      const data = parsed.getElementById("version-history")?.dataset;
      const signedOut = response.status === 401 ||
        (response.redirected && Boolean(parsed.querySelector('form[action="/auth/start"]')));
      if (signedOut || (data?.version === revision && data.workspaceMarker !== live.dataset.workspaceMarker)) {
        close(false);
        document.dispatchEvent(new CustomEvent("aa:workspace-session", { detail: { signedOut } }));
        return;
      }
      if (!response.ok || data?.version !== revision) throw new Error("Version unavailable");
      if (controller.signal.aborted) throw controller.signal.reason;
      announcedLatest = latest = data.latest;
      const entries = parsed.querySelector(".history-versions");
      markVersion(entries, selecting ? revision : live.dataset.version);
      if (selecting) {
        clearTimeout(timeout);
        await choose(revision, parsed, data, prepared, controller.signal);
        if (request !== controller) return;
      }
      clearLoadingRow();
      list.replaceChildren(...[...entries.children].map(node => document.importNode(node, true)));
      loadDates();
    } catch {
      if (request !== controller || (controller.signal.aborted && controller.signal.reason !== "timeout")) return;
      clearLoadingRow();
      const retry = document.createElement("button");
      retry.type = "button";
      retry.className = "btn";
      retry.textContent = "Retry";
      retry.addEventListener("click", () => read(revision, selecting));
      const error = document.createElement("p");
      error.className = "note";
      error.setAttribute("role", "status");
      error.textContent = "Could not load this version.";
      list.querySelector(".history-error")?.remove();
      const notice = document.createElement("div");
      notice.className = "history-error";
      notice.append(error, retry);
      list.prepend(notice);
      retry.focus({ preventScroll: true });
    } finally {
      clearTimeout(timeout);
      if (prepared && prepared.main !== exact) {
        controller.abort();
        prepared.main.remove();
      }
      if (request === controller) {
        request = null;
        panel.removeAttribute("aria-busy");
      }
    }
  }

  document.addEventListener("aa:latest-version", event => { announcedLatest = event.detail; });
  document.addEventListener("aa:version-list", event => {
    announcedLatest = latest = event.detail.dataset.latest;
    list.replaceChildren(...event.detail.children);
    loadDates();
  });

  toggle.addEventListener("click", open);
  menu.addEventListener("click", event => {
    if (event.metaKey || event.ctrlKey || event.shiftKey || event.altKey) return;
    event.preventDefault();
    open();
  });
  comments.addEventListener("click", event => {
    if (panel.hidden) return;
    event.stopImmediatePropagation();
    if (!exact) {
      close(false, false);
      if (desk.matches && document.body.classList.contains("comments-folded")) comments.click();
    } else if (tab === "list" || !expanded()) show("comments");
    else if (desk.matches) handle.click();
  }, true);
  latestButton.addEventListener("click", () => close(true));
  list.addEventListener("click", event => {
    const link = event.target.closest("a");
    if (!link || event.metaKey || event.ctrlKey || event.shiftKey || event.altKey) return;
    const href = link.getAttribute("href");
    if (!href.startsWith(base)) return;
    event.preventDefault();
    const revision = href.slice(base.length);
    if (revision === latest) close(true);
    else read(revision, true);
  });
  fold.addEventListener("click", () => {
    pos = "strip";
    paint();
    stripButton.focus({ preventScroll: true });
  });
  stripButton.addEventListener("click", () => show(tab));
  const step = () => { pos = pos === "f" ? "m" : "f"; paint(); };
  grip.addEventListener("keydown", event => {
    if (event.key === "Enter" || event.key === " ") { event.preventDefault(); step(); }
  });
  sheetDrag({ sheet: panel, strip, grip, desk, pos: () => pos,
    open() { show(tab, false); },
    snap(next) { pos = next; paint(); },
    tap(isGrip) { if (isGrip) step(); },
  });
  desk.addEventListener("change", () => { if (!panel.hidden) paint(); });
  document.addEventListener("aa:sheet", () => {
    if (panel.hidden) return;
    comments.setAttribute("aria-expanded", String(expanded() && tab === "comments"));
    toggle.setAttribute("aria-pressed", String(expanded() && tab === "list"));
  });
  document.addEventListener("keydown", event => {
    if (!panel.hidden && event.key === "Escape" && !event.defaultPrevented && !event.isComposing &&
        !document.querySelector(".scrim:not([hidden]), #files-drop:not([hidden])")) {
      event.preventDefault();
      close();
    }
  });
  loadDates();
})();
