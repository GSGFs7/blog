import { queryAllIncludingRoot, type Behavior } from "@/core/behaviors";

const selector = "[data-click-swap]";

function parseThreshold(value: string | undefined): number {
  const parsed = Number.parseInt(value ?? "", 10);
  return Number.isInteger(parsed) && parsed > 0 ? parsed : 0;
}

export function createClickSwapBehavior(): Behavior {
  const mounted = new WeakSet<HTMLElement>();

  return {
    mount(root, { signal }) {
      for (const container of queryAllIncludingRoot<HTMLElement>(root, selector)) {
        if (container.closest("[data-solid-island]") || mounted.has(container)) {
          continue;
        }

        const threshold = parseThreshold(container.dataset.clickSwap);
        const trigger = container.querySelector<HTMLElement>("[data-click-swap-trigger]");
        const from = container.querySelector<HTMLElement>("[data-click-swap-from]");
        const to = container.querySelector<HTMLElement>("[data-click-swap-to]");
        if (!threshold || !trigger || !from || !to || from.hidden || !to.hidden) {
          continue;
        }

        mounted.add(container);
        let clicks = 0;

        const onClick = () => {
          clicks += 1;
          if (clicks === 1) {
            for (const img of to.querySelectorAll<HTMLImageElement>('img[loading="lazy"]')) {
              img.loading = "eager";
            }
          }
          if (clicks < threshold) {
            return;
          }

          from.hidden = true;
          to.hidden = false;
          trigger.removeEventListener("click", onClick);
        };

        trigger.addEventListener("click", onClick, { signal });
      }
    },
  };
}

export default createClickSwapBehavior;
