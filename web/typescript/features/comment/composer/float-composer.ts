export function floatComposer(composerSlot: HTMLElement, replyId?: number) {
  const form = composerSlot.querySelector("form");
  const editor = form?.querySelector<HTMLTextAreaElement>(".comment-input__editor");
  const bar = form?.querySelector<HTMLElement>(".comment-input__reply-bar");
  const viewport = window.visualViewport;
  if (!form) {
    return;
  }

  const isEditorClamped = () => {
    if (!editor) return false;
    const maxHeight = parseFloat(getComputedStyle(editor).maxHeight);
    return Number.isFinite(maxHeight) && editor.getBoundingClientRect().height >= maxHeight - 0.5;
  };

  const getViewportMetrics = () => {
    const top = viewport?.offsetTop ?? 0;
    const bottom = top + (viewport?.height ?? window.innerHeight);
    const barHeight = bar?.offsetHeight ?? 0;
    const inset = parseFloat(getComputedStyle(form).scrollMarginBottom) || 12;
    return { top, bottom, barHeight, inset };
  };

  const release = () => {
    delete form.dataset.floating;
    form.style.removeProperty("--composer-viewport");
    form.style.removeProperty("width");
    form.style.removeProperty("left");
    form.style.removeProperty("top");
    composerSlot.style.removeProperty("height");
  };

  const position = () => {
    const slot = composerSlot.getBoundingClientRect();
    const { top, bottom, barHeight, inset } = getViewportMetrics();

    if (slot.bottom <= bottom - inset + 0.5) {
      if (form.dataset.floating) release();
      return;
    }

    if (!form.dataset.floating) {
      composerSlot.style.height = `${slot.height}px`;
      form.dataset.floating = "true";
    }

    form.style.width = `${slot.width}px`;
    form.style.left = `${slot.left}px`;
    form.style.setProperty("--composer-viewport", `${bottom - top}px`);

    const height = form.getBoundingClientRect().height;
    if (!isEditorClamped()) {
      composerSlot.style.height = `${height}px`;
    }

    const dockedTop = Math.max(top + barHeight, Math.min(slot.top, bottom - height - inset));
    form.style.top = `${dockedTop}px`;
  };

  position();
  const observer = new ResizeObserver(position);
  observer.observe(form);
  observer.observe(composerSlot);
  if (composerSlot.parentElement) {
    observer.observe(composerSlot.parentElement);
  }
  viewport?.addEventListener("resize", position);
  viewport?.addEventListener("scroll", position);
  window.addEventListener("resize", position);
  window.addEventListener("scroll", position, { passive: true });

  if (replyId != null && bar) {
    const entry = composerSlot.parentElement?.querySelector<HTMLElement>(
      `[data-comment-id="${replyId}"]`,
    );
    if (entry) {
      const slot = composerSlot.getBoundingClientRect();
      const entryBottom = entry.getBoundingClientRect().bottom;
      const { top, bottom, barHeight, inset } = getViewportMetrics();
      const formHeight = form.getBoundingClientRect().height;
      const dockedTop = Math.max(top + barHeight, bottom - formHeight - inset);
      const scrollDelta =
        slot.top - entryBottom > barHeight + 12
          ? entryBottom - (dockedTop - barHeight - 12)
          : Math.max(0, slot.bottom - (bottom - inset));

      if (Math.abs(scrollDelta) > 0.5) {
        window.scrollBy({
          top: scrollDelta,
          behavior: window.matchMedia("(prefers-reduced-motion: reduce)").matches
            ? "instant"
            : "smooth",
        });
      }
    }
  }

  return () => {
    observer.disconnect();
    viewport?.removeEventListener("resize", position);
    viewport?.removeEventListener("scroll", position);
    window.removeEventListener("resize", position);
    window.removeEventListener("scroll", position);
    release();
  };
}
