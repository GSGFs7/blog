// similar to Astro.js, a jsx component is an JS island

import { render, hydrate } from "@solidjs/web";

import type { ComponentProps, IslandModuleUrls } from "@/types";

import { loadIsland } from "./island-loader";
import { APP_PAGE_EVENT, type PageSwapDetail } from "./navigation/contracts"; // subdir, avoid bundle split
import { isPreserved } from "./navigation/runtime/preservation";

export type IslandElement = HTMLElement & {
  __solidDispose__?: () => void;
  __solidMountToken__?: symbol; // avoid concurrency issues
};

function parseProps(componentName: string, propsJSON: string | null): ComponentProps {
  try {
    return JSON.parse(propsJSON ?? "{}") as ComponentProps;
  } catch (error) {
    console.error(`Failed to parse props for ${componentName}:`, error);
    return {};
  }
}

// mount solid component
async function mountIsland(element: IslandElement, modules: IslandModuleUrls): Promise<void> {
  if (element.__solidDispose__ || element.__solidMountToken__) {
    // avoid duplicate mounting
    return;
  }

  // mark with a unique symbol
  const token = Symbol("island token");
  element.__solidMountToken__ = token;

  try {
    // get the component
    const componentName = element.dataset.solidIsland as string;
    const url = Object.hasOwn(modules, componentName) ? modules[componentName] : undefined;
    if (typeof url !== "string") {
      console.warn(`Solid component '${componentName}' not found in registry.`);
      return;
    }

    const Component = await loadIsland(url);
    if (!element.isConnected || element.__solidMountToken__ !== token) {
      return;
    }

    // get component props
    const props = parseProps(componentName, element.dataset.props ?? "{}");

    // check 'data-solid-ssr' flag
    if (Object.hasOwn(element.dataset, "solidSsr")) {
      // about 'renderId':
      // now frontend arch is island, it like this:
      //  A -> hydrate(A, A container)
      //  B -> hydrate(B, B container)
      // no potential conflict, 'renderId' is useless now
      try {
        element.__solidDispose__ = hydrate(() => <Component {...props} />, element);
      } catch (error) {
        console.warn(
          `Failed to hydrate Solid island '${componentName}', falling back to CSR.`,
          error,
        );

        // fallback to CSR
        element.replaceChildren();
        element.__solidDispose__ = render(() => <Component {...props} />, element);
      }
    } else {
      element.replaceChildren();
      element.__solidDispose__ = render(() => <Component {...props} />, element);
    }
  } catch (error) {
    if (element.isConnected && element.__solidMountToken__ === token) {
      console.error(`Failed to mount Solid island '${element.dataset.solidIsland}':`, error);
    }
  } finally {
    if (element.__solidMountToken__ === token) {
      delete element.__solidMountToken__;
    }
  }
}

function pageModules(document: Document): IslandModuleUrls {
  const registry = document.body?.querySelector<HTMLTemplateElement>(
    ":scope > template#app-island-registry",
  );
  if (!registry?.dataset.modules) {
    return {};
  }

  try {
    const parsed = JSON.parse(registry.dataset.modules) as unknown;
    return parsed && typeof parsed === "object" ? (parsed as IslandModuleUrls) : {};
  } catch (error) {
    console.error("Failed to parse island registry:", error);
    return {};
  }
}

function findIslands(root: ParentNode): IslandElement[] {
  const elements = Array.from(root.querySelectorAll<IslandElement>("[data-solid-island]"));
  if (root instanceof HTMLElement && root.matches("[data-solid-island]")) {
    elements.unshift(root);
  }
  return elements;
}

export function bootstrap(root: ParentNode = document, modules?: IslandModuleUrls) {
  const islands = findIslands(root);
  if (islands.length) {
    const urls = modules ?? pageModules(root.ownerDocument ?? document);
    for (const island of islands) {
      void mountIsland(island, urls);
    }
  }
}

export function cleanup(root: ParentNode, preservedRoots: readonly HTMLElement[] = []) {
  for (const island of findIslands(root)) {
    if (isPreserved(island, preservedRoots)) {
      continue;
    }

    island.__solidDispose__?.();
    delete island.__solidDispose__;
    delete island.__solidMountToken__;
  }
}

function handleBeforeSwap(event: CustomEvent<PageSwapDetail>) {
  cleanup(event.detail.root, event.detail.preservedRoots);
}

function handleAfterSwap(event: CustomEvent<PageSwapDetail>) {
  bootstrap(event.detail.root);
}

export function setupIslands() {
  // init
  if (document.readyState === "loading") {
    document.addEventListener("DOMContentLoaded", () => bootstrap());
  } else {
    bootstrap();
  }

  document.addEventListener(APP_PAGE_EVENT.beforeSwap, handleBeforeSwap);
  document.addEventListener(APP_PAGE_EVENT.afterSwap, handleAfterSwap);
}
