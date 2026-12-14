(() => {
  document.documentElement.classList.add("word-preview-enabled");
  let active = null;
  let timer = null;
  let hideTimer = null;

  function hide() {
    clearTimeout(hideTimer);
    if (active) active.classList.remove("is-open");
    active = null;
  }

  function show(form) {
    clearTimeout(hideTimer);
    if (active && active !== form) active.classList.remove("is-open");
    active = form;
    form.classList.add("is-open");
    const preview = form.querySelector(".word-preview");
    const rect = form.querySelector(".hebrew-word").getBoundingClientRect();
    preview.style.position = "fixed";
    preview.style.left = `${Math.max(8, Math.min(rect.left, window.innerWidth - preview.offsetWidth - 8))}px`;
    const below = rect.bottom + 8;
    preview.style.top = `${below + preview.offsetHeight <= window.innerHeight ? below : Math.max(8, rect.top - preview.offsetHeight - 8)}px`;
  }

  document.querySelectorAll(".word-form").forEach((form) => {
    const button = form.querySelector(".hebrew-word");
    const preview = form.querySelector(".word-preview");
    let touch = false;
    let longPress = false;
    let startX = 0;
    let startY = 0;
    button.addEventListener("pointerenter", (event) => {
      if (event.pointerType === "mouse") show(form);
    });
    button.addEventListener("pointerleave", (event) => {
      if (event.pointerType === "mouse" && document.activeElement !== button) {
        hideTimer = setTimeout(hide, 200);
      }
    });
    button.addEventListener("focus", () => show(form));
    button.addEventListener("pointerdown", (event) => {
      touch = event.pointerType !== "mouse";
      longPress = false;
      if (!touch || event.button !== 0) return;
      startX = event.clientX;
      startY = event.clientY;
      timer = setTimeout(() => {
        longPress = true;
        form.requestSubmit(button);
      }, 600);
    });
    button.addEventListener("pointermove", (event) => {
      if (Math.hypot(event.clientX - startX, event.clientY - startY) > 10) clearTimeout(timer);
    });
    button.addEventListener("pointerup", () => clearTimeout(timer));
    button.addEventListener("pointercancel", () => clearTimeout(timer));
    button.addEventListener("contextmenu", (event) => {
      if (touch) event.preventDefault();
    });
    button.addEventListener("click", (event) => {
      if (touch && event.detail !== 0) {
        event.preventDefault();
        if (!longPress) show(form);
      }
    });
    preview.addEventListener("pointerenter", () => clearTimeout(hideTimer));
    preview.addEventListener("pointerleave", () => {
      if (document.activeElement !== button && !preview.contains(document.activeElement)) hide();
    });
  });
  document.addEventListener("pointerdown", (event) => {
    if (active && !active.contains(event.target) && !event.target.closest(".word-form")) hide();
  });
  document.addEventListener("focusin", (event) => {
    if (active && !active.contains(event.target)) hide();
  });
  document.addEventListener("keydown", (event) => {
    if (event.key === "Escape") hide();
  });
  window.addEventListener("scroll", hide, { passive: true });
  window.addEventListener("resize", hide);
})();
