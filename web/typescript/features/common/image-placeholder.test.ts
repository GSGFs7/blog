import { fireEvent } from "@solidjs/testing-library";
import { afterEach, expect, test, vi } from "vitest";

import { setupTestBehaviors, waitForBehaviorMount } from "@/core/behaviors/test-utils";
import { runPageSwap } from "@/test/page-lifecycle";

import createImagePlaceholderBehavior from "./image-placeholder.behavior";

let teardown: (() => void) | undefined;

afterEach(() => {
  teardown?.();
  teardown = undefined;
  vi.unstubAllGlobals();
  document.body.innerHTML = "";
});

test("removes the blurred background after a transparent image loads", async () => {
  document.body.innerHTML =
    '<img class="image-placeholder" style="background-image: url(/placeholder.webp); background-size: cover; border-radius: 8px" src="/pending.jpg" alt="test">';
  const image = document.querySelector("img")!;
  teardown = setupTestBehaviors({ "image-placeholder": createImagePlaceholderBehavior });
  await waitForBehaviorMount();

  expect(image).toHaveClass("image-placeholder");
  expect(image.style.backgroundImage).toContain("placeholder.webp");
  fireEvent.load(image);

  expect(image).not.toHaveClass("image-placeholder");
  expect(image.style.backgroundImage).toBe("");
  expect(image.style.backgroundSize).toBe("");
  expect(image.style.borderRadius).toBe("8px");
});

test("removes the blurred background from an image loaded before mount", async () => {
  document.body.innerHTML =
    '<img class="image-placeholder" style="background-image: url(/placeholder.webp); background-size: cover; border-radius: 8px" src="/cached.jpg" alt="test">';
  const image = document.querySelector("img")!;
  Object.defineProperties(image, {
    complete: { configurable: true, value: true },
    naturalWidth: { configurable: true, value: 100 },
  });

  teardown = setupTestBehaviors({ "image-placeholder": createImagePlaceholderBehavior });
  await waitForBehaviorMount();

  expect(image).not.toHaveClass("image-placeholder");
  expect(image.style.backgroundImage).toBe("");
  expect(image.style.backgroundSize).toBe("");
  expect(image.style.borderRadius).toBe("8px");
});

test.each([false, true])("reveals loaded images with reduced motion set to %s", async (matches) => {
  vi.stubGlobal("matchMedia", vi.fn().mockReturnValue({ matches }));
  document.body.innerHTML =
    '<img class="image-placeholder" style="background-image: url(/placeholder.webp)" src="/pending.jpg" alt="test">';
  const image = document.querySelector("img")!;
  const animate = vi.fn(() => expect(image.style.backgroundImage).toBe(""));
  Object.defineProperty(image, "animate", { value: animate });
  teardown = setupTestBehaviors({ "image-placeholder": createImagePlaceholderBehavior });
  await waitForBehaviorMount();

  fireEvent.load(image);

  expect(image).not.toHaveClass("image-placeholder");
  expect(animate).toHaveBeenCalledTimes(matches ? 0 : 1);
});

test("keeps the pulse limited to visible, large images that are still loading", async () => {
  type Entry = Pick<IntersectionObserverEntry, "target" | "isIntersecting" | "boundingClientRect">;
  let intersect: (entries: Entry[]) => void = () => undefined;
  const unobserve = vi.fn();
  const disconnect = vi.fn();
  vi.stubGlobal(
    "IntersectionObserver",
    class {
      observe = vi.fn();
      unobserve = unobserve;
      disconnect = disconnect;

      constructor(callback: typeof intersect) {
        intersect = callback;
      }
    },
  );
  document.body.innerHTML = '<img class="image-placeholder" src="/pending.jpg" alt="test">';
  const image = document.querySelector("img")!;
  teardown = setupTestBehaviors({ "image-placeholder": createImagePlaceholderBehavior });
  await waitForBehaviorMount();

  const large = new DOMRect(0, 0, 320, 180);
  intersect([{ target: image, isIntersecting: false, boundingClientRect: large }]);
  expect(image).not.toHaveAttribute("data-image-placeholder-visible");
  intersect([
    { target: image, isIntersecting: true, boundingClientRect: new DOMRect(0, 0, 40, 40) },
  ]);
  expect(image).not.toHaveAttribute("data-image-placeholder-visible");
  intersect([{ target: image, isIntersecting: true, boundingClientRect: large }]);
  expect(image).toHaveAttribute("data-image-placeholder-visible");

  fireEvent.load(image);

  expect(unobserve).toHaveBeenCalledWith(image);
  expect(disconnect).toHaveBeenCalledTimes(1);
  expect(image).not.toHaveAttribute("data-image-placeholder-visible");
});

test("skips the reveal animation when an image loads offscreen", async () => {
  type Entry = Pick<IntersectionObserverEntry, "target" | "isIntersecting" | "boundingClientRect">;
  let intersect: (entries: Entry[]) => void = () => undefined;
  vi.stubGlobal(
    "IntersectionObserver",
    class {
      observe = vi.fn();
      unobserve = vi.fn();
      disconnect = vi.fn();

      constructor(callback: typeof intersect) {
        intersect = callback;
      }
    },
  );
  document.body.innerHTML =
    '<img class="image-placeholder" style="background-image: url(/placeholder.webp)" src="/pending.jpg" alt="test">';
  const image = document.querySelector("img")!;
  const animate = vi.fn();
  Object.defineProperty(image, "animate", { value: animate });
  teardown = setupTestBehaviors({ "image-placeholder": createImagePlaceholderBehavior });
  await waitForBehaviorMount();

  intersect([
    { target: image, isIntersecting: false, boundingClientRect: new DOMRect(0, 0, 320, 180) },
  ]);
  fireEvent.load(image);

  expect(image).not.toHaveClass("image-placeholder");
  expect(animate).not.toHaveBeenCalled();
});

test("marks broken images on error and cleans up placeholder state", async () => {
  type Entry = Pick<IntersectionObserverEntry, "target" | "isIntersecting" | "boundingClientRect">;
  let intersect: (entries: Entry[]) => void = () => undefined;
  const unobserve = vi.fn();
  const disconnect = vi.fn();
  vi.stubGlobal(
    "IntersectionObserver",
    class {
      observe = vi.fn();
      unobserve = unobserve;
      disconnect = disconnect;

      constructor(callback: typeof intersect) {
        intersect = callback;
      }
    },
  );
  document.body.innerHTML =
    '<img class="image-placeholder" style="background-image: url(/placeholder.webp); background-size: cover" src="/broken.jpg" alt="broken">';
  const image = document.querySelector("img")!;
  teardown = setupTestBehaviors({ "image-placeholder": createImagePlaceholderBehavior });
  await waitForBehaviorMount();

  intersect([
    { target: image, isIntersecting: true, boundingClientRect: new DOMRect(0, 0, 320, 180) },
  ]);
  expect(image).toHaveAttribute("data-image-placeholder-visible");

  fireEvent.error(image);

  expect(unobserve).toHaveBeenCalledWith(image);
  expect(disconnect).toHaveBeenCalledTimes(1);
  expect(image).not.toHaveClass("image-placeholder");
  expect(image).not.toHaveAttribute("data-image-placeholder-visible");
  expect(image).toHaveAttribute("data-image-error");
  expect(image.style.backgroundImage).toBe("");
});

test("marks an image that already failed before mount as broken", async () => {
  document.body.innerHTML =
    '<img class="image-placeholder" style="background-image: url(/placeholder.webp)" src="/broken.jpg" alt="broken">';
  const image = document.querySelector("img")!;
  Object.defineProperties(image, {
    complete: { configurable: true, value: true },
    naturalWidth: { configurable: true, value: 0 },
  });

  teardown = setupTestBehaviors({ "image-placeholder": createImagePlaceholderBehavior });
  await waitForBehaviorMount();

  expect(image).not.toHaveClass("image-placeholder");
  expect(image).toHaveAttribute("data-image-error");
  expect(image.style.backgroundImage).toBe("");
});

test("disconnects the observer and clears pulse state on teardown", async () => {
  type Entry = Pick<IntersectionObserverEntry, "target" | "isIntersecting" | "boundingClientRect">;
  let intersect: (entries: Entry[]) => void = () => undefined;
  const disconnect = vi.fn();
  vi.stubGlobal(
    "IntersectionObserver",
    class {
      observe = vi.fn();
      unobserve = vi.fn();
      disconnect = disconnect;

      constructor(callback: typeof intersect) {
        intersect = callback;
      }
    },
  );
  document.body.innerHTML = '<img class="image-placeholder" src="/pending.jpg" alt="test">';
  const image = document.querySelector("img")!;
  teardown = setupTestBehaviors({ "image-placeholder": createImagePlaceholderBehavior });
  await waitForBehaviorMount();

  intersect([
    { target: image, isIntersecting: true, boundingClientRect: new DOMRect(0, 0, 320, 180) },
  ]);
  expect(image).toHaveAttribute("data-image-placeholder-visible");

  teardown();
  teardown = undefined;

  expect(disconnect).toHaveBeenCalledTimes(1);
  expect(image).not.toHaveAttribute("data-image-placeholder-visible");
});

test("handles placeholder images mounted after a page swap", async () => {
  teardown = setupTestBehaviors({ "image-placeholder": createImagePlaceholderBehavior });
  runPageSwap(() => {
    document.body.innerHTML =
      '<main id="swap-target"><img class="image-placeholder" style="background-image: url(/placeholder.webp); background-size: cover; border-radius: 8px" src="/next.jpg" alt="test"></main>';
  });
  await waitForBehaviorMount();

  const image = document.querySelector("img")!;
  expect(image.style.backgroundImage).toContain("placeholder.webp");
  fireEvent.load(image);

  expect(image).not.toHaveClass("image-placeholder");
  expect(image.style.backgroundImage).toBe("");
  expect(image.style.backgroundSize).toBe("");
  expect(image.style.borderRadius).toBe("8px");
});
