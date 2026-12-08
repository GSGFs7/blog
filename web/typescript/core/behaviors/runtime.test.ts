import { afterEach, expect, test, vi } from "vitest";

import { runPageSwap } from "@/test/page-lifecycle";

import { startBehaviorRuntime } from "./runtime";
import { waitForBehaviorMount } from "./test-utils";
import type { BehaviorFactory } from "./types";

let teardown: (() => void) | undefined;

afterEach(() => {
  teardown?.();
  teardown = undefined;
  document.body.innerHTML = "";
});

test("loads only behaviors declared on the current root from the page registry", async () => {
  document.body.innerHTML = `
    <main data-behavior="blog-header"></main>
    <template id="app-behavior-registry" data-modules='{"blog-header":"/b/blog.js","article":"/b/article.js"}'></template>
  `;

  const blogMount = vi.fn();
  const articleMount = vi.fn();
  const loadBehavior = vi.fn<(url: string) => Promise<BehaviorFactory>>(async (url) => {
    if (url === "/b/blog.js") {
      return () => ({ mount: blogMount });
    }
    return () => ({ mount: articleMount });
  });

  teardown = startBehaviorRuntime(document, { loadBehavior });
  await waitForBehaviorMount();

  expect(loadBehavior).toHaveBeenCalledTimes(1);
  expect(loadBehavior).toHaveBeenCalledWith("/b/blog.js");
  expect(blogMount).toHaveBeenCalledOnce();
  expect(articleMount).not.toHaveBeenCalled();
});

test("mounts each behavior as soon as its own module loads", async () => {
  const fastMount = vi.fn();
  const slowMount = vi.fn();
  let resolveSlow!: (factory: BehaviorFactory) => void;
  const slowLoad = new Promise<BehaviorFactory>((resolve) => {
    resolveSlow = resolve;
  });

  const loadBehavior = vi.fn<(url: string) => Promise<BehaviorFactory>>((url) => {
    if (url === "/b/fast.js") {
      return Promise.resolve(() => ({ mount: fastMount }));
    }
    return slowLoad;
  });

  teardown = startBehaviorRuntime(document, {
    modules: { fast: "/b/fast.js", slow: "/b/slow.js" },
    loadBehavior,
  });
  runPageSwap(() => {
    document.body.innerHTML = '<main data-behavior="fast slow"></main>';
  });
  await waitForBehaviorMount();

  expect(fastMount).toHaveBeenCalledOnce();
  expect(slowMount).not.toHaveBeenCalled();

  resolveSlow(() => ({ mount: slowMount }));
  await waitForBehaviorMount();
  expect(slowMount).toHaveBeenCalledOnce();
});

test("does not mount a behavior after its page was replaced", async () => {
  document.body.innerHTML = "<main></main>";

  let resolveOld!: (factory: BehaviorFactory) => void;
  let resolveNew!: (factory: BehaviorFactory) => void;
  const oldLoad = new Promise<BehaviorFactory>((resolve) => {
    resolveOld = resolve;
  });
  const newLoad = new Promise<BehaviorFactory>((resolve) => {
    resolveNew = resolve;
  });
  const loadBehavior = vi.fn<(url: string) => Promise<BehaviorFactory>>((url) =>
    url === "/b/old.js" ? oldLoad : newLoad,
  );
  const oldMount = vi.fn();
  const newMount = vi.fn();

  teardown = startBehaviorRuntime(document, {
    modules: { old: "/b/old.js", next: "/b/next.js" },
    loadBehavior,
  });
  runPageSwap(() => {
    document.body.innerHTML = '<main data-behavior="old"></main>';
  });
  runPageSwap(() => {
    document.body.innerHTML = '<main data-behavior="next"></main>';
  });

  resolveOld(() => ({ mount: oldMount }));
  resolveNew(() => ({ mount: newMount }));
  await new Promise((resolve) => setTimeout(resolve, 0));

  expect(oldMount).not.toHaveBeenCalled();
  expect(newMount).toHaveBeenCalledOnce();
});

test("preserves mounted behaviors inside preservedRoots across page swaps", async () => {
  document.body.innerHTML = `
    <div id="keep" data-app-preserve data-behavior="sticky"></div>
    <main id="page" data-behavior="ephemeral"></main>
  `;

  const stickyMount = vi.fn();
  const stickyDestroy = vi.fn();
  const ephemeralMount = vi.fn();
  const ephemeralDestroy = vi.fn();

  teardown = startBehaviorRuntime(document, {
    modules: { sticky: "/b/sticky.js", ephemeral: "/b/ephemeral.js" },
    loadBehavior: async (url) =>
      url === "/b/sticky.js"
        ? () => ({ mount: stickyMount, destroy: stickyDestroy })
        : () => ({ mount: ephemeralMount, destroy: ephemeralDestroy }),
  });
  await waitForBehaviorMount();

  const preserved = document.getElementById("keep")!;
  expect(stickyMount).toHaveBeenCalledTimes(1);
  expect(ephemeralMount).toHaveBeenCalledTimes(1);

  runPageSwap(
    () => {
      document.getElementById("page")?.remove();
      const nextPage = document.createElement("main");
      nextPage.setAttribute("data-behavior", "ephemeral");
      document.body.append(nextPage);
    },
    { preservedRoots: [preserved] },
  );
  await waitForBehaviorMount();

  expect(stickyDestroy).not.toHaveBeenCalled();
  expect(stickyMount).toHaveBeenCalledTimes(1);
  expect(ephemeralDestroy).toHaveBeenCalledTimes(1);
  expect(ephemeralMount).toHaveBeenCalledTimes(2);
});

test("ignores behaviors inside solid islands and mounts implicit image-placeholder", async () => {
  document.body.innerHTML = `
    <div data-solid-island="Test">
      <div data-behavior="inside"></div>
    </div>
    <img class="image-placeholder" src="/pic.jpg" alt="pic">
  `;

  const insideMount = vi.fn();
  const placeholderMount = vi.fn();

  teardown = startBehaviorRuntime(document, {
    modules: { inside: "/b/inside.js", "image-placeholder": "/b/placeholder.js" },
    loadBehavior: async (url) =>
      url === "/b/inside.js" ? () => ({ mount: insideMount }) : () => ({ mount: placeholderMount }),
  });
  await waitForBehaviorMount();

  expect(insideMount).not.toHaveBeenCalled();
  expect(placeholderMount).toHaveBeenCalledOnce();
});
