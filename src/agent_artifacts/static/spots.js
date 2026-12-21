// What a pin on a picture was on: a small picture of its spot and a print of
// the whole picture, kept in the anchor (`spot`, `pic`). The agent sees the
// spot; when the picture is another one later (a new screenshot), the pin
// looks for its spot there and moves to it.
// One copy for both places pins are drawn: the viewer loads it as a script
// before comments-pins.js (an image file), and pages.py puts it in a block
// with pins.js inside a page (a picture of the page), so `spots` stays out of
// the page's globals there.
const spots = (() => {
  // The spot is a square of the picture around the point, a quarter of its
  // shorter side (48 to 400 of its pixels), at most 160 pixels in the anchor.
  // The server takes at most 6000 characters of it: a comment's whole body
  // is 16 KB. The anchor keeps where the square was (`box`: left, top, side
  // in the picture's pixels), so its size here may change.
  const MAX = 6000;
  const sideOf = (w, h) => Math.round(Math.min(400, Math.max(48, Math.min(w, h) / 4)));
  // Where the square is in the picture: around the point, inside the picture.
  function square(w, h, x, y) {
    const side = Math.min(sideOf(w, h), w, h);
    const left = Math.round(Math.min(w - side, Math.max(0, x * w - side / 2)));
    const top = Math.round(Math.min(h - side, Math.max(0, y * h - side / 2)));
    return { side, left, top };
  }
  // The anchor's square, its `box`; null without one.
  function squareOf(anchor) {
    const b = anchor.box;
    const ok = Array.isArray(b) && b.length === 3 && b.every(Number.isInteger) && b[2] > 0;
    return ok ? { left: b[0], top: b[1], side: b[2] } : null;
  }

  const canvas = (w, h) => {
    const c = document.createElement("canvas");
    c.width = Math.max(1, Math.round(w));
    c.height = Math.max(1, Math.round(h));
    return c;
  };
  // Grey levels of a canvas, row by row; null when the picture may not be
  // read (from another site).
  function greys(c) {
    try {
      const d = c.getContext("2d", { willReadFrequently: true }).getImageData(0, 0, c.width, c.height).data;
      const out = new Float32Array(c.width * c.height);
      for (let i = 0; i < out.length; i++) out[i] = 0.299 * d[4 * i] + 0.587 * d[4 * i + 1] + 0.114 * d[4 * i + 2];
      return out;
    } catch { return null; }
  }
  // An image or an <svg> as something to draw, with its size in its own
  // pixels; null when it has none yet. An <svg> is drawn 800 pixels on its
  // longer side, its shape as shown: the window's width and the zoom do not
  // make it another picture.
  const SVG_SIDE = 800;
  // `size`: another size to draw an <svg> at, the size of a print made when
  // it was shown in another shape.
  async function source(el, size) {
    if (el instanceof HTMLImageElement) {
      if (!el.complete) await new Promise((done) => { el.addEventListener("load", done, { once: true }); el.addEventListener("error", done, { once: true }); });
      return el.naturalWidth ? { img: el, w: el.naturalWidth, h: el.naturalHeight } : null;
    }
    if (el instanceof SVGSVGElement) {
      const r = el.getBoundingClientRect();
      if (!r.width || !r.height) return null;
      const k = SVG_SIDE / Math.max(r.width, r.height);
      const w = size ? size.w : Math.max(1, Math.round((r.width * k) / 4) * 4);
      const h = size ? size.h : Math.max(1, Math.round((r.height * k) / 4) * 4);
      const copy = el.cloneNode(true);
      copy.setAttribute("width", w);
      copy.setAttribute("height", h);
      if (!copy.getAttribute("xmlns")) copy.setAttribute("xmlns", "http://www.w3.org/2000/svg");
      // Its drawing scaled as a whole. Without a viewBox the page draws it a
      // unit to a pixel in its box: that box, before any zoom of the page.
      if (!copy.getAttribute("viewBox")) {
        copy.setAttribute("viewBox", `0 0 ${el.clientWidth || r.width} ${el.clientHeight || r.height}`);
        copy.setAttribute("preserveAspectRatio", "none");
      }
      const img = new Image();
      img.src = `data:image/svg+xml;charset=utf-8,${encodeURIComponent(new XMLSerializer().serializeToString(copy))}`;
      try { await img.decode(); } catch { return null; }
      return { img, w, h };
    }
    return null;
  }
  // The spot as a picture, from its bytes: the viewer's policy takes no data:
  // images. Rejects one that is not a spot.
  const SPOT = /^data:(image\/(?:webp|jpeg|png));base64,([A-Za-z0-9+/]+=*)$/;
  function bitmapOf(spot) {
    const m = SPOT.exec(typeof spot === "string" ? spot : "");
    if (!m) return Promise.reject(new Error("not a spot"));
    const bytes = Uint8Array.from(atob(m[2]), (ch) => ch.charCodeAt(0));
    return createImageBitmap(new Blob([bytes], { type: m[1] }));
  }

  // "W×H:hash" of the picture: its size and its pixels at 32×32 in 16 greys,
  // which another encoding of the same picture keeps.
  function printOf(s) {
    const c = canvas(32, 32);
    c.getContext("2d").drawImage(s.img, 0, 0, 32, 32);
    const g = greys(c);
    if (!g) return null;
    let a = 0x811c9dc5;
    let b = 0x01000193;
    for (const v of g) {
      const q = Math.min(15, Math.floor(v / 16));
      a = Math.imul(a ^ q, 0x01000193) >>> 0;
      b = Math.imul(b ^ (q + 7), 0x5bd1e995) >>> 0;
    }
    return `${s.w}x${s.h}:${a.toString(16).padStart(8, "0")}${b.toString(16).padStart(8, "0")}`;
  }
  const parse = (pic) => {
    const m = /^(\d{1,5})x(\d{1,5}):[0-9a-f]{16}$/.exec(pic || "");
    return m ? { w: +m[1], h: +m[2] } : null;
  };

  // The anchor's `spot`, `box` and `pic` for a point (fractions) of `el`; {} when the
  // picture cannot be read.
  async function take(el, x, y) {
    try {
      const s = await source(el);
      if (!s) return {};
      const pic = printOf(s);
      if (!pic) return {};
      const { side, left, top } = square(s.w, s.h, x, y);
      for (const size of [160, 120, 88]) {
        const out = Math.min(size, side);
        const c = canvas(out, out);
        const g = c.getContext("2d");
        g.fillStyle = "#fff"; // a transparent picture on white, as most pages show it
        g.fillRect(0, 0, out, out);
        g.drawImage(s.img, left, top, side, side, 0, 0, out, out);
        for (const q of [0.7, 0.5, 0.35]) {
          let url = c.toDataURL("image/webp", q);
          if (!url.startsWith("data:image/webp")) url = c.toDataURL("image/jpeg", q);
          if (url.length <= MAX) return { spot: url, box: [left, top, side], pic };
        }
      }
      return { pic };
    } catch { return {}; }
  }

  // Where the anchor's spot is in the picture `s` now, as fractions; null
  // when it is not found for sure. The square is looked for at the old scale of the picture's
  // pixels and at the scale of its new size, made about 24 pixels wide;
  // the best match (normalized correlation) must be close and stand out.
  async function find(s, anchor) {
    try {
      const was = parse(anchor.pic);
      const old = squareOf(anchor);
      if (!was || !old) return null;
      const shot = await bitmapOf(anchor.spot);
      const T = 24;
      const t = canvas(T, T);
      t.getContext("2d").drawImage(shot, 0, 0, T, T);
      const tg = greys(t);
      if (!tg) return null;
      const mean = tg.reduce((a, v) => a + v, 0) / tg.length;
      const tz = tg.map((v) => v - mean);
      const tn = Math.sqrt(tz.reduce((a, v) => a + v * v, 0));
      // A plain spot (an empty field, a blank margin) matches anywhere.
      if (tn / T < 6) return null;
      let best = null;
      for (const scale of new Set([1, s.w / was.w])) {
        const side = old.side * scale;
        const k = T / side;
        const W = Math.round(s.w * k);
        const H = Math.round(s.h * k);
        if (W < T || H < T || W * H > 120000) continue;
        const c = canvas(W, H);
        const g = c.getContext("2d");
        g.fillStyle = "#fff";
        g.fillRect(0, 0, W, H);
        g.drawImage(s.img, 0, 0, W, H);
        const ig = greys(c);
        if (!ig) return null;
        const scores = new Float32Array((W - T + 1) * (H - T + 1));
        let top = { v: -1, i: -1 };
        for (let y0 = 0; y0 <= H - T; y0++) {
          for (let x0 = 0; x0 <= W - T; x0++) {
            let sum = 0;
            for (let j = 0; j < T; j++) { const row = (y0 + j) * W + x0; for (let i = 0; i < T; i++) sum += ig[row + i]; }
            const m = sum / (T * T);
            let dot = 0;
            let nn = 0;
            for (let j = 0; j < T; j++) {
              const row = (y0 + j) * W + x0;
              for (let i = 0; i < T; i++) { const v = ig[row + i] - m; dot += v * tz[j * T + i]; nn += v * v; }
            }
            const v = nn > 0 ? dot / (Math.sqrt(nn) * tn) : 0;
            const at = y0 * (W - T + 1) + x0;
            scores[at] = v;
            if (v > top.v) top = { v, i: at };
          }
        }
        // The next best away from the best by half the square.
        const cols = W - T + 1;
        const bx = top.i % cols;
        const by = Math.floor(top.i / cols);
        let next = -1;
        for (let i = 0; i < scores.length; i++) {
          if (Math.abs((i % cols) - bx) > T / 2 || Math.abs(Math.floor(i / cols) - by) > T / 2) next = Math.max(next, scores[i]);
        }
        if (!best || top.v > best.v) best = { v: top.v, next, bx, by, k, side, W, H };
      }
      if (!best || best.v < 0.8 || best.v - best.next < 0.05) return null;
      // The point where it was in the square.
      const inX = (anchor.x * was.w - old.left) / old.side;
      const inY = (anchor.y * was.h - old.top) / old.side;
      const px = (best.bx / best.k + inX * best.side) / s.w;
      const py = (best.by / best.k + inY * best.side) / s.h;
      const f = (v) => Math.round(Math.min(1, Math.max(0, v)) * 1000) / 1000;
      return { x: f(px), y: f(py) };
    } catch { return null; }
  }

  // Where a pin made on another picture goes in `el` now: {x, y} where its
  // spot is found, "unsure" when the picture changed and the spot is not
  // found, null when it is the same picture or that cannot be told.
  async function follow(el, anchor) {
    const s = await source(el);
    const now = s && printOf(s);
    if (!now || now === anchor.pic) return null;
    // An <svg> shown in another shape since: compared at its print's size.
    const was = parse(anchor.pic);
    if (el instanceof SVGSVGElement && was && (was.w !== s.w || was.h !== s.h)) {
      const then = await source(el, was);
      if (then && printOf(then) === anchor.pic) return null;
    }
    return (await find(s, anchor)) || "unsure";
  }

  // Pins made on another picture, for one set of pins: the viewer's and an
  // older version shown in place each have their own, as their keys overlap.
  // place() gives where to draw a pin in `el` now: its old point until its
  // spot is found there; another `el` or `of` (what was looked for: the
  // picture's source, the anchor) looks again. `then()` once the spot is
  // found or not found in a changed picture, and then unsure(key) says which.
  function follower(then) {
    const looked = new Map();
    return {
      place(key, el, anchor, of) {
        const was = looked.get(key);
        if (was && was.el === el && was.of === of) return was.at || anchor;
        const entry = { el, of, at: null, unsure: false };
        looked.set(key, entry);
        follow(el, anchor).then((at) => {
          if (looked.get(key) !== entry || !at) return;
          if (at === "unsure") entry.unsure = true; else entry.at = at;
          then();
        });
        return anchor;
      },
      unsure: (key) => Boolean(looked.get(key)?.unsure),
      drop: (key) => looked.delete(key),
    };
  }

  // Where the anchor's point is in its spot, as fractions of the square.
  function pointIn(anchor) {
    const was = parse(anchor.pic);
    const sq = squareOf(anchor);
    if (!was || !sq) return { x: 0.5, y: 0.5 };
    const { side, left, top } = sq;
    return { x: (anchor.x * was.w - left) / side, y: (anchor.y * was.h - top) / side };
  }
  // The spot drawn on a canvas `size` pixels wide (in CSS pixels; sharp on
  // a dense screen), with a ring at the point, for the comment's card.
  function draw(anchor, size) {
    const scale = Math.min(3, window.devicePixelRatio || 1);
    const c = canvas(size * scale, size * scale);
    c.style.width = `${size}px`;
    c.style.height = `${size}px`;
    bitmapOf(anchor.spot).then((shot) => {
      const g = c.getContext("2d");
      g.drawImage(shot, 0, 0, c.width, c.height);
      const at = pointIn(anchor);
      const x = at.x * c.width;
      const y = at.y * c.height;
      // The pins' blue (--blue-fill) inside a white ring: seen on any picture.
      g.beginPath(); g.arc(x, y, 9 * scale, 0, 2 * Math.PI);
      g.lineWidth = 3 * scale; g.strokeStyle = "#fff"; g.stroke();
      g.lineWidth = 1.5 * scale; g.strokeStyle = "#0a64d8"; g.stroke();
    }, () => {});
    return c;
  }

  return { take, follower, draw, square, squareOf, pointIn };
})();
