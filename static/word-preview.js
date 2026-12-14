(() => {
  const preview = document.getElementById("word-preview");
  const text = document.getElementById("word-preview-text");
  const more = preview.querySelector(".word-preview-more");
  let active = null;
  let timer = null;
  let hideTimer = null;
  let touch = false;
  let longPress = false;
  let startX = 0;
  let startY = 0;

  function hide() {
    if (active) active.removeAttribute("aria-describedby");
    active = null;
    preview.hidden = true;
  }

  function show(button) {
    clearTimeout(hideTimer);
    if (active && active !== button) active.removeAttribute("aria-describedby");
    active = button;
    text.textContent = button.dataset.explanation;
    button.setAttribute("aria-describedby", "word-preview-text");
    preview.hidden = false;
    const rect = button.getBoundingClientRect();
    const width = preview.offsetWidth;
    const height = preview.offsetHeight;
    preview.style.left = `${Math.max(8, Math.min(rect.left, window.innerWidth - width - 8))}px`;
    const below = rect.bottom + 8;
    preview.style.top = `${below + height <= window.innerHeight ? below : Math.max(8, rect.top - height - 8)}px`;
  }

  document.querySelectorAll(".word-form .hebrew-word").forEach((button) => {
    button.addEventListener("pointerenter", (event) => {
      if (event.pointerType === "mouse") show(button);
    });
    button.addEventListener("pointerleave", (event) => {
      if (event.pointerType === "mouse" && document.activeElement !== button) {
        hideTimer = setTimeout(hide, 200);
      }
    });
    button.addEventListener("focus", () => show(button));
    button.addEventListener("pointerdown", (event) => {
      touch = event.pointerType !== "mouse";
      longPress = false;
      if (!touch || event.button !== 0) return;
      startX = event.clientX;
      startY = event.clientY;
      timer = setTimeout(() => {
        longPress = true;
        button.form.requestSubmit(button);
      }, 600);
    });
    preview.addEventListener("pointerenter", () => clearTimeout(hideTimer));
    preview.addEventListener("pointerleave", () => {
      if (active && document.activeElement !== active && !preview.contains(document.activeElement)) hide();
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
        if (!longPress) show(button);
      }
    });
  });
  more.addEventListener("click", () => {
    if (active) active.form.requestSubmit(active);
  });
  document.addEventListener("pointerdown", (event) => {
    if (!preview.contains(event.target) && !event.target.closest(".word-form")) hide();
  });
  document.addEventListener("keydown", (event) => {
    if (event.key === "Escape") hide();
  });
  window.addEventListener("scroll", hide, { passive: true });
  window.addEventListener("resize", hide);
})();
