import { APP_PAGE_EVENT, type PageSwapDetail } from "../navigation/contracts";
import { isPreserved } from "../navigation/runtime/preservation";
import { queryAllIncludingRoot } from "./dom";
import { loadBehavior as defaultLoadBehavior } from "./loader";
import type {
  Behavior,
  BehaviorFactory,
  BehaviorModuleUrls,
  BehaviorRuntimeOptions,
} from "./types";

const BEHAVIOR_SELECTOR = "[data-behavior]";
const IMAGE_PLACEHOLDER_SELECTOR = "img.image-placeholder";
const IMAGE_PLACEHOLDER_NAME = "image-placeholder";

interface MountedBehavior {
  readonly target: ParentNode;
  readonly name: string;
  readonly controller: AbortController;
  behavior?: Behavior;
  token: symbol;
}

function pageBehaviorModules(document: Document): BehaviorModuleUrls {
  const registry = document.body?.querySelector<HTMLTemplateElement>(
    ":scope > template#app-behavior-registry",
  );
  if (!registry?.dataset.modules) {
    return {};
  }

  try {
    const parsed = JSON.parse(registry.dataset.modules) as unknown;
    return parsed && typeof parsed === "object" ? (parsed as BehaviorModuleUrls) : {};
  } catch (error) {
    console.error("Failed to parse behavior registry:", error);
    return {};
  }
}

function parseBehaviorNames(element: Element): string[] {
  const raw = element.getAttribute("data-behavior");
  if (!raw) {
    return [];
  }

  const unique = new Set<string>();
  for (const token of raw.split(/\s+/)) {
    if (token) {
      unique.add(token);
    }
  }
  return [...unique];
}

function collectTargets(
  root: ParentNode,
  modules: BehaviorModuleUrls,
): Array<{ target: ParentNode; name: string }> {
  const targets: Array<{ target: ParentNode; name: string }> = [];
  let hasExplicitImagePlaceholder = false;

  for (const element of queryAllIncludingRoot<HTMLElement>(root, BEHAVIOR_SELECTOR)) {
    if (element.closest("[data-solid-island]")) {
      continue;
    }

    for (const name of parseBehaviorNames(element)) {
      if (name === IMAGE_PLACEHOLDER_NAME) {
        hasExplicitImagePlaceholder = true;
      }
      targets.push({ target: element, name });
    }
  }

  if (
    !hasExplicitImagePlaceholder &&
    Object.hasOwn(modules, IMAGE_PLACEHOLDER_NAME) &&
    queryAllIncludingRoot<HTMLImageElement>(root, IMAGE_PLACEHOLDER_SELECTOR).some(
      (img) => !img.closest("[data-solid-island]"),
    )
  ) {
    targets.push({ target: root, name: IMAGE_PLACEHOLDER_NAME });
  }

  return targets;
}

export function startBehaviorRuntime(
  document: Document,
  options: BehaviorRuntimeOptions = {},
): () => void {
  const loadBehavior = options.loadBehavior ?? defaultLoadBehavior;
  const runtimeController = new AbortController();
  // mountedByTarget: DOM -> behavior name -> behavior instance
  const mountedByTarget = new WeakMap<ParentNode, Map<string, MountedBehavior>>();
  // active: WeakMap can't traverse, this used record all instances
  const active = new Set<MountedBehavior>();
  const factoryPromises = new Map<string, Promise<BehaviorFactory>>();
  let stopped = false;

  const getFactory = (url: string): Promise<BehaviorFactory> => {
    let promise = factoryPromises.get(url);
    if (!promise) {
      promise = loadBehavior(url).catch((error: unknown) => {
        factoryPromises.delete(url);
        throw error;
      });
      factoryPromises.set(url, promise);
    }
    return promise;
  };

  // record behavior to mountedByTarget & active
  const track = (entry: MountedBehavior): void => {
    let map = mountedByTarget.get(entry.target);
    if (!map) {
      map = new Map();
      mountedByTarget.set(entry.target, map);
    }
    map.set(entry.name, entry);
    active.add(entry);
  };

  const untrack = (entry: MountedBehavior): void => {
    active.delete(entry);
    const map = mountedByTarget.get(entry.target);
    if (map?.get(entry.name) === entry) {
      map.delete(entry.name);
      if (map.size === 0) {
        mountedByTarget.delete(entry.target);
      }
    }
  };

  const destroyEntry = (entry: MountedBehavior): void => {
    untrack(entry);
    entry.controller.abort();
    if (!entry.behavior) {
      return;
    }

    try {
      entry.behavior.destroy?.();
    } catch (e) {
      console.error(`[Behavior] Failed to destroy behavior '${entry.name}':`, e);
    }
  };

  const destroyPage = (preservedRoots: readonly HTMLElement[] = []): void => {
    const entries = [...active];
    for (let i = entries.length - 1; i >= 0; i--) {
      const entry = entries[i];
      if (entry.target instanceof Element && isPreserved(entry.target, preservedRoots)) {
        continue;
      }
      destroyEntry(entry);
    }
  };

  const mountTarget = (target: ParentNode, name: string, url: string): void => {
    if (mountedByTarget.get(target)?.has(name)) {
      return;
    }

    // mark
    const entry: MountedBehavior = {
      target,
      name,
      controller: new AbortController(),
      token: Symbol(name),
    };
    const token = entry.token;
    track(entry);

    void getFactory(url)
      .then((factory) => {
        if (
          stopped ||
          entry.controller.signal.aborted ||
          mountedByTarget.get(target)?.get(name)?.token !== token
        ) {
          return;
        }
        if (target instanceof Node && !target.isConnected) {
          destroyEntry(entry);
          return;
        }

        // instantiate
        let behavior: Behavior;
        try {
          behavior = factory();
          entry.behavior = behavior;
        } catch (e) {
          console.error(`[Behavior] Failed to create behavior '${name}':`, e);
          destroyEntry(entry);
          return;
        }

        // mount
        try {
          behavior.mount(target, { document, signal: entry.controller.signal });
        } catch (e) {
          console.error(`[Behavior] Failed to mount behavior '${name}':`, e);
        }
      })
      .catch((e) => {
        if (stopped || entry.controller.signal.aborted) {
          return;
        }

        destroyEntry(entry);
        console.error(`[Behavior] Failed to load behavior '${name}':`, e);
      });
  };

  const mountPage = (root: ParentNode): void => {
    const modules = options.modules ?? pageBehaviorModules(document);
    for (const { target, name } of collectTargets(root, modules)) {
      const url = Object.hasOwn(modules, name) ? modules[name] : undefined;
      if (typeof url !== "string") {
        continue;
      }
      mountTarget(target, name, url);
    }
  };

  document.addEventListener(
    APP_PAGE_EVENT.beforeSwap,
    (event: CustomEvent<PageSwapDetail>) => destroyPage(event.detail.preservedRoots),
    { signal: runtimeController.signal },
  );
  document.addEventListener(
    APP_PAGE_EVENT.afterSwap,
    (event: CustomEvent<PageSwapDetail>) => mountPage(event.detail.root),
    { signal: runtimeController.signal },
  );

  if (document.readyState === "loading") {
    document.addEventListener("DOMContentLoaded", () => mountPage(document.body), {
      once: true,
      signal: runtimeController.signal,
    });
  } else {
    mountPage(document.body);
  }

  return () => {
    stopped = true;
    runtimeController.abort();
    destroyPage();
  };
}
