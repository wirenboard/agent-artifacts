// Read-only history: place saved anchors against the exact file in this page.
// Never fetch live comments, enter placement or submit anything here.
const historyPins = ({ panel, discussion, content, pinType, saved, signal, focusDiscussion }) => {
  if (!saved.length) return;
  const model = commentsModel({ comments: [], drafts: [] });
  const pins = saved.map(({ n, author, anchor, by_agent, decision, history }) => {
    const look = model.stateOf({ n, author, by_agent, replies: [],
      approved_by: decision === "approved", rejected_by: decision === "rejected" });
    return { key: `c${n}`, anchor, history, replaced: Boolean(history), ...look };
  });
  const rows = new Map(pins.map(pin => [pin.key, discussion.querySelector("#history-comment-" + pin.key.slice(1))]));
  let selected = null;
  const noop = () => {};
  const place = commentsPins({
    pinType, image: content.querySelector("img"), imageBox: content.querySelector(".center"),
    imageLink: content.querySelector(".center a"), pinLayer: content.querySelector(".pins"),
    frame: content.querySelector("iframe"), signal, followFragment: !signal,
    pins: () => pins.map(pin => ({ ...pin, lit: selected === pin.key })),
    picking: () => false, hold: () => false, desktop: matchMedia("not all"),
    onSpot: noop, onEscape: noop, onStartComment: noop, onBlank: noop,
    onPin(key) {
      if (!rows.has(key)) return;
      selected = key;
      focusDiscussion();
      const row = rows.get(key);
      row.focus({ preventScroll: true });
      row.scrollIntoView({ block: "nearest" });
      place.drawPins();
    },
    onChange(spotsOnly) {
      for (const pin of pins) {
        const missing = rows.get(pin.key).querySelector("#place-" + pin.key);
        const lost = place.page.off || place.page.missing.has(pin.key);
        missing.hidden = !lost;
        rows.get(pin.key).querySelector(".historical-spot").disabled = lost;
      }
      if (!spotsOnly) place.drawPins();
    },
  });
  panel.addEventListener("click", event => {
    const button = event.target.closest(".historical-spot");
    if (!button || button.disabled) return;
    selected = button.dataset.comment;
    place.drawPins();
    place.revealSoon(selected);
  }, { signal });
  place.drawPins();
};

const historyDates = (list, artifact, marker) => {
  let loading = false;
  let retryScheduled = false;
  let retried = false;
  const remembered = new Map();

  function applyDates() {
    for (const time of list.querySelectorAll("time[data-version-time]:not([datetime])")) {
      const value = remembered.get(time.dataset.versionTime);
      if (value) {
        time.dateTime = value;
        time.textContent = value.slice(0, 16).replace("T", " ") + " UTC";
        time.hidden = false;
      }
    }
    localDates.apply(list);
  }

  function retry() {
    if (retried) return;
    retried = retryScheduled = true;
    setTimeout(() => {
      retryScheduled = false;
      refresh();
    }, 1000);
  }

  async function refresh() {
    applyDates();
    const missing = [...list.querySelectorAll("time[data-version-time]:not([datetime])")]
      .map(time => time.dataset.versionTime).filter(id => !remembered.has(id));
    if (loading || retryScheduled || !marker || !missing.length) return;
    loading = true;
    try {
      const response = await fetch(`/a/${artifact}/version-dates`, {
        headers: {"X-Workspace-Session": marker}, cache: "no-store", redirect: "manual",
      });
      if (!response.ok) {
        if (response.status === 408 || response.status >= 500) retry();
        return;
      }
      const dates = await response.json();
      retried = false;
      for (const id of missing) remembered.set(id, null);
      for (const [id, value] of Object.entries(dates)) remembered.set(id, value);
      applyDates();
    } catch {
      retry();
    } finally { loading = false; }
  }
  return refresh;
};

(() => {
  const panel = document.getElementById("version-history");
  if (!panel) return;
  const versions = panel.querySelector(".history-versions");
  historyDates(versions, panel.dataset.artifact, panel.dataset.workspaceMarker)();
  const current = versions.querySelector('[aria-current="page"]');
  if (current) {
    const item = current.getBoundingClientRect(), list = versions.getBoundingClientRect();
    if (item.bottom > list.bottom) versions.scrollTop = item.top - list.top;
  }
  const discussion = document.getElementById("historical-discussion");
  historyPins({
    panel, discussion, content: document.querySelector(".stage > main"), pinType: panel.dataset.pin,
    saved: JSON.parse(document.getElementById("historical-pins").textContent),
    focusDiscussion() { discussion.open = true; },
  });
})();
