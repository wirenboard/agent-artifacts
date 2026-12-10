// The series: frames kept in this browser profile (IndexedDB) until published or cleared, and the
// HTML file it is published as. Loaded by the background script, the popup and the series tab;
// each change bumps storage.local "series" ({ count, bytes, rev }), which they all listen to.
(() => {
  const api = globalThis.browser ?? chrome;
  const MAX_FRAMES = 100;
  let opened;

  function db() {
    opened ??= new Promise((done, fail) => {
      const req = indexedDB.open("series", 1);
      req.onupgradeneeded = () => {
        req.result.createObjectStore("frames", { keyPath: "id" });
        req.result.createObjectStore("meta");
      };
      req.onsuccess = () => done(req.result);
      req.onerror = () => { opened = undefined; fail(req.error); };
    });
    return opened;
  }

  // One transaction over both stores; work(frames, meta) queues requests, its result is the answer.
  async function tx(mode, work) {
    const t = (await db()).transaction(["frames", "meta"], mode);
    const ask = req => new Promise((done, fail) => { req.onsuccess = () => done(req.result); req.onerror = () => fail(req.error); });
    const result = await work(t.objectStore("frames"), t.objectStore("meta"), ask);
    await new Promise((done, fail) => { t.oncomplete = done; t.onerror = t.onabort = () => fail(t.error); });
    return result;
  }

  async function frames() {
    return tx("readonly", async (f, m, ask) => {
      const [all, order] = await Promise.all([ask(f.getAll()), ask(m.get("order"))]);
      const byId = new Map(all.map(x => [x.id, x]));
      return (order ?? []).map(id => byId.get(id)).filter(Boolean);
    });
  }

  // After a change: the summary the other pages listen to, and the toolbar badge.
  async function changed() {
    const list = await frames();
    const bytes = list.reduce((n, x) => n + x.image.size, 0);
    const prev = (await api.storage.local.get("series")).series;
    const series = { count: list.length, bytes, rev: (prev?.rev ?? 0) + 1 };
    await api.storage.local.set({ series });
    await badge(series.count);
    return series;
  }

  async function badge(count, color = "#1c1c1e") { // --fg of the light theme
    await api.action.setBadgeBackgroundColor({ color });
    api.action.setBadgeTextColor?.({ color: "#fff" });
    await api.action.setBadgeText({ text: count ? String(count) : "" });
  }

  // The page's address as published: without its query and # part, which may hold tokens or search terms;
  // none for a page that is not on the web (a file, about:).
  function address(url) {
    try { const u = new URL(url); return /^https?:$/.test(u.protocol) ? u.origin + u.pathname : ""; } catch { return ""; }
  }

  async function add({ image, title, url, press = null }) {
    const frame = { id: crypto.randomUUID(), image, time: Date.now(), title: String(title ?? "").slice(0, 200),
      url: address(url), caption: "", press };
    const added = await tx("readwrite", async (f, m, ask) => {
      const order = (await ask(m.get("order"))) ?? [];
      if (order.length >= MAX_FRAMES) return false;
      f.put(frame);
      m.put([...order, frame.id], "order");
      m.delete("pending");
      return true;
    });
    if (!added) return null;
    await changed();
    return frame;
  }

  // Removes frames and gives them back with their places, for Undo.
  async function remove(ids) {
    const gone = await tx("readwrite", async (f, m, ask) => {
      const order = (await ask(m.get("order"))) ?? [];
      const out = [];
      for (const id of ids) {
        const at = order.indexOf(id);
        if (at < 0) continue;
        out.push({ at, frame: await ask(f.get(id)) });
        f.delete(id);
      }
      m.put(order.filter(id => !ids.includes(id)), "order");
      m.delete("pending");
      return out.sort((a, b) => a.at - b.at);
    });
    await changed();
    return gone;
  }

  // Puts removed frames back in their places, as many as the series still holds (frames may have been
  // added meanwhile); answers how many did not fit.
  async function restore(gone) {
    const left = await tx("readwrite", async (f, m, ask) => {
      const order = (await ask(m.get("order"))) ?? [];
      let out = 0;
      for (const { at, frame } of gone) {
        if (order.includes(frame.id)) continue;
        if (order.length >= MAX_FRAMES) { out++; continue; }
        f.put(frame);
        order.splice(Math.min(at, order.length), 0, frame.id);
      }
      m.put(order, "order");
      m.delete("pending");
      return out;
    });
    await changed();
    return left;
  }

  async function move(id, to) {
    await tx("readwrite", async (f, m, ask) => {
      const order = (await ask(m.get("order"))) ?? [];
      const from = order.indexOf(id);
      if (from < 0) return;
      order.splice(from, 1);
      order.splice(Math.max(0, Math.min(to, order.length)), 0, id);
      m.put(order, "order");
      m.delete("pending");
    });
    await changed();
  }

  async function caption(id, text) {
    await tx("readwrite", async (f, m, ask) => {
      const frame = await ask(f.get(id));
      if (!frame) return;
      f.put({ ...frame, caption: String(text).slice(0, 200) });
      m.delete("pending");
    });
    await changed();
  }

  async function clear() {
    const all = await frames();
    return all.length ? remove(all.map(x => x.id)) : [];
  }

  // The file built at the first Publish series, with its Idempotency-Key and the frames it holds (ids): a
  // Retry sends the same bytes. Every change to the series drops it, and it is kept only if no frame came
  // or went while it was built.
  const same = (a, b) => a.length === b.length && a.every((x, i) => x === b[i]);
  const pending = () => tx("readonly", async (f, m, ask) => {
    const [sent, order] = await Promise.all([ask(m.get("pending")), ask(m.get("order"))]);
    return sent && same(sent.ids ?? [], order ?? []) ? sent : null;
  });
  const keep = value => tx("readwrite", async (f, m, ask) => {
    if (!same(value.ids, (await ask(m.get("order"))) ?? [])) return false;
    m.put(value, "pending");
    return true;
  });
  const drop = () => tx("readwrite", async (f, m) => { m.delete("pending"); });

  // --- The published file -------------------------------------------------------------------------
  const esc = s => String(s).replace(/[&<>"]/g, c => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" }[c]));
  const pct = n => `${Math.round(Math.min(1, Math.max(0, n)) * 10000) / 100}%`;
  // The product's tokens; the press mark is the pins' red dot, the same in both themes.
  const STYLE = `:root{color-scheme:light dark;--fg:#1c1c1e;--muted:#6e6e73;--line:#d1d1d6;--bg:#fff;--red:#de4f44}
@media (prefers-color-scheme:dark){:root{--fg:#f2f2f4;--muted:#a1a1a6;--line:#48484a;--bg:#1c1c1e}}
body{margin:0;padding:24px 16px 48px;font:15px/1.4 system-ui,-apple-system,"Segoe UI",sans-serif;color:var(--fg);background:var(--bg)}
header,figure{max-width:1100px;margin:0 auto}
h1{margin:0 0 4px;font-size:22px}header p{margin:0 0 24px;color:var(--muted)}
figure{margin-bottom:32px}figcaption{margin:0 0 8px}
figcaption b{display:block;font-size:17px}figcaption small{display:block;color:var(--muted);overflow-wrap:anywhere}
.shot{position:relative;border:1px solid var(--line);border-radius:8px;overflow:hidden}
.shot img{width:100%;height:auto}
.press{position:absolute;width:28px;height:28px;margin:-14px 0 0 -14px;border:3px solid var(--red);border-radius:50%;box-sizing:border-box;pointer-events:none}`;

  // frames: [{ caption, title, url, time, press, src }] with src a data: URL; title of the file.
  function html(title, list, when = new Date()) {
    const data = { title, frames: list.map((x, i) => ({ n: i + 1, caption: x.caption, title: x.title, url: x.url,
      time: new Date(x.time).toISOString(), press: x.press ?? null })) };
    const figures = list.map((x, i) => {
      const n = i + 1, head = x.caption ? `${n}. ${x.caption}` : `Frame ${n}`;
      const where = [x.title, x.url].filter(Boolean).map(esc).join(" · ");
      const mark = x.press ? `<span class="press" style="left:${pct(x.press.x)};top:${pct(x.press.y)}"></span>` : "";
      return `<figure id="frame-${n}"><figcaption><b>${esc(head)}</b>${where ? `<small>${where}</small>` : ""}</figcaption>
<div class="shot"><img alt="Frame ${n}" style="display:block" src="${x.src}">${mark}</div></figure>`;
    }).join("\n");
    const json = JSON.stringify(data).replace(/</g, "\\u003c");
    return `<!doctype html>
<html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<title>${esc(title)}</title><style>${STYLE}</style></head><body>
<header><h1>${esc(title)}</h1><p>${list.length} ${list.length === 1 ? "frame" : "frames"} · ${esc(when.toISOString().slice(0, 10))}</p></header>
${figures}
<script type="application/json" id="series">${json}</script>
</body></html>
`;
  }

  const size = n => n < 1024 ? `${n} B` : n < 1024 * 1024 ? `${(n / 1024).toFixed(1)} KB` : `${(n / 1024 / 1024).toFixed(1)} MB`;
  // The published file's size before it is built: each image as base64 plus the markup around it.
  const estimate = list => list.reduce((n, f) => n + Math.ceil(f.image.size / 3) * 4 + 400
    + f.caption.length + f.title.length + f.url.length, 3000);

  globalThis.Series = { MAX_FRAMES, size, estimate, frames, add, remove, restore, move, caption, clear, pending, keep, drop, badge, address, html };
})();
