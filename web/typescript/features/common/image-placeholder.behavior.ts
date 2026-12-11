import { queryAllIncludingRoot, type Behavior } from "@/core/behaviors";

const selector = "img.image-placeholder";
const visibleAttribute = "data-image-placeholder-visible";
const errorAttribute = "data-image-error";
const MIN_PULSE_WIDTH = 192;
const MIN_PULSE_HEIGHT = 120;

function clearPlaceholder(image: HTMLImageElement) {
  image.style.removeProperty("background-image");
  image.style.removeProperty("background-size");
  image.classList.remove("image-placeholder");
  image.removeAttribute(errorAttribute);
}

function markError(image: HTMLImageElement) {
  clearPlaceholder(image);
  image.setAttribute(errorAttribute, "");
}

export function createImagePlaceholderBehavior(): Behavior {
  const mounted = new WeakSet<HTMLImageElement>();

  return {
    mount(root, { document, signal }) {
      const view = document.defaultView;
      const reducedMotion = view?.matchMedia?.("(prefers-reduced-motion: reduce)");
      const pending = new Set<Element>();
      const offscreen = new Set<Element>();
      let observer: IntersectionObserver | undefined;

      const getObserver = () => {
        if (observer || typeof view?.IntersectionObserver !== "function") {
          return observer;
        }

        observer = new view.IntersectionObserver((entries) => {
          for (const { target, isIntersecting, boundingClientRect } of entries) {
            if (!pending.has(target)) {
              continue;
            }
            if (isIntersecting) {
              offscreen.delete(target);
            } else {
              offscreen.add(target);
            }
            target.toggleAttribute(
              visibleAttribute,
              isIntersecting &&
                boundingClientRect.width >= MIN_PULSE_WIDTH &&
                boundingClientRect.height >= MIN_PULSE_HEIGHT,
            );
          }
        });

        signal.addEventListener(
          "abort",
          () => {
            observer?.disconnect();
            observer = undefined;
            for (const image of pending) {
              image.removeAttribute(visibleAttribute);
            }
            pending.clear();
            offscreen.clear();
          },
          { once: true },
        );

        return observer;
      };

      for (const image of queryAllIncludingRoot<HTMLImageElement>(root, selector)) {
        if (image.closest("[data-solid-island]")) {
          continue;
        }
        if (image.complete) {
          if (image.naturalWidth > 0) {
            clearPlaceholder(image);
          } else {
            markError(image);
          }
          continue;
        }
        if (mounted.has(image)) {
          continue;
        }

        const stopTracking = () => {
          observer?.unobserve(image);
          pending.delete(image);
          offscreen.delete(image);
          image.removeAttribute(visibleAttribute);
          if (pending.size === 0 && observer) {
            observer.disconnect();
            observer = undefined;
          }
        };

        mounted.add(image);
        const activeObserver = reducedMotion?.matches ? undefined : getObserver();
        if (activeObserver) {
          pending.add(image);
          activeObserver.observe(image);
        }

        image.addEventListener(
          "error",
          () => {
            stopTracking();
            markError(image);
          },
          { once: true, signal },
        );

        image.addEventListener(
          "load",
          () => {
            const isOffscreen = offscreen.has(image);
            stopTracking();
            clearPlaceholder(image);
            if (isOffscreen || reducedMotion?.matches || typeof image.animate !== "function") {
              return;
            }

            image.animate(
              [
                { filter: "blur(var(--image-placeholder-blur))", clipPath: "inset(0)" },
                { filter: "blur(0px)", clipPath: "inset(0)" },
              ],
              { duration: 200, easing: "ease-out", composite: "add" },
            );
          },
          { once: true, signal },
        );
      }
    },
  };
}

export default createImagePlaceholderBehavior;
