// The messages after an action go by themselves. What an Undo takes back can
// be taken back later too, from the row's own menu; without JavaScript the
// messages stay until the next page.
(() => {
  const stack = document.getElementById("account-changes");
  if (!stack) return;
  // A reload is not the same action again: it shows the page as it is.
  if (location.search) history.replaceState(null, "", location.pathname + location.hash);
  const next = () => stack.querySelector(".toast-box:not([hidden]) .toast-undo");
  for (const box of stack.querySelectorAll("[data-undo-ms]")) {
    function expire() {
      const hadFocus = box.contains(document.activeElement);
      box.hidden = true;
      const action = next();
      if (!action) stack.hidden = true;
      if (hadFocus) (action || document.querySelector(".account-page h1"))?.focus({ preventScroll: true });
    }
    const remaining = Number(box.dataset.undoMs);
    if (Number.isFinite(remaining) && remaining > 0) setTimeout(expire, remaining);
    else expire();
  }
  if (location.hash.startsWith("#account-undo-")) {
    const box = document.getElementById(location.hash.slice(1));
    const focusUndo = () => requestAnimationFrame(() => {
      if (document.activeElement === document.body && box && stack.contains(box) && !box.hidden) {
        box.querySelector(".toast-undo").focus({ preventScroll: true });
      }
    });
    if (document.readyState === "complete") focusUndo();
    else window.addEventListener("load", focusUndo, { once: true });
  }
})();
