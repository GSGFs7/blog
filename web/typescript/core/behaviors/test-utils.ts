import { vi } from "vitest";

import { setupBehaviors } from "./manager";
import type { BehaviorFactory } from "./types";

export function setupTestBehaviors(
  factories: Readonly<Record<string, BehaviorFactory>>,
  document: Document = window.document,
): () => void {
  const modules = Object.fromEntries(
    Object.keys(factories).map((name) => [name, `test-behavior:${name}`]),
  );
  return setupBehaviors(document, {
    modules,
    loadBehavior: async (url) => {
      const name = url.slice("test-behavior:".length);
      const factory = factories[name];
      if (!factory) {
        throw new Error(`Unknown test behavior: ${name}`);
      }
      return factory;
    },
  });
}

export async function waitForBehaviorMount(): Promise<void> {
  await vi.dynamicImportSettled();
  await Promise.resolve();
  await Promise.resolve();
}
