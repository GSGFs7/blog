import { fireEvent, waitFor } from "@solidjs/testing-library";
import { afterEach, expect, test, vi } from "vitest";

import { setupTestBehaviors, waitForBehaviorMount } from "@/core/behaviors/test-utils";
import { runPageSwap } from "@/test/page-lifecycle";

import createAuthLinkBehavior from "./auth-link.behavior";
import createLogoutFormBehavior from "./logout-form.behavior";
import createNavbarAvatarBehavior from "./navbar-avatar.behavior";
import { oauthSession } from "./session";

let teardown: (() => void) | undefined;

const defaultNavbarHtml = `
  <div id="site-navbar-avatar" class="site-navbar__avatar-wrap" data-app-preserve data-behavior="navbar-avatar">
    <a class="site-navbar__avatar-link" href="/login">
      <picture>
        <source type="image/webp" srcset="/default.webp" />
        <img class="site-navbar__avatar" src="/default.png" alt="user's avatar" />
      </picture>
    </a>
  </div>
`;

const authBehaviors = {
  "navbar-avatar": createNavbarAvatarBehavior,
  "logout-form": createLogoutFormBehavior,
  "auth-link": createAuthLinkBehavior,
};

afterEach(() => {
  teardown?.();
  teardown = undefined;
  document.body.innerHTML = "";
  window.sessionStorage.clear();
  window.history.replaceState({}, "", "/");
  oauthSession.reset();
  vi.restoreAllMocks();
});

test("replaces navbar avatar and switches destination to /user when logged in", async () => {
  const fetchMock = vi.spyOn(globalThis, "fetch").mockResolvedValue(
    new Response(
      JSON.stringify({
        identity_id: 1,
        guest_id: "00000000-0000-0000-0000-000000000001",
        provider_key: "github",
        user_id: "42",
        name: "Alice",
        email: "alice@example.com",
        avatar: "https://img.gsgfs.moe/mirror/aa/bb/test.webp",
      }),
      { status: 200, headers: { "Content-Type": "application/json" } },
    ),
  );

  document.body.innerHTML = defaultNavbarHtml;
  teardown = setupTestBehaviors(authBehaviors);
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
  const link = document.querySelector<HTMLAnchorElement>(".site-navbar__avatar-link")!;
  expect(link.getAttribute("href")).toBe("/user");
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
  teardown = setupTestBehaviors(authBehaviors);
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

test("keeps default avatar and attaches return_to when unauthenticated across navigations", async () => {
  window.history.replaceState({}, "", "/blog/hello?page=2");
  vi.spyOn(globalThis, "fetch").mockResolvedValue(
    new Response(JSON.stringify({ message: "Not authenticated" }), { status: 401 }),
  );

  document.body.innerHTML = defaultNavbarHtml;
  teardown = setupTestBehaviors(authBehaviors);
  await waitForBehaviorMount();
  await Promise.resolve();

  const preserved = document.getElementById("site-navbar-avatar")!;
  const link = document.querySelector<HTMLAnchorElement>(".site-navbar__avatar-link")!;
  expect(document.querySelector(".site-navbar__avatar-link picture")).not.toBeNull();
  expect(link.getAttribute("href")).toBe("/login?return_to=%2Fblog%2Fhello%3Fpage%3D2");

  window.history.replaceState({}, "", "/about");
  runPageSwap(() => {}, { preservedRoots: [preserved] });
  await waitForBehaviorMount();

  expect(link.getAttribute("href")).toBe("/login?return_to=%2Fabout");
});

test("keeps preserved avatar across navigations without refetching and reverts on logout", async () => {
  const fetchMock = vi.spyOn(globalThis, "fetch").mockResolvedValue(
    new Response(
      JSON.stringify({
        name: "Bob",
        avatar: "/media/mirror/11/22/test.webp",
      }),
      { status: 200, headers: { "Content-Type": "application/json" } },
    ),
  );

  document.body.innerHTML = defaultNavbarHtml;
  teardown = setupTestBehaviors(authBehaviors);
  await waitForBehaviorMount();

  await waitFor(() => {
    const img = document.querySelector<HTMLImageElement>(".site-navbar__avatar");
    expect(img?.getAttribute("src")).toBe("/media/mirror/11/22/test.webp");
  });

  const preserved = document.getElementById("site-navbar-avatar")!;
  const firstImg = document.querySelector<HTMLImageElement>(".site-navbar__avatar")!;

  runPageSwap(() => {}, { preservedRoots: [preserved] });
  await waitForBehaviorMount();
  await Promise.resolve();

  expect(fetchMock).toHaveBeenCalledTimes(1);
  expect(document.querySelector<HTMLImageElement>(".site-navbar__avatar")).toBe(firstImg);

  oauthSession.clear();

  await waitFor(() => {
    expect(document.querySelector(".site-navbar__avatar-link picture")).not.toBeNull();
    expect(document.querySelector(".site-navbar__avatar-link")?.getAttribute("href")).toBe(
      "/login",
    );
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
  teardown = setupTestBehaviors(authBehaviors);
  await waitForBehaviorMount();

  const img = document.querySelector<HTMLImageElement>(".site-navbar__avatar");
  expect(img?.getAttribute("src")).toBe("/media/mirror/aa/bb/cached.webp");
  expect(document.querySelector(".site-navbar__avatar-link")?.getAttribute("href")).toBe("/user");

  resolveFetch(
    new Response(JSON.stringify({ name: "Alice", avatar: "/media/mirror/aa/bb/cached.webp" }), {
      status: 200,
      headers: { "Content-Type": "application/json" },
    }),
  );
  await Promise.resolve();

  expect(document.querySelector<HTMLImageElement>(".site-navbar__avatar")).toBe(img);
});

test("logout-form clears cached session and updates auth-link on submit", async () => {
  window.sessionStorage.setItem(
    "site-navbar-avatar-v1",
    JSON.stringify({ name: "Alice", avatar: "/media/mirror/aa/bb/cached.webp" }),
  );
  vi.spyOn(globalThis, "fetch").mockResolvedValue(
    new Response(JSON.stringify({ name: "Alice", avatar: "/media/mirror/aa/bb/cached.webp" }), {
      status: 200,
      headers: { "Content-Type": "application/json" },
    }),
  );

  document.body.innerHTML = `
    <a id="mobile-auth" href="/login" data-behavior="auth-link" data-auth-label="Account">Login</a>
    <form id="logout" method="post" action="/logout" data-behavior="logout-form">
      <button type="submit">Log out</button>
    </form>
  `;
  teardown = setupTestBehaviors(authBehaviors);
  await waitForBehaviorMount();

  const mobileLink = document.getElementById("mobile-auth")!;
  await waitFor(() => {
    expect(mobileLink.getAttribute("href")).toBe("/user");
    expect(mobileLink.textContent).toBe("Alice");
  });

  const form = document.getElementById("logout") as HTMLFormElement;
  form.addEventListener("submit", (event) => event.preventDefault());
  fireEvent.submit(form);

  expect(window.sessionStorage.getItem("site-navbar-avatar-v1")).toBeNull();
  expect(mobileLink.getAttribute("href")).toBe("/login");
  expect(mobileLink.textContent).toBe("Login");
});

test("restores the mobile login label from an authenticated history snapshot", async () => {
  oauthSession.clear();
  window.history.replaceState({}, "", "/blog/hello?page=2");
  teardown = setupTestBehaviors(authBehaviors);

  runPageSwap(() => {
    document.body.innerHTML = `
      <a id="mobile-auth" href="/user" data-behavior="auth-link"
         data-auth-label="Account" data-login-label="Login">Alice</a>
    `;
  });
  await waitForBehaviorMount();

  const mobileLink = document.getElementById("mobile-auth")!;
  expect(mobileLink.getAttribute("href")).toBe("/login?return_to=%2Fblog%2Fhello%3Fpage%3D2");
  expect(mobileLink.textContent).toBe("Login");
});
