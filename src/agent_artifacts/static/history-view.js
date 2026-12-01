// Read-only history: place saved anchors against the exact file in this page.
// Never fetch live comments, enter placement or submit anything here.
(() => {
  const $ = (id) => document.getElementById(id);
  const panel = $("version-history");
  const versions = panel.querySelector(".history-versions");
  const current = versions.querySelector('[aria-current="page"]');
  if (current) {
    const item = current.getBoundingClientRect(), list = versions.getBoundingClientRect();
    if (item.bottom > list.bottom) versions.scrollTop = item.top - list.top;
  }
  const pinType = panel.dataset.pin;
  if (!pinType) return;
  const saved = JSON.parse($("historical-pins").textContent);
  if (!saved.length) return;
  const model = commentsModel({ comments: [], drafts: [] });
  const pins = saved.map(({ n, author, anchor, by_agent, decision, history }) => {
    const look = model.stateOf({ n, author, by_agent, replies: [],
      approved_by: decision === "approved", rejected_by: decision === "rejected" });
    return { key: `c${n}`, anchor, history, ...look };
  });
  const discussion = $("historical-discussion");
  const rows = new Map(pins.map(pin => [pin.key, $("history-comment-" + pin.key.slice(1))]));
  let selected = null;
  const noop = () => {};
  const place = commentsPins({
    pinType, image: $("image"), imageBox: $("image-box"), imageLink: $("image-link"),
    pinLayer: $("pins"), frame: $("frame"),
    pins: () => pins.map(pin => ({ ...pin, lit: selected === pin.key })),
    picking: () => false, hold: () => false, desktop: matchMedia("not all"),
    onSpot: noop, onEscape: noop, onStartComment: noop, onBlank: noop,
    onPin(key) {
      if (!rows.has(key)) return;
      selected = key;
      discussion.open = true;
      const row = rows.get(key);
      row.focus({ preventScroll: true });
      row.scrollIntoView({ block: "nearest" });
      place.drawPins();
    },
    onChange(spotsOnly) {
      for (const pin of pins) {
        const missing = $("place-" + pin.key);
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
  });
  place.drawPins();
})();
