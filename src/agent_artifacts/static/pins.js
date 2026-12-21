// Pins on a page. /a/{id}/raw appends this to HTML and includes it in the
// Markdown and text pages; it runs inside the sandbox, draws the pins in its
// own layer over the page and talks to the viewer page (its parent) only by
// postMessage. It gets keys, short labels (a number or a letter), anchors and
// styles, never comment texts or names. In pin mode (comments are open and a
// tap places one) it takes each click and cancels it, so a link or a button
// under it does not fire, and answers with its anchor. Outside it, while a
// comment's pin is lit, it holds back the next tap the same way.
(() => {
  const viewer = window.parent;
  if (viewer === window) return;
  const tell = (m) => viewer.postMessage(m, "*");

  // A closed shadow root: the page's styles and scripts cannot reach in,
  // and none of the page's own elements is touched.
  const host = document.createElement("div");
  host.style.cssText = "all:initial;position:fixed;left:0;top:0;width:100%;height:100%;"
    + "z-index:2147483647;pointer-events:none;overflow:hidden";
  const root = host.attachShadow({ mode: "closed" });
  // The pins themselves are pin.css, the same as on an image in the viewer:
  // pages.py puts its text before this script as `pinCss`. Here only the
  // outline of the element under the pointer and of a new draft's element.
  // No tokens reach a page: BLUE and TINT mirror --blue and --tint of
  // tokens.md (light values, as pin.css does).
  const BLUE = "#0a64d8";
  const TINT = `color-mix(in srgb,${BLUE} 8%,transparent)`;
  root.innerHTML = "<style>" + pinCss
    + ".box{position:absolute;display:none;box-sizing:border-box;border-radius:4px;pointer-events:none}"
    + `.hover{border:2px dashed ${BLUE};background:${TINT}}`
    + `.fresh{border:1.5px dashed ${BLUE};background:${TINT}}`
    + "</style><div class='box hover'></div><div class='box fresh'></div><div class='pins'></div>";
  const hoverBox = root.querySelector(".hover");
  const draftBox = root.querySelector(".fresh");
  const layer = root.querySelector(".pins");
  document.documentElement.append(host);

  let picking = false;
  // {key, label, anchor, tone, fill, badge, lit, history, replaced}; the key "new" is the pin of the
  // draft being written, its element outlined.
  let pins = [];
  let hovered = null;
  let reported = "";
  // Elements found for anchors, and a tag's elements with their texts, kept
  // while scrolling; dropped when the page's size or content changes.
  let found = new Map();
  let texts = new Map();
  // On an HTML page replaced since the comment, the text of the element its
  // pin went to, by key: the page's later states (another screen, a menu)
  // look for that text, as on a page not replaced. Kept while the page is,
  // with what the anchor was: a draft's key is its place in the list, and
  // another draft gets it once one is sent or deleted.
  const settled = new Map();
  const anchorOf = (a) => `${a.selector}\n${a.text}\n${a.x} ${a.y}`;
  const forget = () => { found = new Map(); texts = new Map(); };
  // The pin buttons drawn, by key, kept across
  // layouts so a pin under the pointer stays the same node.
  const drawn = new Map();
  // Code points, as the server counts them.
  const length = (s) => [...s].length;

  // The element a person points at: the nearest link, button or field, an
  // <svg> as a whole, else the nearest box that is not inline text.
  const INTERACTIVE = "a[href],button,input,select,textarea,label,summary,[role=button],[role=link]";
  function pick(target) {
    let el = target && target.nodeType === 1 ? target : target && target.parentElement;
    if (!el || !document.body.contains(el)) return document.body;
    let svg = el.closest("svg");
    while (svg && svg.ownerSVGElement) svg = svg.ownerSVGElement;
    if (svg) return svg;
    const control = el.closest(INTERACTIVE);
    if (control) return control;
    while (el !== document.body && el.parentElement && getComputedStyle(el).display === "inline") {
      el = el.parentElement;
    }
    return el;
  }

  // A selector that matches only this element: its #id, or a path of tags
  // with up to two stable classes and :nth-of-type where needed, from the
  // nearest ancestor with an id, cut from the left while it stays unique.
  const esc = (s) => CSS.escape(s);
  const goodId = (id) => id && id.length <= 64 && !/\d{4,}|^\d|:/.test(id);
  const goodClass = (c) => /^[A-Za-z][\w-]{0,40}$/.test(c) && !/\d{3,}/.test(c)
    && !/^(is-|has-|js-)|(^|-)(active|hover|focus|open|selected|show|shown|hidden|visible|current|disabled)$/.test(c);
  const only = (selector, el) => {
    try {
      const all = document.querySelectorAll(selector);
      return all.length === 1 && all[0] === el;
    } catch { return false; }
  };
  const uniqueId = (el) => goodId(el.id) && only(`#${esc(el.id)}`, el);

  function step(el) {
    let s = esc(el.localName);
    const classes = [...el.classList].filter(goodClass).slice(0, 2).map(esc);
    if (classes.length) s += `.${classes.join(".")}`;
    const siblings = el.parentElement ? [...el.parentElement.children] : [];
    const matches = (x) => { try { return x.matches(s); } catch { return true; } };
    if (siblings.some((x) => x !== el && matches(x))) {
      s += `:nth-of-type(${siblings.filter((x) => x.localName === el.localName).indexOf(el) + 1})`;
    }
    return s;
  }

  function selectorOf(el) {
    if (uniqueId(el)) return `#${esc(el.id)}`;
    const parts = [];
    for (let node = el; node && node !== document.documentElement; node = node.parentElement) {
      if (node === document.body) { parts.unshift("body"); break; }
      if (node !== el && uniqueId(node)) { parts.unshift(`#${esc(node.id)}`); break; }
      parts.unshift(step(node));
    }
    let best = parts.join(" > ");
    for (let i = 1; i < parts.length && only(parts.slice(i).join(" > "), el); i++) {
      best = parts.slice(i).join(" > ");
    }
    // `main` without its class marks today's markup: `lookup` reads another
    // selector as one of an earlier release.
    if (markdown && !/^(#|body)/.test(best)) best = best.startsWith("main.document") ? best.replace(".document", "") : `main ${best}`;
    // Too long to keep: the text alone finds it again.
    return length(best) <= 512 ? best : "";
  }

  // One line without control or bidi characters or lone surrogates (the
  // server refuses all of these), at most `n` code points.
  const clean = (s, n) => [...(s || "").replace(/[\u0000-\u001f\u007f-\u009f\u2028\u2029\u202a-\u202e\u2066-\u2069\ud800-\udfff]+/gu, " ")
    .replace(/\s+/g, " ").trim()].slice(0, n).join("").trim();

  function textOf(el) {
    const t = el.matches("input,select,textarea") ? el.placeholder || "" : el.innerText;
    return clean(t || el.getAttribute("aria-label") || el.getAttribute("alt") || el.getAttribute("title") || "", 200);
  }

  // The screen an element is on, by name. Its blocks (section, article,
  // dialog, region or labelled block, not main and not a control) from the
  // element up; the screen is the outermost one that sits beside another
  // such block (one of several screens), else the outermost one. Named by
  // its aria-label, else its own first heading, else its id; else the
  // page's title.
  const BLOCK = "section,article,dialog,[role=dialog],[role=region],[aria-label]";
  const CONTROL = "a,button,input,select,textarea,label,summary,[role=button],[role=link],svg,img";
  const isBlock = (x) => x.matches(BLOCK) && !x.matches(CONTROL) && !x.matches("main,[role=main]");
  function screenOf(el) {
    let outer = null;
    let beside = null;
    for (let x = el; x && x !== document.body; x = x.parentElement) {
      if (!isBlock(x)) continue;
      outer = x;
      if (x.parentElement && [...x.parentElement.children].some((y) => y !== x && isBlock(y))) beside = x;
    }
    const screen = beside || outer;
    let name = "";
    if (screen) {
      // Its own heading: not one inside a nested section, article or dialog.
      const NEST = "section,article,dialog,[role=dialog],[role=region]";
      const h = [...screen.querySelectorAll("h1,h2,h3")].find((x) => {
        const n = x.closest(NEST);
        return !n || n === screen || !screen.contains(n);
      });
      name = screen.getAttribute("aria-label") || (h && h.textContent) || screen.id || "";
    }
    return clean(name || document.title || "", 80);
  }
  // The page's #hash as kept with an anchor: "#" for none (the start screen).
  const hashNow = () => location.hash || "#";
  const isHash = (h) => typeof h === "string" && h.length <= 200 && /^#[\x21-\x7e]*$/.test(h);

  // A Markdown page's markup is ours and changes between releases, under
  // comments that stay. So there, when the selector leads to other text, the
  // only element that has the anchor's text is preferred. On an HTML file the
  // selector has the last word: the text may be just what the comment asked to
  // change. So it has on a Markdown file when no element or several have the
  // text and, once the file was replaced, for a cell or a link: another one
  // often says the same.
  const markdown = document.documentElement.hasAttribute("data-markdown");
  // A page of the person's own HTML, not one the service made of a file.
  const html = !markdown && !document.documentElement.hasAttribute("data-text");
  // A diagram is commented by its source, which its drawing replaces, also by a
  // click on the drawing or its controls.
  const sourceOf = (x) => clean((x.closest("div.diagram")?.querySelector("pre") || x).dataset?.mermaidSource, 200);
  // A WB.CAD specification ID ([R-…], [AC-…], [D-…], [Q-…]), which the page
  // draws as a label, the same pattern as markdown.html. An item that starts
  // with one keeps it while its words change. An item may get one later: its
  // text after the label counts too.
  const SPEC_ID = /^\[(?:R|AC|D|Q)-[A-Z0-9]+(?:-[A-Z0-9]+)*\]/;
  const plainOf = (x) => {
    const t = textOf(x);
    return SPEC_ID.test(t) ? clean(clean(x.innerText, 400).replace(SPEC_ID, ""), 200) : "";
  };
  const shows = (x, want) => textOf(x).startsWith(want) || sourceOf(x).startsWith(want)
    || (markdown && plainOf(x).startsWith(want));
  // The element the selector leads to may not be shown (in a closed <details>):
  // its text as written counts too.
  const bare = (t) => t.replace(/\s+/g, "");
  const says = (x, want) => (want ? shows(x, want) || bare(x.textContent).startsWith(bare(want)) : !textOf(x));
  // Of several elements, the one nearest in the page to `near`; the first
  // without it.
  function nearest(list, near) {
    if (list.length < 2 || !near) return list[0] || null;
    const all = [...document.body.querySelectorAll("*")];
    const at = all.indexOf(near);
    const off = (x) => Math.abs(all.indexOf(x) - at);
    return list.reduce((a, b) => (off(b) < off(a) ? b : a));
  }
  // The only element of this tag whose whole text is `want`, its text after a
  // specification ID too. A diagram's labels are not the document's.
  function ofTag(tag) {
    if (!texts.has(tag)) {
      texts.set(tag, [...document.querySelectorAll(esc(tag))].filter((x) => !x.parentElement?.closest("svg"))
        .map((x) => [x, textOf(x), sourceOf(x), plainOf(x)]));
    }
    return texts.get(tag);
  }
  function single(tag, want) {
    const same = ofTag(tag).filter(([, text, source, plain]) => text === want || source === want || plain === want);
    return same.length === 1 ? same[0][0] : null;
  }

  // The element that starts with the specification ID `id`: the block with its
  // label first (of the selector's tag when it has one), or the label itself
  // when that was what the comment was on. Of several, the nearest to `near`.
  const BLOCKS = "li,p,td,th,h1,h2,h3,h4,h5,h6,dt,dd,blockquote";
  function withId(id, want, tag, near) {
    const labels = [...document.querySelectorAll("span.spec-id")].filter((x) => x.textContent === id);
    const hits = new Set();
    for (const label of labels) {
      if (want === id) { hits.add(label); continue; }
      let block = label.parentElement?.closest(BLOCKS);
      const up = tag && block && block.parentElement?.closest(esc(tag));
      if (up && textOf(up).startsWith(id)) block = up;
      if (block && textOf(block).startsWith(id)) hits.add(block);
    }
    return nearest([...hits], near);
  }
  // The tag of a selector's last step: "li" for "ul:nth-of-type(2) > li:nth-of-type(3)".
  const tagOf = (selector) => (/(?:^|[\s>+~])([a-z][a-z0-9]*)[^\s>+~]*$/.exec(selector || "") || [])[1] || "";

  // Texts compared without a leading specification ID and case: how many
  // characters they start with in common.
  const bareId = (t) => t.replace(SPEC_ID, "").trim().toLowerCase();
  function shared(a, b) {
    let i = 0;
    while (i < a.length && a[i] === b[i]) i++;
    return i;
  }
  // Whether an element's text today could be an edit of `want`: the same start
  // or at least half of the shorter one's words. (A text that differs only in
  // its numbers is `sameShape`.)
  const words = (s) => new Set(s.match(/[\p{L}\p{N}]{3,}/gu) || []);
  function alike(text, want) {
    const a = bareId(text);
    const b = bareId(want);
    if (shared(a, b) >= Math.min(16, a.length, b.length)) return true;
    const x = words(a);
    const y = words(b);
    const common = [...x].filter((w) => y.has(w)).length;
    return common > 0 && common * 2 >= Math.min(x.size, y.size);
  }
  // An element of this tag whose text starts as `want` does for 24 characters
  // or more, its ID aside: the commented item, edited further on. Of several,
  // the nearest to `near`.
  function begins(tag, want, near) {
    const b = bareId(want);
    if (b.length < 24) return null;
    const like = ofTag(tag).filter(([x, text]) => x !== near && shared(bareId(text), b) >= 24);
    return nearest(like.map(([x]) => x), near);
  }

  // On an HTML page an element is the commented one when its whole text (the
  // first 200 characters, as written when it is not shown) is the anchor's.
  // A picture's text is its label (alt, aria-label, title): another label is
  // another picture, also when it reads alike.
  const PICTURE = "img,svg,canvas,video,picture,iframe,object";
  const same = (x, want) => textOf(x) === want || clean(x.textContent, 200) === want;
  // A value the page's script keeps changing ("1 234" to "1 250", a clock, a
  // date in numbers): the same text but its numbers, without words ("Order
  // #123" is another order than "Order #456").
  const shape = (t) => t.replace(/\d+(?:[.,:/\s-]\d+)*/g, "0");
  const sameShape = (text, want) => /\d/.test(want) && !/\p{L}{2,}/u.test(want) && shape(text) === shape(want);
  // "Step 8: Rooms", "Экран 2б: Двери", "3. Plan": a numbered title, its
  // number dropped. Steps get renumbered.
  const NUMBERED = /^\p{L}{0,12}\s*\d+\p{L}?\s*[.:)]\s*/u;
  const unnumbered = (t) => t.replace(NUMBERED, "").toLowerCase();
  // The element of this tag (any, without one: the innermost) with the
  // anchor's text; else one with the anchor's numbered title under another
  // number (a title of 8 characters or more may go on). Of several, the
  // nearest to `near`.
  function byText(tag, want, near) {
    const all = [...document.body.querySelectorAll(tag ? esc(tag) : "*")]
      .filter((x) => x !== host && !x.parentElement?.closest("svg"));
    const innermost = (list) => (tag ? list : list.filter((x) => !list.some((y) => y !== x && x.contains(y))));
    let hits = innermost(all.filter((x) => same(x, want)));
    if (hits.length) return nearest(hits, near);
    const plain = unnumbered(want);
    if (plain === want.toLowerCase() || !plain) return null;
    // A short title as it was; a longer one may have got more words since.
    const renumbered = (t) => {
      const u = unnumbered(t);
      return u !== t.toLowerCase() && (u === plain || (length(plain) >= 8 && u.startsWith(plain)));
    };
    hits = innermost(all.filter((x) => renumbered(textOf(x)) || renumbered(clean(x.textContent, 200))));
    return nearest(hits, near);
  }

  // Where a selector of an earlier release leads in today's markup and, when it
  // reads as one made before 0.9.4, its number today: less than 1 for front
  // matter. Then the document was right in <body>, front matter was shown as
  // text and a diagram was a <pre>, so the number counts them too. From 0.9.5 to
  // 0.11.0 each table was in a <div>, counted with the diagrams' ones.
  const front = JSON.parse(document.documentElement.dataset.front || "{}");
  const KINDS = { pre: "pre,div.diagram", div: "div:not(.diagram)" };
  function translated(selector, at) {
    const [, tag, n = 1, rest = ""] = /^(?:body > )?(?!body|main)(\w+)(?::nth-of-type\((\d+)\))?( > .*)?$/.exec(selector) || [];
    if (!tag) {
      return [at(selector.replace(/^body > (?!main)/, "body > main > ")
        .replace(/div\.table-wrap:nth-of-type\((\d+)\)( > table)?/, "table:nth-child($1 of table,div)")
        .replace(/div\.table-wrap( > table)?/, "table")
        .replace(/div\.diagram:nth-of-type\((\d+)\)/, "div.diagram:nth-child($1 of table,div)"))];
    }
    const number = n - (front[tag] || 0);
    const el = at(`body > main > :nth-child(${number} of ${KINDS[tag] || tag})${rest}`);
    return [el?.matches("div.diagram") ? el.querySelector("pre") : el, number];
  }

  // The selector first; if it matches nothing, the first element whose
  // visible text starts with the anchor's text, the innermost such. `replaced`:
  // the file was replaced after the comment. On a Markdown page an anchor that
  // starts with a specification ID goes by the ID; see below for a replaced
  // file. On an HTML page the element must have the anchor's text, see below.
  function lookup(anchor, replaced) {
    const at = (selector) => {
      try {
        const el = selector ? document.querySelector(selector) : null;
        return el === host ? null : el;
      } catch { return null; } // a bad selector
    };
    const want = anchor.text;
    const right = (x) => Boolean(x) && says(x, want);
    let el = at(anchor.selector);
    if (markdown && anchor.selector && !anchor.selector.startsWith("main ")) {
      const [now, number] = translated(anchor.selector, at);
      if (right(now)) el = now;
      // In a replaced file the untranslated number may lead to a neighbour that
      // still has the text the comment asked to change.
      else if (number !== undefined) { if (replaced || !right(el)) el = number < 1 ? null : now || el; }
      // A later release counted diagrams alone: this one may be another now.
      else if (!right(el) && !now?.closest("div.diagram")) el = el || now;
    }
    // An item with a specification ID is found by it: the item with the ID
    // gone, the pin is not drawn.
    const id = markdown && want ? SPEC_ID.exec(want) : null;
    if (id && !right(el)) return withId(id[0], want, tagOf(anchor.selector), el);
    if (markdown && want && el && !right(el) && !(replaced && el.matches("td,th,a"))) {
      // The controls of a diagram all have its source: its drawing stands for them.
      el = single(el.localName, want) || (el.closest("div.diagram") && single("pre", want)) || el;
      // In a replaced file an element at the old place that reads otherwise may
      // be the commented one rewritten as asked: it keeps the pin. Not when an
      // element starts as the comment's did, and not when it has its own
      // specification ID: another item took the place.
      if (replaced && !right(el) && !el.closest("div.diagram") && !alike(textOf(el), want)) {
        el = begins(el.localName, want, el) || (SPEC_ID.test(textOf(el)) ? null : el);
      }
    }
    // An HTML page: another screen of an app or a closed menu can put another
    // element where the selector leads, or take the commented one away.
    // In a replaced file an element there that reads otherwise may be the
    // commented one changed as asked, not a picture: another label is
    // another picture. Gone in a replaced file, it may be anywhere with its
    // text: see below.
    if (html && want) {
      if (el) {
        if (same(el, want) || (replaced && !el.matches(PICTURE))) return el;
        return byText(tagOf(anchor.selector) || el.localName, want, el)
          || (!el.matches(PICTURE) && (alike(textOf(el), want) || sameShape(textOf(el), want)) ? el : null);
      }
      el = byText(tagOf(anchor.selector), want, null);
      if (el || !replaced) return el;
    }
    if (!el && want) {
      const raw = (x) => x.dataset?.mermaidSource || x.textContent || x.getAttribute("alt") || "";
      const starts = (x) => x !== host && raw(x).replace(/\s+/g, " ").includes(want) && shows(x, want);
      el = [...document.body.querySelectorAll("*")].find(starts) || null;
      for (let inner = el; inner; inner = [...inner.children].find(starts)) el = inner;
    }
    return el;
  }
  // The page's own markup can break a lookup (a form's field named innerText
  // takes the property's place): that pin is not found, the others are drawn.
  function find(pin) {
    try {
      const was = settled.get(pin.key);
      if (was && was.of === anchorOf(pin.anchor)) return lookup({ ...pin.anchor, text: was.text }, false);
      const el = lookup(pin.anchor, pin.replaced);
      if (html && pin.replaced && el && textOf(el)) settled.set(pin.key, { of: anchorOf(pin.anchor), text: textOf(el) });
      else settled.delete(pin.key);
      return el;
    } catch { return null; }
  }
  const visible = (el) => Boolean(el && el.getClientRects().length);

  // A pin on a picture that the file's replacement changed (a new
  // screenshot) goes to where its spot is now (spots.js), once found; until
  // then and without it, to its old point. By key: the picture, its source,
  // what the anchor was (see `settled`) and the point found.
  const moved = new Map();
  const srcOf = (el) => (el instanceof HTMLImageElement ? el.currentSrc || el.src : "");
  function pointOf(pin, el) {
    const { anchor, key } = pin;
    if (!pin.replaced || !anchor.spot || !anchor.pic || !el.matches("img,svg")) { moved.delete(key); return anchor; }
    const was = moved.get(key);
    const of = `${srcOf(el)}\n${anchorOf(anchor)}\n${anchor.pic}`;
    if (was && was.el === el && was.of === of) return was.at || anchor;
    const entry = { el, of, at: null, unsure: false };
    moved.set(key, entry);
    spots.follow(el, anchor).then((at) => {
      if (moved.get(key) !== entry || !at) return;
      // Not found in the changed picture: the viewer says so.
      if (at === "unsure") entry.unsure = true; else entry.at = at;
      schedule(true);
    });
    return anchor;
  }

  function located(pin) {
    const { key } = pin;
    if (!found.has(key)) found.set(key, find(pin));
    const el = found.get(key);
    if (!el || !el.isConnected || !visible(el)) return null;
    const r = el.getBoundingClientRect();
    const at = pointOf(pin, el);
    return { el, r, x: r.left + at.x * r.width, y: r.top + at.y * r.height };
  }

  function outline(box, el) {
    const r = el && el.getBoundingClientRect();
    box.style.display = r && (r.width || r.height) ? "block" : "none";
    if (box.style.display === "none") return;
    box.style.left = `${r.left - 3}px`;
    box.style.top = `${r.top - 3}px`;
    box.style.width = `${r.width + 6}px`;
    box.style.height = `${r.height + 6}px`;
  }

  // Badge marks, the same as in the viewer: pages.py puts pin-marks.js
  // before this script.
  const { BADGES, badge, inside, dotColour } = pinMarks;
  const FILLS = ["line", "solid", "rej"];
  const TONES = { own: "own", other: "", agent: "ag" };

  // The pin `key` at (x, y): an existing button is moved, and only what
  // changed is set, so a lit pin's pulse does not start over.
  function pinAt(key, label, badgeName, history, x, y, ...classes) {
    let b = drawn.get(key);
    if (!b) {
      b = document.createElement("button");
      b.type = "button";
      b.dataset.key = key;
      layer.append(b);
      drawn.set(key, b);
    }
    // By the selected pin's size (36px, 45px large), so a pin keeps its
    // side when selected.
    const lit = layer.classList.contains("pins-big") ? 45 : 36;
    if (x + lit > window.innerWidth) classes.push("left");
    if (y < lit) classes.push("down");
    const className = ["pin", ...classes].filter(Boolean).join(" ");
    if (b.className !== className) b.className = className;
    const tag = pinMarks.historyTagText(history);
    if (b.dataset.label !== label || b.dataset.badge !== badgeName || b.dataset.history !== tag) {
      b.dataset.label = label;
      b.dataset.badge = badgeName;
      b.dataset.history = tag;
      b.replaceChildren(inside(label));
      // The label says what the mark and the version count mean.
      b.setAttribute("aria-label", pinMarks.nameOf(label, history));
      if (badgeName) b.append(badge(badgeName));
      if (tag) b.append(pinMarks.historyTag(tag));
    }
    if (b.style.left !== `${x}px`) b.style.left = `${x}px`;
    if (b.style.top !== `${y}px`) b.style.top = `${y}px`;
  }

  // Draws the pins where their elements are now and tells the viewer which
  // were not found.
  function layout() {
    const shown = new Set();
    const missing = [];
    // Of the missing, those whose element is there but not shown.
    const hidden = [];
    const historyBoxes = new Map();
    let fresh = null;
    for (const p of pins) {
      const at = located(p);
      if (!at) {
        missing.push(p.key);
        const el = found.get(p.key);
        // Its element is here but not shown, or it was on another #screen.
        // An HTML page not replaced since has it in another of its states (a
        // screen drawn by its script, a menu made when it opens).
        const elsewhere = (isHash(p.anchor.hash) && hashNow() !== p.anchor.hash)
          || (html && Boolean(p.anchor.text) && (!p.replaced || settled.get(p.key)?.of === anchorOf(p.anchor)));
        if ((el && el.isConnected) || elsewhere) hidden.push(p.key);
        continue;
      }
      pinAt(p.key, p.label, p.badge, p.history, at.x, at.y, TONES[p.tone], p.fill !== "solid" && p.fill, p.lit && "lit");
      shown.add(p.key);
      // Keep the supplementary label off a local marked element. A whole
      // page or section isn't a control we can fit a note around.
      if (p.history && at.r.height < innerHeight / 2) historyBoxes.set(p.key, at.r);
      if (p.key === "new") fresh = at.el;
    }
    for (const [key, b] of drawn) {
      if (!shown.has(key)) { b.remove(); drawn.delete(key); }
    }
    pinMarks.fitHistory(drawn.values(), { left: 0, top: 0, right: innerWidth, bottom: innerHeight }, historyBoxes);
    outline(draftBox, fresh);
    outline(hoverBox, picking && hovered);
    // Drawn at their old point on a picture that changed, their spot not found.
    const unsure = [...shown].filter((key) => moved.get(key)?.unsure);
    const report = JSON.stringify([missing, hidden, unsure]);
    if (report !== reported) {
      reported = report;
      tell({ type: "placed", missing, hidden, unsure });
    }
  }

  let queued = false;
  function schedule(again = false) {
    if (again) forget();
    if (queued) return;
    queued = true;
    requestAnimationFrame(() => { queued = false; layout(); });
  }

  // Zoom of the page alone, see zoom.js (pages.py puts it before this
  // script). Its listeners come first, as pin mode stops a touchend below.
  // Zoomed, <body> is scaled from its top left corner, and its inline
  // transform is put back as it was at 1x.
  let zoom = 1;
  let bodyStyle = null;
  // The style attribute <body> has after the zoom's own last write: that
  // change moves no element, so it does not make the pins look again.
  let zoomedStyle = null;
  pageZoom.attach(window, {
    max: 4,
    scale: () => zoom,
    setScale: (s) => {
      const body = document.body;
      if (!body) return;
      if (s === 1 && bodyStyle) {
        body.style.transform = bodyStyle.transform;
        body.style.transformOrigin = bodyStyle.origin;
        bodyStyle = null;
      } else if (s !== 1) {
        if (!bodyStyle) bodyStyle = { transform: body.style.transform, origin: body.style.transformOrigin };
        body.style.transformOrigin = "0 0";
        body.style.transform = `scale(${s})`;
      }
      zoomedStyle = body.getAttribute("style");
      zoom = s;
      schedule();
    },
    box: () => {
      const r = document.body ? document.body.getBoundingClientRect() : { left: 0, top: 0 };
      return { left: r.left, top: r.top };
    },
    scrollBy: (x, y) => window.scrollBy({ left: x, top: y, behavior: "instant" }),
    // Along an axis the page does not scroll by itself (overflow hidden on
    // the window: the root's, or the body's when the root's is visible), a
    // script still scrolls it: one finger moves it there while zoomed.
    locked: () => {
      const root = getComputedStyle(document.documentElement);
      const body = document.body ? getComputedStyle(document.body) : root;
      const of = (axis) => (root[axis] === "visible" ? body[axis] : root[axis]);
      return { x: /hidden|clip/.test(of("overflowX")), y: /hidden|clip/.test(of("overflowY")) };
    },
    // Not in pin mode, on a pin, or on anything the page acts on (its
    // second tap is the page's, a button pressed twice gets both).
    doubleTap: (e) => !picking && !fromLayer(e) && !acts(e.target),
    // Where the page keeps the browser from zooming (touch-action without
    // pinch-zoom: a map, a canvas, a whole page), it zooms by itself or not
    // at all.
    own: (e) => {
      for (let el = e.target instanceof Element ? e.target : null; el; el = el.parentElement) {
        const t = getComputedStyle(el).touchAction;
        if (t && t !== "auto" && !/pinch-zoom|manipulation/.test(t)) return true;
      }
      return false;
    },
  });

  // The layer's shadow root is closed: from out here its pins are the host.
  const fromLayer = (e) => e.target === host;

  // A press is a tap when it lifts within 500 ms and 10 px of where it
  // began; told by the pointer's own events, as a click's point is not
  // always where the finger was. Followed before anything below stops it.
  // While a comment's pin is lit and drawn outside pin mode, a primary
  // press off the pins is held: its down events reach the page (a drag, a
  // slider or a scroll work as ever, and let it go), but once it lifts as
  // a tap, the rest of it and its click do not, and it only lets go of the
  // comment (`blank`). The next press is the page's. While the viewer
  // would keep the comment (a reply typed, an edit changed), it says
  // `hold: false` and the page gets its taps.
  let press = null;
  let held = false;
  let hold = true;
  const selected = () => hold && pins.some((p) => p.lit && p.key !== "new" && drawn.has(p.key));
  window.addEventListener("pointerdown", (e) => {
    if (e.isPrimary) held = !picking && e.button === 0 && !fromLayer(e) && selected();
    const selection = window.getSelection();
    press = picking || !e.isPrimary || (!held && selection && !selection.isCollapsed) ? null
      : { x: e.clientX, y: e.clientY, at: performance.now(), tap: false, up: false };
  }, { capture: true, passive: true });
  const near = (e) => Math.hypot(e.clientX - press.x, e.clientY - press.y) <= 10;
  window.addEventListener("pointermove", (e) => {
    if (held && press && e.isPrimary && !near(e)) held = false;
  }, { capture: true, passive: true });
  window.addEventListener("pointerup", (e) => {
    if (press && e.isPrimary) {
      press.tap = near(e) && performance.now() - press.at <= 500;
      press.up = true;
      if (!press.tap) held = false;
    }
  }, { capture: true, passive: true });
  // A scroll took the press: it has no click to hold back.
  window.addEventListener("pointercancel", () => { press = null; held = false; }, true);

  // Pin mode, and a held press once it lifted as a tap: the presses around
  // a click stop here too, so menus that open on a press stay shut, and a
  // control takes no focus (on a touch screen the mouse events come after
  // the lift); scrolling is left alone. A held press's down events
  // (pointerdown, and a mouse's own mousedown) reach the page, as its
  // touchstart does.
  function swallow(e) {
    if (fromLayer(e) || !(picking || held)) return;
    if (!picking && (e.type === "pointerdown" || (e.type === "mousedown" && !(press && press.up)))) return;
    e.stopImmediatePropagation();
    if (e.type === "dblclick" || e.type === "auxclick" || e.type === "mousedown") e.preventDefault();
  }
  for (const type of ["pointerdown", "mousedown", "pointerup", "mouseup", "touchend", "dblclick", "auxclick"]) {
    window.addEventListener(type, swallow, true);
  }
  // A held tap's click: cancelled, and it lets go. A keyboard "click" (no
  // detail) is no press and stays the page's.
  window.addEventListener("click", (e) => {
    if (!held || picking || fromLayer(e) || e.detail === 0) return;
    held = false;
    press = null;
    e.stopImmediatePropagation();
    e.preventDefault();
    tell({ type: "blank" });
  }, true);
  window.addEventListener("click", (e) => {
    if (!picking || fromLayer(e)) return;
    e.stopImmediatePropagation();
    e.preventDefault();
    hovered = null;
    const el = pick(e.target);
    const r = el.getBoundingClientRect();
    // A keyboard "click" has no point: the middle of the element.
    const keyboard = e.detail === 0 && !e.clientX && !e.clientY;
    const fraction = (v, size) => (keyboard || !size ? 0.5 : Math.round(Math.min(1, Math.max(0, v / size)) * 1000) / 1000);
    const anchor = {
      type: "element",
      selector: selectorOf(el),
      text: (markdown && sourceOf(el)) || textOf(el),
      x: fraction(e.clientX - r.left, r.width),
      y: fraction(e.clientY - r.top, r.height),
      width: Math.max(1, Math.round(window.innerWidth)),
    };
    const screen = screenOf(el);
    if (screen) anchor.screen = screen;
    // Kept only whole: a cut one would never match the page's again.
    if (isHash(hashNow())) anchor.hash = hashNow();
    // On a picture, what is under the point too (spots.js).
    const taken = el.matches("img,svg") && !keyboard ? spots.take(el, anchor.x, anchor.y) : Promise.resolve({});
    taken.then((more) => {
      // A spot only with the rest of it.
      if (more.spot) Object.assign(anchor, { spot: more.spot, box: more.box, pic: more.pic });
      tell({ type: "anchor", anchor });
    });
    schedule();
  }, true);
  window.addEventListener("pointermove", (e) => {
    if (!picking || e.pointerType !== "mouse") return;
    const el = fromLayer(e) ? null : pick(e.target);
    if (el !== hovered) { hovered = el; outline(hoverBox, el); }
  }, { capture: true, passive: true });
  document.addEventListener("mouseleave", () => { hovered = null; outline(hoverBox, null); });

  // A pin: its comment opens in the viewer. On a phone a pin's tap area is
  // larger than the pin, so the pin nearest to the finger wins.
  layer.addEventListener("click", (e) => {
    const hit = e.target.closest(".pin");
    if (!hit) return;
    e.preventDefault();
    e.stopPropagation();
    let best = hit;
    let distance = Infinity;
    for (const pin of e.detail ? drawn.values() : []) {
      const r = pin.getBoundingClientRect();
      const d = (r.left + r.width / 2 - e.clientX) ** 2 + (r.top + r.height / 2 - e.clientY) ** 2;
      if (d < distance) { distance = d; best = pin; }
    }
    tell({ type: "pin", key: best.dataset.key });
  });

  // A link to another file or project of the service: a plain left click
  // asks the viewer to open it in its own tab (the frame cannot show the
  // viewer page, and has no way to move the tab itself). Pin mode and a
  // held press take the click before this. A link with a modifier key, a
  // target other than the frame itself, `download`, or one the page's own
  // script already handled behaves as before. pages.py puts links.js before this script.
  window.addEventListener("click", (e) => {
    if (picking || e.defaultPrevented || e.button !== 0
      || e.ctrlKey || e.metaKey || e.shiftKey || e.altKey) return;
    const link = e.target instanceof Element ? e.target.closest("a[href],area[href]") : null;
    if (!(link instanceof HTMLAnchorElement || link instanceof HTMLAreaElement)) return;
    const base = document.querySelector("base[target]");
    const where = (link.getAttribute("target") ?? (base ? base.getAttribute("target") : "")).toLowerCase();
    if ((where && where !== "_self") || link.hasAttribute("download")) return;
    const to = pageLinks.target(link.getAttribute("href"), location.href);
    if (!to) return;
    e.preventDefault();
    tell({ type: "open", path: to.path, fragment: to.fragment });
  });

  // Outside pin mode, with no pin lit (a selected comment without a pin
  // here, or folded to the strip), a tap on an empty spot of the page tells
  // the viewer too, which lets go of the selected comment. Only a plain
  // tap: not one that moved (a scroll or a drag) or was held, not a double
  // click, one with a modifier key or one begun over selected text (those
  // handle text), and
  // not on anything the page may act on: a control, a canvas, an element
  // with a widget role, an editable element, one in the tab order, one
  // with an onclick or a pointer cursor. A click the page's own script
  // cancelled is left alone; one it stopped never gets here.
  // Widget roles only: a landmark or a structure role (main, region,
  // article…) often wraps the whole page.
  const WIDGETS = "button link tab menuitem menuitemcheckbox menuitemradio checkbox radio switch option"
    + " slider spinbutton textbox searchbox combobox treeitem gridcell scrollbar";
  const ACTS = `${INTERACTIVE},area[href],canvas,${WIDGETS.split(" ").map((r) => `[role=${r}]`).join(",")},`
    + "[contenteditable]:not([contenteditable=false]),[tabindex]:not([tabindex=\"-1\"]),[onclick],video,audio,iframe,embed,object";
  function acts(target) {
    for (let x = target instanceof Element ? target : null; x; x = x.parentElement) {
      if (x.matches(ACTS) || getComputedStyle(x).cursor === "pointer") return true;
    }
    return false;
  }
  // A tap (see `press` above) that nothing held back.
  window.addEventListener("click", (e) => {
    const tapped = press && press.tap;
    press = null;
    if (picking || !tapped || e.defaultPrevented || e.button !== 0 || e.detail !== 1 || fromLayer(e)
      || e.ctrlKey || e.metaKey || e.shiftKey || e.altKey) return;
    if (!(e.target instanceof Element) || acts(e.target)) return;
    tell({ type: "blank" });
  });

  // Escape in pin mode reaches the viewer too while the focus is in the page.
  window.addEventListener("keydown", (e) => {
    if (e.key === "Escape" && picking) tell({ type: "escape" });
  }, true);

  // The frame may be narrow even in a desktop viewer. Only its parent can
  // enable the shortcut. Let the shared page handle the key first.
  let commentShortcut = false;
  window.addEventListener("keydown", (e) => {
    if (!e.isTrusted || !commentShortcut || reviewKeys.command(e) !== "toggle-comments") return;
    e.preventDefault();
    tell({ type: "toggle-comments" });
  });

  // Scrolls the pin's point, not just its element, to the middle: inside
  // any scrolling box around it, then in the window.
  function reveal(pin) {
    const { anchor } = pin;
    const el = find(pin);
    if (!visible(el)) return;
    const point = (box) => {
      const r = el.getBoundingClientRect();
      return { top: r.top + anchor.y * r.height - box.top - box.height / 2,
        left: r.left + anchor.x * r.width - box.left - box.width / 2 };
    };
    // A box inside the zoomed <body> scrolls in its own px: the distance
    // on screen divided by the zoom. The window scrolls in screen px.
    for (let box = el.parentElement; box && box !== document.documentElement; box = box.parentElement) {
      const scrolls = box.scrollHeight > box.clientHeight || box.scrollWidth > box.clientWidth;
      if (scrolls && /auto|scroll/.test(getComputedStyle(box).overflow)) {
        const d = point(box.getBoundingClientRect());
        box.scrollBy({ top: d.top / zoom, left: d.left / zoom });
      }
    }
    const smooth = !window.matchMedia("(prefers-reduced-motion: reduce)").matches;
    window.scrollBy({
      ...point({ top: 0, left: 0, height: window.innerHeight, width: window.innerWidth }),
      behavior: smooth ? "smooth" : "auto",
    });
  }

  // What the viewer sends is checked like anything from outside.
  const isAnchor = (a) => a && typeof a === "object" && a.type === "element"
    && typeof a.selector === "string" && length(a.selector) <= 512
    && typeof a.text === "string" && length(a.text) <= 200
    && [a.x, a.y].every((v) => typeof v === "number" && v >= 0 && v <= 1);
  const isKey = (k) => typeof k === "string" && /^[A-Za-z0-9_-]{1,24}$/.test(k);
  window.addEventListener("message", (e) => {
    if (e.source !== viewer) return;
    const m = e.data;
    if (!m || typeof m !== "object") return;
    if (m.type === "hello") {
      // The viewer starts over: it gets the next report even if unchanged.
      reported = "";
      tell({ type: "ready" });
    } else if (m.type === "comment-shortcut") {
      commentShortcut = m.enabled === true;
    } else if (m.type === "mode") {
      picking = m.on === true;
      hovered = null;
      schedule();
    } else if (m.type === "pins" && Array.isArray(m.pins) && m.pins.length <= 500) {
      pins = m.pins.filter((p) => p && isKey(p.key) && typeof p.label === "string"
        && length(p.label) <= 3 && isAnchor(p.anchor))
        .map((p) => ({ key: p.key, label: p.label, anchor: p.anchor,
          tone: Object.prototype.hasOwnProperty.call(TONES, p.tone) ? p.tone : "other",
          fill: FILLS.includes(p.fill) ? p.fill : "solid",
          badge: Object.prototype.hasOwnProperty.call(BADGES, p.badge) ? p.badge : "", lit: p.lit === true,
          history: p.history, replaced: p.replaced === true }));
      // How they look (the viewer's Settings): large, whose by shape too,
      // and the dot's colour. Set even when red, so the page's own --dot,
      // inherited into the layer, is never used.
      layer.classList.toggle("pins-big", m.big === true);
      layer.classList.toggle("pins-shaped", m.shaped === true);
      layer.style.setProperty("--dot", dotColour(m.dot));
      layer.style.setProperty("--pin-text-scale", m.textSize === "larger" ? "1.3" : m.textSize === "normal" ? "1" : "1.15");
      hold = m.hold !== false;
      schedule(true);
    } else if (m.type === "show" && isKey(m.key)) {
      const pin = pins.find((p) => p.key === m.key);
      if (!pin) return;
      // On another screen with an address: go there first, then show it once
      // the page has drawn that screen.
      if (!visible(find(pin)) && isHash(pin.anchor.hash) && hashNow() !== pin.anchor.hash) {
        // Replaced, not pushed: Back leaves the viewer, not the page's screens.
        // From this page's own address, not a relative one: a <base href>
        // would take the frame elsewhere.
        const to = new URL(location.href);
        to.hash = pin.anchor.hash;
        location.replace(to.href);
        // Shown once the page has drawn that screen: tried for up to a second.
        let tries = 0;
        const later = () => {
          forget();
          layout();
          if (visible(find(pin))) reveal(pin);
          else if (++tries < 10) setTimeout(later, 100);
        };
        setTimeout(later, 60);
        return;
      }
      reveal(pin);
    }
  });
  window.addEventListener("scroll", () => schedule(), { capture: true, passive: true });
  window.addEventListener("resize", () => schedule(true));
  // A screen shown by :target changes nothing in the DOM.
  window.addEventListener("hashchange", () => schedule(true));
  new ResizeObserver(() => schedule(true)).observe(document.documentElement);
  new MutationObserver((records) => {
    const body = document.body;
    const own = (r) => r.type === "attributes" && r.target === body && r.attributeName === "style"
      && body.getAttribute("style") === zoomedStyle;
    if (!records.every(own)) schedule(true);
  }).observe(document.documentElement, {
    subtree: true, childList: true, attributes: true, characterData: true,
  });
  tell({ type: "ready" });
})();
