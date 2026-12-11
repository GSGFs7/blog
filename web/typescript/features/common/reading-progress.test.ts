import { afterEach, beforeEach, expect, test, vi } from "vitest";

import { setupTestBehaviors, waitForBehaviorMount } from "@/core/behaviors/test-utils";
import { runPageSwap } from "@/test/page-lifecycle";

import createReadingProgressBehavior from "./reading-progress.behavior";

let teardown: (() => void) | undefined;
let currentScrollY = 0;
let documentScrollHeight = 2800;
let articleTop = 96;
let articleHeight = 2744;

function renderNavbar(): string {
  return `
    <nav class="site-navbar">
      <div class="site-navbar__inner">
        <div
          class="site-navbar__brand-slot"
          data-reading-progress-slot
          data-behavior="reading-progress"
        >
          <a class="site-navbar__brand" href="/">
            <span class="site-navbar__brand-text">Blog</span>
          </a>
          <button
            type="button"
            class="site-navbar__back-to-top"
            aria-label="回到顶部"
            tabindex="-1"
            aria-hidden="true"
          >
            <svg class="site-navbar__progress-ring" viewBox="0 0 24 24"></svg>
            <span class="site-navbar__progress-text" data-reading-progress-text>0%</span>
          </button>
        </div>
      </div>
    </nav>
  `;
}

function mockNavbarRect(): void {
  const navbar = document.querySelector<HTMLElement>(".site-navbar")!;
  vi.spyOn(navbar, "getBoundingClientRect").mockImplementation(
    () =>
      ({
        top: 0,
        bottom: 56,
        left: 0,
        right: 1024,
        width: 1024,
        height: 56,
        x: 0,
        y: 0,
        toJSON: () => ({}),
      }) as DOMRect,
  );
}

function renderArticlePage(): void {
  document.body.innerHTML = `
    ${renderNavbar()}
    <main>
      <article class="markdown-body">
        <p>Article content</p>
      </article>
    </main>
  `;

  mockNavbarRect();
  const article = document.querySelector<HTMLElement>("article.markdown-body")!;
  vi.spyOn(article, "getBoundingClientRect").mockImplementation(
    () =>
      ({
        top: articleTop - currentScrollY,
        bottom: articleTop - currentScrollY + articleHeight,
        left: 0,
        right: 800,
        width: 800,
        height: articleHeight,
        x: 0,
        y: articleTop - currentScrollY,
        toJSON: () => ({}),
      }) as DOMRect,
  );
}

function renderGeneralPage(): void {
  document.body.innerHTML = `
    ${renderNavbar()}
    <main>
      <section>Blog list</section>
    </main>
  `;
  mockNavbarRect();
}

beforeEach(() => {
  currentScrollY = 0;
  documentScrollHeight = 2800;
  articleTop = 96;
  articleHeight = 2744;

  vi.spyOn(window, "scrollY", "get").mockImplementation(() => currentScrollY);
  vi.spyOn(window, "innerHeight", "get").mockReturnValue(800);
  vi.spyOn(document.documentElement, "scrollHeight", "get").mockImplementation(
    () => documentScrollHeight,
  );
  vi.spyOn(window, "requestAnimationFrame").mockImplementation((cb) => {
    cb(0);
    return 1;
  });
  vi.spyOn(window, "cancelAnimationFrame").mockImplementation(() => {});
  vi.spyOn(window, "scrollTo").mockImplementation(() => {});
});

afterEach(() => {
  teardown?.();
  teardown = undefined;
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
  document.body.innerHTML = "";
});

test("tracks article progress on article pages and restores brand at top", async () => {
  renderArticlePage();
  teardown = setupTestBehaviors({ "reading-progress": createReadingProgressBehavior });
  await waitForBehaviorMount();

  const slot = document.querySelector<HTMLElement>("[data-reading-progress-slot]")!;
  const brand = slot.querySelector<HTMLElement>(".site-navbar__brand")!;
  const button = slot.querySelector<HTMLButtonElement>(".site-navbar__back-to-top")!;
  const text = slot.querySelector<HTMLElement>("[data-reading-progress-text]")!;

  expect(slot.dataset.state).toBeUndefined();
  expect(button).toHaveAttribute("aria-hidden", "true");
  expect(button.tabIndex).toBe(-1);

  // scrollable = 2744 - (800 - 56) = 2000
  // scrolled = 56 - (96 - 880) = 840 => progress = 0.42 => 42%
  currentScrollY = 880;
  window.dispatchEvent(new Event("scroll"));

  expect(slot.dataset.state).toBe("reading");
  expect(slot.style.getPropertyValue("--reading-progress")).toBe("0.4200");
  expect(text.textContent).toBe("42%");
  expect(button).toHaveAttribute("aria-hidden", "false");
  expect(button).toHaveAttribute("aria-label", "回到顶部（已阅读 42%）");
  expect(button.tabIndex).toBe(0);
  expect(brand).toHaveAttribute("aria-hidden", "true");
  expect(brand.tabIndex).toBe(-1);

  currentScrollY = 0;
  window.dispatchEvent(new Event("scroll"));

  expect(slot.dataset.state).toBeUndefined();
  expect(slot.style.getPropertyValue("--reading-progress")).toBe("");
  expect(button).toHaveAttribute("aria-hidden", "true");
  expect(button.tabIndex).toBe(-1);
  expect(brand).not.toHaveAttribute("aria-hidden");
  expect(brand).not.toHaveAttribute("tabindex");
});

test("tracks document scroll progress on non-article pages", async () => {
  renderGeneralPage();
  teardown = setupTestBehaviors({ "reading-progress": createReadingProgressBehavior });
  await waitForBehaviorMount();

  const slot = document.querySelector<HTMLElement>("[data-reading-progress-slot]")!;
  const text = slot.querySelector<HTMLElement>("[data-reading-progress-text]")!;

  // scrollable = 2800 - 800 = 2000; scrollY = 1000 => 50%
  currentScrollY = 1000;
  window.dispatchEvent(new Event("scroll"));

  expect(slot.dataset.state).toBe("reading");
  expect(slot.style.getPropertyValue("--reading-progress")).toBe("0.5000");
  expect(text.textContent).toBe("50%");
});

test("stays inactive for short pages that fit within the viewport", async () => {
  documentScrollHeight = 700;
  renderGeneralPage();
  teardown = setupTestBehaviors({ "reading-progress": createReadingProgressBehavior });
  await waitForBehaviorMount();

  currentScrollY = 200;
  window.dispatchEvent(new Event("scroll"));

  const slot = document.querySelector<HTMLElement>("[data-reading-progress-slot]")!;
  expect(slot.dataset.state).toBeUndefined();
});

test("scrolls back to top when clicking the progress button", async () => {
  renderGeneralPage();
  teardown = setupTestBehaviors({ "reading-progress": createReadingProgressBehavior });
  await waitForBehaviorMount();

  currentScrollY = 1000;
  window.dispatchEvent(new Event("scroll"));

  const button = document.querySelector<HTMLButtonElement>(".site-navbar__back-to-top")!;
  button.click();
  expect(window.scrollTo).toHaveBeenCalledWith({ top: 0, behavior: "smooth" });

  vi.stubGlobal(
    "matchMedia",
    vi.fn().mockReturnValue({
      matches: true,
    } as MediaQueryList),
  );
  button.click();
  expect(window.scrollTo).toHaveBeenLastCalledWith({ top: 0, behavior: "auto" });
});

test("re-mounts cleanly across page swaps between article and general pages", async () => {
  renderArticlePage();
  teardown = setupTestBehaviors({ "reading-progress": createReadingProgressBehavior });
  await waitForBehaviorMount();

  currentScrollY = 880;
  window.dispatchEvent(new Event("scroll"));
  expect(document.querySelector<HTMLElement>("[data-reading-progress-slot]")!.dataset.state).toBe(
    "reading",
  );

  currentScrollY = 0;
  runPageSwap(() => {
    renderGeneralPage();
  });
  await waitForBehaviorMount();

  const nextSlot = document.querySelector<HTMLElement>("[data-reading-progress-slot]")!;
  expect(nextSlot.dataset.state).toBeUndefined();

  currentScrollY = 1000;
  window.dispatchEvent(new Event("scroll"));
  expect(nextSlot.dataset.state).toBe("reading");
  expect(nextSlot.querySelector("[data-reading-progress-text]")!.textContent).toBe("50%");
});
