import { fireEvent, waitFor } from "@solidjs/testing-library";
import { afterEach, expect, test, vi } from "vitest";

import { runPageSwap } from "@/test/page-lifecycle";

import { setupBehaviors } from "../manager";
import { waitForBehaviorMount } from "../test-utils";

let teardown: (() => void) | undefined;

const defaultNavbarHtml = `
  <div id="site-navbar-avatar" class="site-navbar__avatar-wrap" data-app-preserve>
    <a class="site-navbar__avatar-link" href="/login">
      <picture>
        <source type="image/webp" srcset="/default.webp" />
        <img class="site-navbar__avatar" src="/default.png" alt="user's avatar" />
      </picture>
    </a>
  </div>
`;

afterEach(() => {
  teardown?.();
  teardown = undefined;
  document.body.innerHTML = "";
  window.sessionStorage.clear();
  vi.restoreAllMocks();
});

test("replaces navbar avatar with logged-in user's avatar", async () => {
  const fetchMock = vi.spyOn(globalThis, "fetch").mockResolvedValue(
    new Response(
      JSON.stringify({
        name: "Alice",
        avatar: "https://img.gsgfs.moe/mirror/aa/bb/test.webp",
      }),
      { status: 200, headers: { "Content-Type": "application/json" } },
    ),
  );

  document.body.innerHTML = defaultNavbarHtml;
  teardown = setupBehaviors();
  await waitForBehaviorMount();

  await waitFor(() => {
    const img = document.querySelector<HTMLImageElement>(".site-navbar__avatar");
    expect(img).not.toBeNull();
    expect(img?.src).toBe("https://img.gsgfs.moe/mirror/aa/bb/test.webp");
  });

  expect(fetchMock).toHaveBeenCalledWith(
    "/api/auth/oauth/me",
    expect.objectContaining({ credentials: "same-origin" }),
  );
  expect(document.querySelector(".site-navbar__avatar-link picture")).toBeNull();
  const img = document.querySelector<HTMLImageElement>(".site-navbar__avatar")!;
  expect(img.alt).toBe("Alice's avatar");
});

test("restores default avatar when user's avatar fails to load", async () => {
  vi.spyOn(globalThis, "fetch").mockResolvedValue(
    new Response(
      JSON.stringify({
        name: "Alice",
        avatar: "https://img.gsgfs.moe/mirror/aa/bb/broken.webp",
      }),
      { status: 200, headers: { "Content-Type": "application/json" } },
    ),
  );

  document.body.innerHTML = defaultNavbarHtml;
  teardown = setupBehaviors();
  await waitForBehaviorMount();

  await waitFor(() => {
    const img = document.querySelector<HTMLImageElement>(".site-navbar__avatar");
    expect(img?.src).toBe("https://img.gsgfs.moe/mirror/aa/bb/broken.webp");
  });

  const img = document.querySelector<HTMLImageElement>(".site-navbar__avatar")!;
  fireEvent.error(img);

  const restoredPicture = document.querySelector(".site-navbar__avatar-link picture");
  expect(restoredPicture).not.toBeNull();
  const restoredImg = restoredPicture?.querySelector<HTMLImageElement>("img");
  expect(restoredImg?.getAttribute("src")).toBe("/default.png");
});

test("keeps default avatar when unauthenticated or avatar is empty", async () => {
  vi.spyOn(globalThis, "fetch").mockResolvedValue(
    new Response(JSON.stringify({ message: "Not authenticated" }), { status: 401 }),
  );

  document.body.innerHTML = defaultNavbarHtml;
  teardown = setupBehaviors();
  await waitForBehaviorMount();
  await Promise.resolve();

  expect(document.querySelector(".site-navbar__avatar-link picture")).not.toBeNull();
  const img = document.querySelector<HTMLImageElement>(".site-navbar__avatar")!;
  expect(img.getAttribute("src")).toBe("/default.png");
});

test("does not recreate preserved avatar img across navigations and reverts on logout", async () => {
  let loggedIn = true;
  vi.spyOn(globalThis, "fetch").mockImplementation(async () => {
    if (!loggedIn) {
      return new Response(JSON.stringify({ message: "Not authenticated" }), { status: 401 });
    }
    return new Response(
      JSON.stringify({
        name: "Bob",
        avatar: "/media/mirror/11/22/test.webp",
      }),
      { status: 200, headers: { "Content-Type": "application/json" } },
    );
  });

  document.body.innerHTML = defaultNavbarHtml;
  teardown = setupBehaviors();
  await waitForBehaviorMount();

  await waitFor(() => {
    const img = document.querySelector<HTMLImageElement>(".site-navbar__avatar");
    expect(img?.getAttribute("src")).toBe("/media/mirror/11/22/test.webp");
  });

  const firstImg = document.querySelector<HTMLImageElement>(".site-navbar__avatar")!;

  // Simulate navigation where data-app-preserve keeps the same DOM node
  runPageSwap(() => {});
  await waitForBehaviorMount();
  await Promise.resolve();

  const afterSwapImg = document.querySelector<HTMLImageElement>(".site-navbar__avatar")!;
  expect(afterSwapImg).toBe(firstImg);

  // Simulate logout
  loggedIn = false;
  runPageSwap(() => {});
  await waitForBehaviorMount();

  await waitFor(() => {
    expect(document.querySelector(".site-navbar__avatar-link picture")).not.toBeNull();
  });
});

test("applies cached avatar synchronously before oauth/me resolves", async () => {
  window.sessionStorage.setItem(
    "site-navbar-avatar-v1",
    JSON.stringify({ name: "Alice", avatar: "/media/mirror/aa/bb/cached.webp" }),
  );

  let resolveFetch!: (resp: Response) => void;
  vi.spyOn(globalThis, "fetch").mockImplementation(
    () =>
      new Promise<Response>((resolve) => {
        resolveFetch = resolve;
      }),
  );

  document.body.innerHTML = defaultNavbarHtml;
  teardown = setupBehaviors();
  await waitForBehaviorMount();

  const img = document.querySelector<HTMLImageElement>(".site-navbar__avatar");
  expect(img?.getAttribute("src")).toBe("/media/mirror/aa/bb/cached.webp");

  resolveFetch(
    new Response(JSON.stringify({ name: "Alice", avatar: "/media/mirror/aa/bb/cached.webp" }), {
      status: 200,
      headers: { "Content-Type": "application/json" },
    }),
  );
  await Promise.resolve();

  expect(document.querySelector<HTMLImageElement>(".site-navbar__avatar")).toBe(img);
});
