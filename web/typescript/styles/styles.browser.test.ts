import { afterEach, expect, test } from "vitest";

import { setupTestBehaviors } from "@/core/behaviors/test-utils";
import createArticleBehavior from "@/features/article/article.behavior";

import "./globals.css";
import "./markdown.css";

let teardown: (() => void) | undefined;

afterEach(() => {
  teardown?.();
  teardown = undefined;
  document.body.replaceChildren();
  window.scrollTo(0, 0);
});

function styleOf(root: Element, selector: string, pseudo?: string) {
  const element = root.querySelector(selector);
  if (element === null) throw new Error(`Missing ${selector} inside ${root.tagName}`);
  return getComputedStyle(element, pseudo);
}

test("utilities override global and Markdown component defaults", () => {
  document.body.innerHTML = `
    <main class="site-main max-w-none pt-0"></main>
    <article class="markdown-body">
      <h1 class="text-[23px]">Heading</h1>
    </article>
    <div class="music-track rounded-none p-3.25"></div>
  `;

  const main = getComputedStyle(document.querySelector("main")!);
  expect(main.maxWidth).toBe("none");
  expect(main.paddingTop).toBe("0px");
  expect(getComputedStyle(document.querySelector("h1")!).fontSize).toBe("23px");
  const track = getComputedStyle(document.querySelector(".music-track")!);
  expect(track.borderRadius).toBe("0px");
  expect(track.padding).toBe("13px");
});

test.each(["article", "poem"])("%s prose styles stop at island internals", (layout) => {
  const content = `
    <h1>Heading</h1>
    <p><a href="#example">Link</a> <code>code</code></p>
    <ul><li>Item</li></ul>
    <pre><code>block</code></pre>
  `;
  document.body.innerHTML = `
    <article class="markdown-body markdown-body--${layout} is-decorated">
      <section id="prose">${content}</section>
      <section data-solid-island="Example">${content}</section>
    </article>
  `;

  const prose = document.querySelector("#prose")!;
  const island = document.querySelector("[data-solid-island]")!;

  expect(parseFloat(styleOf(prose, "p").marginBottom)).toBeGreaterThan(0);
  expect(styleOf(island, "p").marginBottom).toBe("0px");
  expect(styleOf(prose, "ul").listStyleType).toBe("disc");
  expect(styleOf(island, "ul").listStyleType).toBe("none");

  expect(styleOf(prose, "pre").backgroundColor).not.toBe("rgba(0, 0, 0, 0)");
  expect(styleOf(island, "pre").backgroundColor).toBe("rgba(0, 0, 0, 0)");

  expect(styleOf(prose, "a").color).not.toBe(styleOf(island, "a").color);
  expect(styleOf(island, "a").color).toBe(styleOf(island, "p").color);

  for (const selector of ["h1", "a", "p > code"]) {
    expect(styleOf(prose, selector, "::before").content).not.toBe("none");
    expect(styleOf(island, selector, "::before").content).toBe("none");
  }
});

test("Markdown image styles do not clobber island cover styles", () => {
  document.body.innerHTML = `
    <article class="markdown-body">
      <img id="prose-image" class="is-zoomable" alt="Prose">
      <span data-solid-island="MusicTrack">
        <div class="music-track"><button class="music-cover"><img class="is-zoomable" alt="Cover"></button></div>
      </span>
    </article>
  `;

  expect(getComputedStyle(document.querySelector("#prose-image")!).cursor).toBe("zoom-in");
  expect(getComputedStyle(document.querySelector(".music-cover img")!).cursor).not.toBe("zoom-in");
  expect(
    getComputedStyle(document.querySelector(".music-cover img")!).transitionProperty,
  ).toContain("filter");
});

test("zoomed image inside a spoiler escapes overflow clipping and article backdrop-filter", async () => {
  const svg =
    "data:image/svg+xml," +
    encodeURIComponent(
      '<svg xmlns="http://www.w3.org/2000/svg" width="800" height="600"><rect width="800" height="600" fill="#3b82f6"/></svg>',
    );
  document.body.innerHTML = `
    <article class="markdown-body backdrop-blur-lg" data-behavior="article" style="width: 320px; margin: 24px;">
      <details class="spoiler" open>
        <summary>spoiler</summary>
        <img id="spoiler-image" src="${svg}" alt="Spoiler" style="width: 160px; height: 120px;">
      </details>
    </article>
  `;

  const article = document.querySelector("article")!;
  const spoiler = document.querySelector<HTMLDetailsElement>("details.spoiler")!;
  const image = document.querySelector<HTMLImageElement>("#spoiler-image")!;
  if (!image.complete) {
    await new Promise<void>((resolve) => {
      image.addEventListener("load", () => resolve(), { once: true });
    });
  }

  const initialBackdrop = getComputedStyle(article).backdropFilter;
  expect(initialBackdrop).not.toBe("none");
  expect(getComputedStyle(spoiler).overflow).toBe("hidden");

  teardown = setupTestBehaviors({ article: createArticleBehavior });
  await expect.poll(() => image.classList.contains("is-zoomable")).toBe(true);
  image.click();

  const clone = document.querySelector<HTMLImageElement>("img.zoom-image")!;
  expect(clone).not.toBeNull();
  expect(clone.parentElement).toBe(document.body);
  expect(getComputedStyle(image).visibility).toBe("hidden");
  expect(getComputedStyle(article).backdropFilter).toBe(initialBackdrop);

  clone.style.transition = "none";
  const spoilerRect = spoiler.getBoundingClientRect();
  const cloneRect = clone.getBoundingClientRect();
  expect(cloneRect.width).toBeGreaterThan(spoilerRect.width);
  expect(cloneRect.height).toBeGreaterThan(spoilerRect.height);

  const centerHit = document.elementFromPoint(
    cloneRect.left + cloneRect.width / 2,
    cloneRect.top + cloneRect.height / 2,
  );
  expect(centerHit).toBe(clone);
});

test("zoom clone stays aligned with the image while scrolling during close", async () => {
  const svg =
    "data:image/svg+xml," +
    encodeURIComponent(
      '<svg xmlns="http://www.w3.org/2000/svg" width="800" height="600"><rect width="800" height="600" fill="#3b82f6"/></svg>',
    );
  document.body.innerHTML = `
    <div style="height: 2000px; padding-top: 300px;">
      <article class="markdown-body" data-behavior="article" style="width: 320px; margin: 0 auto;">
        <img id="scroll-image" src="${svg}" alt="Scroll" style="width: 160px; height: 120px;">
      </article>
    </div>
  `;

  window.scrollTo(0, 150);
  const image = document.querySelector<HTMLImageElement>("#scroll-image")!;
  if (!image.complete) {
    await new Promise<void>((resolve) => {
      image.addEventListener("load", () => resolve(), { once: true });
    });
  }

  teardown = setupTestBehaviors({ article: createArticleBehavior });
  await expect.poll(() => image.classList.contains("is-zoomable")).toBe(true);
  image.click();

  const clone = document.querySelector<HTMLImageElement>("img.zoom-image")!;
  expect(clone).not.toBeNull();

  window.scrollTo(0, 220);
  window.dispatchEvent(new Event("scroll"));
  clone.style.transition = "none";

  window.scrollTo(0, 320);
  const cloneRect = clone.getBoundingClientRect();
  const imageRect = image.getBoundingClientRect();
  expect(cloneRect.top).toBeCloseTo(imageRect.top, 1);
  expect(cloneRect.left).toBeCloseTo(imageRect.left, 1);
  expect(cloneRect.width).toBeCloseTo(imageRect.width, 1);
  expect(cloneRect.height).toBeCloseTo(imageRect.height, 1);
});

test("md-larger scales nested text up to three levels and stops at islands", () => {
  document.body.innerHTML = `
    <article class="markdown-body">
      <p id="base">
        <span id="l1" class="md-larger">
          <span id="l2" class="md-larger">
            <span id="l3" class="md-larger">
              <span id="l4" class="md-larger">text</span>
            </span>
          </span>
        </span>
      </p>
      <div data-solid-island="Example">
        <p id="island-base"><span id="island-l1" class="md-larger">text</span></p>
      </div>
    </article>
  `;

  const size = (selector: string) =>
    parseFloat(getComputedStyle(document.querySelector(selector)!).fontSize);
  const base = size("#base");

  expect(size("#l1")).toBeCloseTo(base * 1.25, 2);
  expect(size("#l2")).toBeCloseTo(base * 1.25 ** 2, 2);
  expect(size("#l3")).toBeCloseTo(base * 1.25 ** 3, 2);
  expect(size("#l4")).toBeCloseTo(base * 1.25 ** 3, 2);
  expect(size("#island-l1")).toBeCloseTo(size("#island-base"), 2);
});

test("Markdown images cap tall portrait images, protect long screenshots, and respect explicit sizes", async () => {
  const makeSvg = (w: number, h: number) =>
    "data:image/svg+xml," +
    encodeURIComponent(
      `<svg xmlns="http://www.w3.org/2000/svg" width="${w}" height="${h}"><rect width="${w}" height="${h}" fill="#3b82f6"/></svg>`,
    );

  document.body.innerHTML = `
    <article class="markdown-body" style="width: 900px; --md-img-max-height: 400px; --md-img-min-capped-width: 220px;">
      <span class="md-img-container" data-caption="Ratio portrait">
        <picture>
          <img id="ratio-portrait" src="${makeSvg(900, 1250)}" width="900" height="1250" style="--md-img-ratio:0.72" alt="Ratio portrait">
        </picture>
      </span>
      <span class="md-img-container" data-caption="Legacy portrait">
        <picture>
          <img id="legacy-portrait" src="${makeSvg(900, 1250)}" width="900" height="1250" alt="Legacy portrait">
        </picture>
      </span>
      <span class="md-img-container" data-caption="Landscape">
        <picture>
          <img id="landscape" src="${makeSvg(1600, 900)}" width="1600" height="900" style="--md-img-ratio:1.7778" alt="Landscape">
        </picture>
      </span>
      <span class="md-img-container" data-caption="Long screenshot">
        <picture>
          <img id="long-shot" src="${makeSvg(800, 3200)}" width="800" height="3200" style="--md-img-ratio:0.25" alt="Long screenshot">
        </picture>
      </span>
      <span class="md-img-container" data-caption="Explicit px">
        <picture>
          <img id="explicit-px" src="${makeSvg(900, 1250)}" width="900" height="1250" data-md-size="240px" style="width:240px" alt="Explicit px">
        </picture>
      </span>
      <span class="md-img-container" data-caption="Explicit pct">
        <picture>
          <img id="explicit-pct" src="${makeSvg(900, 1250)}" width="900" height="1250" data-md-size="50%" style="width:50%" alt="Explicit pct">
        </picture>
      </span>
      <span class="md-img-container" data-caption="Explicit full">
        <picture>
          <img id="explicit-full" src="${makeSvg(900, 1250)}" width="900" height="1250" data-md-size="full" alt="Explicit full">
        </picture>
      </span>
    </article>
  `;

  const images = Array.from(document.querySelectorAll<HTMLImageElement>("article img"));
  await Promise.all(
    images.map((image) =>
      image.complete
        ? Promise.resolve()
        : new Promise<void>((resolve) => {
            image.addEventListener("load", () => resolve(), { once: true });
          }),
    ),
  );

  const rectOf = (id: string) => document.querySelector(`#${id}`)!.getBoundingClientRect();

  // Ratio-annotated portrait: height capped at 400px, width proportionally scaled to 288px
  const ratioPortrait = rectOf("ratio-portrait");
  expect(ratioPortrait.height).toBeCloseTo(400, 1);
  expect(ratioPortrait.width).toBeCloseTo(288, 1);

  // Legacy cached portrait without --md-img-ratio: also capped proportionally without distortion
  const legacyPortrait = rectOf("legacy-portrait");
  expect(legacyPortrait.height).toBeCloseTo(400, 1);
  expect(legacyPortrait.width).toBeCloseTo(288, 1);

  // Landscape (16:9): capped at 400px height -> ~711px width (or container width if narrower)
  const landscape = rectOf("landscape");
  expect(landscape.width / landscape.height).toBeCloseTo(16 / 9, 2);

  // Ultra-tall screenshot (800x3200): protected by min-capped-width (220px) instead of shrinking to 100px
  const longShot = rectOf("long-shot");
  expect(longShot.width).toBeCloseTo(220, 1);
  expect(longShot.height).toBeCloseTo(880, 1);

  // Explicit pixel width (240px) preserves aspect ratio (333.3px height)
  const explicitPx = rectOf("explicit-px");
  expect(explicitPx.width).toBeCloseTo(240, 1);
  expect(explicitPx.height).toBeCloseTo(333.33, 0);

  // Explicit percentage width (50%) resolves against container width
  const containerWidth = document
    .querySelector("#explicit-pct")!
    .closest(".md-img-container")!
    .getBoundingClientRect().width;
  const explicitPct = rectOf("explicit-pct");
  expect(explicitPct.width).toBeCloseTo(containerWidth * 0.5, 1);
  expect(explicitPct.height).toBeCloseTo((explicitPct.width * 1250) / 900, 1);

  // Explicit |full opts out of max-height cap and fills container width
  const explicitFull = rectOf("explicit-full");
  expect(explicitFull.width).toBeCloseTo(containerWidth, 1);
  expect(explicitFull.height).toBeGreaterThan(400);
});
