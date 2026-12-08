import { APP_PAGE_EVENT, emitPageEvent } from "@/core/navigation";

let nextNavigationId = 0;

export interface RunPageSwapOptions {
  document?: Document;
  preservedRoots?: readonly HTMLElement[];
}

export function runPageSwap(
  swap: () => void,
  options: Document | RunPageSwapOptions = window.document,
): number {
  const isDoc = options instanceof Document;
  const targetDocument = isDoc ? options : (options.document ?? window.document);
  const preservedRoots = isDoc ? [] : (options.preservedRoots ?? []);

  const navigationId = ++nextNavigationId;
  const detail = {
    navigationId,
    root: targetDocument.body,
    preservedRoots,
  };

  emitPageEvent(targetDocument, APP_PAGE_EVENT.beforeSwap, detail);
  swap();
  emitPageEvent(targetDocument, APP_PAGE_EVENT.afterSwap, detail);
  return navigationId;
}
