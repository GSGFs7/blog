import { APP_PAGE_EVENT, type PageSwapDetail } from "../navigation/contracts";

const ISLAND_SELECTOR = "[data-solid-island]";

let setupPromise: Promise<void> | undefined = undefined;

function containsIsland(root: ParentNode): boolean {
  if (root instanceof Element && root.matches(ISLAND_SELECTOR)) {
    return true;
  }

  return root.querySelector(ISLAND_SELECTOR) !== null;
}

function loadRuntime(): Promise<void> {
  setupPromise ??= import("./bootstrap")
    .then(({ setupIslands }) => {
      setupIslands();
    })
    .catch((error: unknown) => {
      setupPromise = undefined;
      throw error;
    });
  return setupPromise;
}

export function setupLazyIsland(): void {
  const scan = (root: ParentNode) => {
    if (!containsIsland(root)) {
      return;
    }

    void loadRuntime()
      .then(() => {
        document.removeEventListener(APP_PAGE_EVENT.afterSwap, handleAfterSwap);
      })
      .catch((error: unknown) => {
        console.error("Failed to load Solid island runtime:", error);
      });
  };

  const handleAfterSwap = (event: CustomEvent<PageSwapDetail>) => {
    scan(event.detail.root);
  };

  document.addEventListener(APP_PAGE_EVENT.afterSwap, handleAfterSwap);

  if (document.readyState === "loading") {
    document.addEventListener("DOMContentLoaded", () => scan(document), { once: true });
  } else {
    scan(document);
  }
}
