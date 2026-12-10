# Browser extension: screenshot series and prototypes

Status: wireframes accepted for implementation on 2026-12-10; slices 1 (limits)
and 2 (the series) built, 3–5 not yet.
Builds on the [browser extension](browser-extension.md).

A person walks through an interface in their own browser and sends it for
discussion as one file: a series of frames, taken by hand or by recording their
clicks. With **page structure** on, a second file carries each page's markup,
and an agent builds a clickable prototype from it without reaching the
interface itself: everything was captured in the person's browser.

Where this plan differs from the wireframes it says so ("Unlike the
wireframes").

## Step 1: the series

### Taking frames

- **Add to series**: the shortcut Alt+Shift+S (the extension's `commands`,
  changeable in the browser's shortcut settings), an item in the page's context
  menu under **Agent Artifacts**, and a button in the popup. It adds the visible
  area of the active tab at once, without opening the popup. The badge shows
  the number of frames and blinks. The shortcut and the menu give the
  extension `activeTab` for that page, which the capture needs.
- **Add to series in 3 s**: in the context menu and the popup. The badge counts
  3-2-1 in blue, then the frame is taken, so a menu or tooltip the person opens
  meanwhile is in it. Menus the operating system draws (a native `<select>`
  list, a `title` tooltip, the browser's own menus) are not in the tab's image
  and never appear in a frame.
- **Open series** in the context menu opens the series tab.
- **Record**: in the popup, or Alt+Shift+R. The person clicks through the
  interface themselves.
  - Starting asks for access to the tab's site (the package's optional host
    access, once per site): the click script needs it. In Firefox it asks for
    access to all sites instead, which the package already lists as optional:
    Firefox drops `activeTab` on each page load, and the capture needs one or
    the other. Alt+Shift+R on a site without access opens the popup, where
    **Record** asks: a permission request needs a click in the extension.
  - The recording stays on the origin (scheme, host and port) where Record
    started: in Chrome it runs on `activeTab`, which lasts only that long, and
    in both browsers the click script is registered for that origin alone.
    Leaving it (even for another host of the same domain), or switching to
    another tab, stops the recording, and the popup says why.
  - The recording lives in the background script with its state in the
    extension's storage. The click script is registered for that origin
    (`scripting.registerContentScripts` with `persistAcrossSessions: false`),
    stays silent in any tab but the recorded one, and is unregistered on Stop.
    So the recording survives the popup closing, Chrome stopping an idle
    background worker, and page loads; a browser restart ends it, and the
    frames taken stay.
  - The first frame is taken at the start. For each press of the main button
    the click script keeps the point (as a fraction of the visible area) and
    what was pressed: the accessible name or text of the nearest link, button
    or element with a role, up to 60 characters, with its tag and role. The
    press belongs to the frame on screen:
    - if a frame is still waiting for the page to answer the previous press,
      it is taken as soon as the browser allows (Chrome: two captures a
      second), and this press is noted on it;
    - if the page scrolled, had input or its DOM changed since its last frame,
      that frame is taken again and replaces it, so the mark lands on what was
      pressed. A CSS hover changes no DOM and is not noticed.
  - The next frame is taken once the page has answered: a new page has loaded,
    or the page has been still for 300 ms, at most 2 s after the press.
  - Typing is not recorded, and neither is scrolling: a frame shows what was
    on screen, password fields masked as the browser shows them. Presses in
    other tabs, in the browser's own interface or inside frames from another
    site are not seen.
  - The badge shows a red dot and the number of frames. **Stop** in the popup,
    the same shortcut or closing the tab ends the recording.
  - Frames taken by hand and recorded ones mix in one series.
- Frames are the visible area in both browsers: Full page stays a single
  screenshot's option.

### Keeping the series

- One series per browser profile, kept in the extension's own storage
  (IndexedDB) until it is published or cleared, so it survives a browser
  restart. Nothing reaches the server before **Publish series**.
- Each frame keeps its image, the time, the tab's title, the page's address
  without its query and `#` part, its press if recorded, and the snapshot of
  its page (step 2). The snapshot is taken with every frame, because it has to
  be the page of that moment; it stays in the browser unless the person sends
  it.
- A series holds at most 100 frames; the size against the server's file limit
  usually ends it earlier (see the series tab).
- With a series started the popup shows **Series · N frames**: thumbnails,
  **Add frame**, **In 3 s**, **Record** and **Review and publish**. Without one
  it is the screenshot popup of today with **Add to series** under the preview.

### The series tab

**Review and publish** (or **Open series**) opens the extension's own page in a
tab:

- Frames large, in order. Under each the tab's title and address as they will
  be published, and an optional caption. A recorded frame suggests one,
  `Clicked “<what>”`, and shows a red mark where the press was.
- Arrows or dragging reorder frames; ✕ removes one. **Clear series** removes
  all, with Undo.
- On the right the fields of the screenshot popup, **Title**, **Agent** and
  **Project**, then the page-structure checkbox (step 2) and **Publish series**.
  Under it the size of each file against the server's file limit, which applies
  to each file on its own. Over the limit **Publish series** is disabled and the
  line says to remove frames. Unlike the wireframes, the size is shown per
  file, not as one sum.
- After publishing the tab shows **Open** and **Copy link** for the series (and
  the structure's file), and the series is cleared. Unlike the wireframes,
  which put them in the popup: **Publish series** is pressed in the tab.
- A failure keeps the series; **Retry** sends the same bytes under the same
  `Idempotency-Key`, so it never creates a second file. The file is built at
  the first **Publish series** and kept with its key in IndexedDB until it is
  published or the series changes.

### The published series

One HTML file uploaded as the chosen agent, like a screenshot:

- Frames in order, each a `<figure>` with its number, caption, title and
  address, the image embedded (the viewer's sandbox loads nothing from the
  network) as `<img alt="Frame N" style="display:block">`, and the press mark
  over a recorded frame with `pointer-events: none`. A pin on a frame then lands
  on the image, and its comment row names the frame.
- The series data (`<script type="application/json" id="series">`: frames with
  caption, title, address, time and press) is in the file, so an agent reads the
  presses without step 2.

## Step 2: page structure for a prototype

- **Include page structure, so the agent can build a prototype** in the series
  tab, off by default. When on, a warning: the structure holds the text and
  layout of these pages, without passwords or cookies; check that it shows
  nothing private.
- The snapshot of a page is its markup as the browser shows it at that moment,
  taken by a script in the page:
  - removed: `<script>`, `<template>`, `<noscript>`, event-handler attributes,
    elements that are not rendered (`display: none`, `hidden`), the values of
    hidden and password inputs, and `<meta>` tags whose name says token or
    CSRF;
  - styles taken from the page's style sheets as the browser holds them
    (CSSOM), so rules added by scripts and constructed sheets are kept; a sheet
    from another site that the page cannot read is fetched when the extension
    has access to that site, otherwise kept as a link;
  - addresses in the markup (links, images, fonts, frames) kept absolute,
    without their query and `#` part; the frame image shows what the images
    looked like;
  - open shadow roots serialized where the browser can;
  - a page over 5 MB is left without its structure, said in the series tab.
- **Publish series** then uploads a second file to the same project,
  `<title> — page structure.zip`: `series.json` (the series data with file
  names) and `frame-N.html` per frame. The images are not repeated: the agent
  takes them from the series file. Unlike the wireframes, which named the
  data `clicks.json`. The extension builds the zip itself
  (`CompressionStream`), without a library.
- The agent skill gets a workflow: download both files, build one clickable
  HTML prototype with a screen per frame, transitions from the recorded presses
  (a press on frame N leads to frame N+1; without a recording, from links and
  buttons), menus from frames that show them open, and publish it to the same
  project. The series stays next to it as the "before".

## Server

Unlike the wireframes ("the server does not change"), one change. An account
key acting as an agent (`X-Artifacts-Agent`) may also call `GET /api/v1/me`,
for that agent's `limits` and quota: the series tab shows the size against
`limits.max_file_bytes`. Everything else is today's API.

## Not in scope

Recording typing or video, capturing pages the person did not open, and
editing a series after publishing: it is published again.

## Slices

Each slice is a separate reviewed pull request and updates the design
references, the user guide and `docs/contract.md` (which lists the extension's
permissions) for what it adds (see `AGENTS.md`).

1. **Limits for the extension.** `GET /api/v1/me` with an account key and
   `X-Artifacts-Agent`, with the contract and tests.
2. **The series.** Storage, the shortcut, the context menu, **In 3 s**, the
   popup in series mode, the series tab and the published HTML. Permissions
   gain `contextMenus`; `commands` needs none. Browser tests: adding frames,
   reordering and removing, publishing and retrying, a pin on a frame.
3. **Record.** Access per site, the click script, waiting for the page to
   answer, the press mark and the suggested caption. Browser tests: a recorded
   walk across two pages, a press while a frame waits, leaving the site.
4. **Page structure.** The snapshot script, the warning and the zip. Browser
   tests: what is removed, styles from scripts, the 5 MB cut.
5. **The agent workflow.** The skill's prototype workflow, the changelog and the
   version.

## Open

- The image format and scale. Frames are PNG today; at a device pixel ratio of
  2 a series grows fast, and embedding adds a third. The mockup measures real
  pages and picks PNG or WebP, at screen or CSS pixels.
- A press that the page answers on the press itself (some menus open on
  `pointerdown`) may be in the frame taken again for it. The mockup checks
  how often.
- Sites on plain `http` other than `localhost` and `127.0.0.1` cannot be
  recorded: the package's optional host access covers `https` and those two.
- Chrome allows two visible-area captures a second: faster presses wait in
  turn.
- [Storage by kind](README.md) would remove archives 60 minutes after the first
  download, the structure's zip included: the agent downloads it once and
  keeps it.
