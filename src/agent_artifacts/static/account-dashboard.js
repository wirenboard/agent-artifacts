// Projects start folded: the square before a project's title shows its files
// in place, the title opens the project. The open ones are kept for this tab,
// so the reload after Archive, Delete or Undo keeps them open. So is the
// archive itself.
(() => {
  const key = "agent-artifacts:account-open-projects";
  let open = [];
  try { open = JSON.parse(sessionStorage.getItem(key) || "[]"); } catch { /* none kept */ }
  if (!Array.isArray(open)) open = [];
  for (const button of document.querySelectorAll("[data-project-fold]")) {
    const project = button.closest(".account-project");
    const id = button.dataset.projectFold;
    const show = (on) => {
      project.classList.toggle("open", on);
      button.setAttribute("aria-expanded", String(on));
    };
    show(open.includes(id));
    button.addEventListener("click", () => {
      const on = !project.classList.contains("open");
      show(on);
      open = open.filter((x) => x !== id);
      if (on) open.push(id);
      try { sessionStorage.setItem(key, JSON.stringify(open)); } catch { /* this page only */ }
    });
  }
  const archive = document.getElementById("account-archive");
  const archiveKey = "agent-artifacts:account-open-archive";
  if (!archive) return;
  try { archive.open = sessionStorage.getItem(archiveKey) === "1"; } catch { /* none kept */ }
  archive.addEventListener("toggle", () => {
    try { sessionStorage.setItem(archiveKey, archive.open ? "1" : "0"); } catch { /* this page only */ }
  });
})();

// Enhance the account's existing Share, Move, Archive and Delete forms. Without top-layer
// support they stay in their rows; the menu adds no second submission path.
(() => {
  const page = document.querySelector(".account-workspace");
  const menu = document.getElementById("account-row-menu");
  if (!page || !menu || typeof menu.showPopover !== "function" || typeof menu.showModal !== "function") return;

  const wide = matchMedia("(min-width: 900px)");
  const title = document.getElementById("account-row-menu-title");
  const body = document.getElementById("account-row-menu-body");
  const visible = () => menu.open || menu.matches(":popover-open");
  let active = null;

  function release() {
    if (!active) return;
    const { trigger, row, actions } = active;
    active = null;
    trigger.setAttribute("aria-expanded", "false");
    row.append(actions);
  }

  function close(restoreFocus = true) {
    if (!active) return;
    const trigger = active.trigger;
    // Clear the menu's state before native close events can fire.
    release();
    if (menu.open) menu.close();
    else if (menu.matches(":popover-open")) menu.hidePopover();
    if (restoreFocus) trigger.focus({ preventScroll: true });
  }

  function place() {
    if (!active || !menu.matches(":popover-open")) return;
    const anchor = active.trigger.getBoundingClientRect();
    const { width, height } = menu.getBoundingClientRect();
    const gap = 6;
    const vw = document.documentElement.clientWidth;
    const vh = document.documentElement.clientHeight;
    if (anchor.bottom <= 0 || anchor.top >= vh) { close(false); return; }
    const top = anchor.bottom + gap + height <= vh ? anchor.bottom + gap : anchor.top - height - gap;
    menu.style.left = `${Math.max(gap, Math.min(anchor.right - width, vw - width - gap))}px`;
    menu.style.top = `${Math.max(gap, top)}px`;
  }

  for (const trigger of page.querySelectorAll("[data-account-menu]")) {
    trigger.hidden = false;
    trigger.addEventListener("click", () => {
      if (active?.trigger === trigger && visible()) { close(); return; }
      close(false);
      const row = trigger.closest(".account-row");
      const actions = row.querySelector(":scope > .account-row-actions");
      active = { trigger, row, actions };
      title.textContent = trigger.dataset.rowTitle;
      body.append(actions);
      trigger.setAttribute("aria-expanded", "true");
      if (wide.matches) {
        menu.setAttribute("popover", "auto");
        menu.showPopover({ source: trigger });
        place();
      } else {
        menu.removeAttribute("popover");
        menu.style.removeProperty("left");
        menu.style.removeProperty("top");
        menu.showModal();
      }
      if (active) actions.querySelector("button").focus({ preventScroll: true });
    });
  }
  page.classList.add("account-menus");

  // A desktop popover can close through native light dismissal.
  menu.addEventListener("beforetoggle", (e) => { if (e.newState === "closed") release(); });
  menu.addEventListener("close", () => { if (!visible()) release(); });
  menu.addEventListener("cancel", (e) => { e.preventDefault(); close(); });
  menu.addEventListener("keydown", (e) => {
    if (e.key === "Escape") { e.preventDefault(); close(); }
  });
  menu.addEventListener("click", (e) => {
    if (!active) return;
    const share = e.target.closest("[data-share-link]");
    if (share) {
      e.stopPropagation();
      const from = active.trigger;
      const row = share.dataset;
      close();
      document.dispatchEvent(new CustomEvent("aa:share-link", { detail: { row, from } }));
      return;
    }
    if (e.target.closest("[data-account-menu-close]")) { close(); return; }
    if (menu.open && e.target === menu) {
      const r = menu.getBoundingClientRect();
      if (e.clientX < r.left || e.clientX > r.right || e.clientY < r.top || e.clientY > r.bottom) close();
    }
  });
  menu.addEventListener("submit", (e) => {
    // Deletion asks first, and a move that lets more people in.
    const { moveTitle, moveWho, deleteTitle, deleteWhat, deleteConfirm } = e.target.dataset;
    const name = deleteConfirm ? "delete" : moveWho ? "move" : null;
    const dialog = name && document.getElementById(`${name}-dialog`);
    if (!active || !dialog) return;
    e.preventDefault();
    const [heading, text] = name === "delete"
      ? [deleteTitle, deleteWhat]
      : [`Move “${moveTitle}” to the shared folder?`, moveWho];
    dialog.querySelector("h2").textContent = heading;
    dialog.querySelector("p").textContent = text;
    for (const field of ["kind", "target"]) {
      dialog.querySelector(`[name=${field}]`).value = e.target.elements[field].value;
    }
    if (deleteConfirm) dialog.querySelector("[name=confirm]").value = deleteConfirm;
    const from = active.trigger;
    close();
    document.dispatchEvent(new CustomEvent("aa:dialog", { detail: { name, from } }));
  });
  wide.addEventListener("change", () => close());
  window.addEventListener("resize", place);
  window.addEventListener("scroll", place, { passive: true });
})();

// Archive, Restore, Delete and a move take no second press, whose answer would
// say that the item is not there. Google Drive takes a second or two to move
// something: say so.
(() => {
  let pressed = null;
  document.addEventListener("submit", (e) => {
    const action = e.target.getAttribute("action");
    const button = e.submitter;
    if (e.defaultPrevented || !button || !/^\/account\/(move|archive|restore|delete)$/.test(action)) return;
    pressed = { button, text: button.textContent, label: button.getAttribute("aria-label") };
    button.disabled = true;
    if (action !== "/account/move") return;
    button.removeAttribute("aria-label");
    button.textContent = "Moving…";
  });
  window.addEventListener("pageshow", (e) => {
    if (!e.persisted || !pressed) return;
    pressed.button.textContent = pressed.text;
    if (pressed.label) pressed.button.setAttribute("aria-label", pressed.label);
    pressed.button.disabled = false;
  });
})();

// Save new files to: the choice is kept in place, without the form's reload.
(() => {
  const form = document.getElementById("account-place");
  if (!form) return;
  const note = document.getElementById("account-place-note");
  const options = [...form.querySelectorAll("button[name=default]")];
  const show = (value) => {
    for (const option of options) {
      const on = option.value === value;
      option.setAttribute("aria-pressed", String(on));
      if (on) note.textContent = option.dataset.note;
    }
  };
  let kept = options.find((option) => option.getAttribute("aria-pressed") === "true")?.value;
  let last = 0;
  let sending = Promise.resolve();
  const send = async (value, turn) => {
    if (turn !== last) return; // a later choice waits behind this one
    try {
      const response = await fetch(form.action, {
        method: "POST",
        redirect: "error",
        headers: { Accept: "application/json" },
        body: new URLSearchParams({ default: value }),
      });
      if (!response.ok) throw new Error("not kept");
      kept = value;
    } catch {
      if (turn !== last) return;
      show(kept);
      note.textContent = "Could not save the choice. Reload the page and try again.";
    }
  };
  form.addEventListener("submit", (e) => {
    const value = e.submitter?.value;
    if (!value) return;
    e.preventDefault();
    const turn = ++last;
    show(value);
    // One at a time: the server must get the choices in the order they were made.
    sending = sending.then(() => send(value, turn));
  });
})();
