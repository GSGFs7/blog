import { fireEvent } from "@solidjs/testing-library";
import { afterEach, expect, test } from "vitest";

import { setupTestBehaviors, waitForBehaviorMount } from "@/core/behaviors/test-utils";
import { runPageSwap } from "@/test/page-lifecycle";

import createClickSwapBehavior from "./click-swap.behavior";

let teardown: (() => void) | undefined;

afterEach(() => {
  teardown?.();
  teardown = undefined;
  document.body.innerHTML = "";
});

const sampleMarkup = `
  <div data-click-swap="3" data-behavior="click-swap">
    <picture><img src="/main.png" alt="main" data-click-swap-trigger="true"></picture>
    <div data-click-swap-from>
      <picture><img src="/before.avif" alt=""></picture>
    </div>
    <div data-click-swap-to hidden>
      <picture><img src="/after.webp" alt="" loading="lazy"></picture>
    </div>
  </div>
`;

test("swaps elements after reaching the configured click count", async () => {
  document.body.innerHTML = sampleMarkup;
  teardown = setupTestBehaviors({ "click-swap": createClickSwapBehavior });
  await waitForBehaviorMount();

  const trigger = document.querySelector<HTMLElement>("[data-click-swap-trigger]")!;
  const from = document.querySelector<HTMLElement>("[data-click-swap-from]")!;
  const to = document.querySelector<HTMLElement>("[data-click-swap-to]")!;
  const toImage = to.querySelector<HTMLImageElement>("img")!;

  expect(from.hidden).toBe(false);
  expect(to.hidden).toBe(true);
  expect(toImage.getAttribute("loading")).toBe("lazy");

  fireEvent.click(trigger);
  expect(from.hidden).toBe(false);
  expect(to.hidden).toBe(true);
  expect(toImage.loading).toBe("eager");

  fireEvent.click(trigger);
  expect(from.hidden).toBe(false);
  expect(to.hidden).toBe(true);

  fireEvent.click(trigger);
  expect(from.hidden).toBe(true);
  expect(to.hidden).toBe(false);

  fireEvent.click(trigger);
  expect(from.hidden).toBe(true);
  expect(to.hidden).toBe(false);
});

test("mounts cleanly after a page swap and ignores solid islands", async () => {
  document.body.innerHTML = `<div data-solid-island="Test">${sampleMarkup}</div>`;
  teardown = setupTestBehaviors({ "click-swap": createClickSwapBehavior });
  await waitForBehaviorMount();

  const islandTrigger = document.querySelector<HTMLElement>("[data-click-swap-trigger]")!;
  const islandFrom = document.querySelector<HTMLElement>("[data-click-swap-from]")!;
  const islandTo = document.querySelector<HTMLElement>("[data-click-swap-to]")!;
  fireEvent.click(islandTrigger);
  fireEvent.click(islandTrigger);
  fireEvent.click(islandTrigger);
  expect(islandFrom.hidden).toBe(false);
  expect(islandTo.hidden).toBe(true);

  runPageSwap(() => {
    document.body.innerHTML = `<main id="swap-target">${sampleMarkup}</main>`;
  });
  await waitForBehaviorMount();

  const trigger = document.querySelector<HTMLElement>("[data-click-swap-trigger]")!;
  const from = document.querySelector<HTMLElement>("[data-click-swap-from]")!;
  const to = document.querySelector<HTMLElement>("[data-click-swap-to]")!;

  fireEvent.click(trigger);
  fireEvent.click(trigger);
  fireEvent.click(trigger);
  expect(from.hidden).toBe(true);
  expect(to.hidden).toBe(false);
});
