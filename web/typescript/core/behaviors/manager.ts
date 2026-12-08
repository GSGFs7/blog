import { startBehaviorRuntime } from "./runtime";
import type { BehaviorRuntimeOptions } from "./types";

// weak ref. the fn's lifecycle follow Document
const activeSetups = new WeakMap<Document, () => void>();

// this makesure all behaviors init only once
export function setupBehaviors(
  document: Document = window.document,
  options?: BehaviorRuntimeOptions,
): () => void {
  // call clean fn
  activeSetups.get(document)?.();

  let stopped = false;
  const stopRuntime = startBehaviorRuntime(document, options);
  // tell caller how to clean this
  const teardown = () => {
    if (stopped) {
      return;
    }

    stopped = true;
    stopRuntime();
    if (activeSetups.get(document) === teardown) {
      activeSetups.delete(document);
    }
  };

  // registry this behavior
  activeSetups.set(document, teardown);
  return teardown;
}
