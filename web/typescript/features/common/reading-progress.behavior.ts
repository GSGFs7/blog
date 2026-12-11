import type { Behavior } from "@/core/behaviors";

const SLOT_SELECTOR = "[data-reading-progress-slot]";
const BRAND_SELECTOR = ".site-navbar__brand";
const BUTTON_SELECTOR = ".site-navbar__back-to-top";
const TEXT_SELECTOR = "[data-reading-progress-text]";
const NAVBAR_SELECTOR = ".site-navbar";
const ARTICLE_SELECTOR = "article.markdown-body";
const ACTIVATE_SCROLL_Y = 80;
const DEFAULT_NAVBAR_HEIGHT = 56;

function clamp(value: number, min: number, max: number): number {
  return Math.min(max, Math.max(min, value));
}

export function createReadingProgressBehavior(): Behavior {
  let cleanup: (() => void) | undefined;

  return {
    mount(root, context) {
      cleanup?.();
      cleanup = undefined;

      const doc = context.document;
      const win = doc.defaultView;
      if (!win) {
        return;
      }

      const slot =
        root instanceof HTMLElement && root.matches(SLOT_SELECTOR)
          ? root
          : doc.querySelector<HTMLElement>(SLOT_SELECTOR);
      const brand = slot?.querySelector<HTMLElement>(BRAND_SELECTOR);
      const button = slot?.querySelector<HTMLButtonElement>(BUTTON_SELECTOR);
      const text = slot?.querySelector<HTMLElement>(TEXT_SELECTOR);
      if (!slot || !brand || !button || !text) {
        return;
      }

      const navbar = slot.closest<HTMLElement>(NAVBAR_SELECTOR);
      const article = doc.querySelector<HTMLElement>(ARTICLE_SELECTOR);
      let rafId: number | null = null;
      let scheduled = false;
      let active: boolean | null = null;
      let lastPercent = -1;
      let lastProgress = "";

      const applyState = (isActive: boolean): void => {
        if (active === isActive) {
          return;
        }
        active = isActive;

        if (isActive) {
          slot.dataset.state = "reading";
          brand.tabIndex = -1;
          brand.setAttribute("aria-hidden", "true");
          button.tabIndex = 0;
          button.setAttribute("aria-hidden", "false");
        } else {
          delete slot.dataset.state;
          slot.style.removeProperty("--reading-progress");
          brand.removeAttribute("tabindex");
          brand.removeAttribute("aria-hidden");
          button.tabIndex = -1;
          button.setAttribute("aria-hidden", "true");
          button.setAttribute("aria-label", "回到顶部");
          lastPercent = -1;
          lastProgress = "";
          if (doc.activeElement === button) {
            button.blur();
          }
        }
      };

      const computeProgress = (): number | null => {
        if (article) {
          const navbarHeight = navbar?.getBoundingClientRect().height || DEFAULT_NAVBAR_HEIGHT;
          const rect = article.getBoundingClientRect();
          const scrollable = rect.height - (win.innerHeight - navbarHeight);
          if (scrollable <= 0) {
            return null;
          }
          return clamp((navbarHeight - rect.top) / scrollable, 0, 1);
        }

        const scrollable = doc.documentElement.scrollHeight - win.innerHeight;
        if (scrollable <= 0) {
          return null;
        }
        return clamp(win.scrollY / scrollable, 0, 1);
      };

      const update = (): void => {
        scheduled = false;
        rafId = null;

        const progress = computeProgress();
        if (progress === null) {
          applyState(false);
          return;
        }

        const shouldActivate = win.scrollY > ACTIVATE_SCROLL_Y && progress > 0;
        applyState(shouldActivate);
        if (!shouldActivate) {
          return;
        }

        const formattedProgress = progress.toFixed(4);
        if (formattedProgress !== lastProgress) {
          lastProgress = formattedProgress;
          slot.style.setProperty("--reading-progress", formattedProgress);
        }

        const percent = Math.round(progress * 100);
        if (percent !== lastPercent) {
          lastPercent = percent;
          text.textContent = `${percent}%`;
          button.setAttribute("aria-label", `回到顶部（已阅读 ${percent}%）`);
        }
      };

      const scheduleUpdate = (): void => {
        if (scheduled) {
          return;
        }
        scheduled = true;
        rafId = win.requestAnimationFrame(update);
      };

      const handleBackToTop = (): void => {
        const prefersReducedMotion =
          win.matchMedia?.("(prefers-reduced-motion: reduce)").matches ?? false;
        win.scrollTo({
          top: 0,
          behavior: prefersReducedMotion ? "auto" : "smooth",
        });
        button.blur();
      };

      let observer: ResizeObserver | undefined;
      if (typeof ResizeObserver !== "undefined") {
        observer = new ResizeObserver(scheduleUpdate);
        observer.observe(article ?? doc.documentElement);
      }

      const teardown = (): void => {
        if (scheduled && rafId !== null) {
          win.cancelAnimationFrame(rafId);
        }
        scheduled = false;
        rafId = null;
        observer?.disconnect();
        observer = undefined;
        applyState(false);
        text.textContent = "0%";
      };

      win.addEventListener("scroll", scheduleUpdate, {
        passive: true,
        signal: context.signal,
      });
      win.addEventListener("resize", scheduleUpdate, {
        passive: true,
        signal: context.signal,
      });
      button.addEventListener("click", handleBackToTop, {
        signal: context.signal,
      });
      context.signal.addEventListener("abort", teardown, { once: true });

      cleanup = teardown;
      update();
    },

    destroy() {
      cleanup?.();
      cleanup = undefined;
    },
  };
}

export default createReadingProgressBehavior;
