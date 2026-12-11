import { afterEach, beforeEach, expect, test, vi } from "vitest";

import { createOAuthSessionStore, type OAuthSessionStore } from "./session";

let store: OAuthSessionStore;

beforeEach(() => {
  store = createOAuthSessionStore();
});

afterEach(() => {
  window.sessionStorage.clear();
  document.cookie = "csrftoken=; expires=Thu, 01 Jan 1970 00:00:00 GMT; path=/";
  store.reset();
  vi.restoreAllMocks();
});

test("deduplicates concurrent oauth/me requests and shares the session result", async () => {
  let resolveFetch!: (response: Response) => void;
  const fetchMock = vi.spyOn(globalThis, "fetch").mockImplementation(
    () =>
      new Promise<Response>((resolve) => {
        resolveFetch = resolve;
      }),
  );

  const first = store.load();
  const second = store.load();
  expect(fetchMock).toHaveBeenCalledTimes(1);

  resolveFetch(
    new Response(
      JSON.stringify({
        identity_id: 10,
        guest_id: "00000000-0000-0000-0000-000000000010",
        provider_key: "github",
        user_id: "100",
        name: "Ada",
        email: "ada@example.com",
        avatar: "https://img.gsgfs.moe/mirror/11/22/ada.webp",
      }),
      { status: 200, headers: { "Content-Type": "application/json" } },
    ),
  );

  const [a, b] = await Promise.all([first, second]);
  expect(a).toEqual(b);
  expect(store.current?.name).toBe("Ada");
  expect(store.readPreview()).toEqual({
    name: "Ada",
    avatar: "https://img.gsgfs.moe/mirror/11/22/ada.webp",
  });
});

test("revalidates when the tab is visible and shares a pending refresh with pageshow", async () => {
  const fetchMock = vi
    .spyOn(globalThis, "fetch")
    .mockResolvedValueOnce(Response.json({ name: "Ada", avatar: "/media/ada.webp" }))
    .mockResolvedValueOnce(new Response(null, { status: 401 }))
    .mockResolvedValueOnce(Response.json({ name: "Grace", avatar: "/media/grace.webp" }));
  const visibility = vi.spyOn(document, "visibilityState", "get").mockReturnValue("hidden");
  const desktopListener = vi.fn();
  const mobileListener = vi.fn();
  const unsubscribeDesktop = store.subscribe(desktopListener);
  const unsubscribeMobile = store.subscribe(mobileListener);
  await store.load();

  document.dispatchEvent(new Event("visibilitychange"));
  visibility.mockReturnValue("visible");
  window.dispatchEvent(new PageTransitionEvent("pageshow"));
  expect(fetchMock).toHaveBeenCalledTimes(1);

  document.dispatchEvent(new Event("visibilitychange"));
  window.dispatchEvent(new PageTransitionEvent("pageshow", { persisted: true }));
  expect(await store.load()).toBeNull();
  expect(fetchMock).toHaveBeenCalledTimes(2);
  expect(store.readPreview()).toBeNull();
  expect(desktopListener).toHaveBeenLastCalledWith(null);
  expect(mobileListener).toHaveBeenLastCalledWith(null);

  unsubscribeDesktop();
  window.dispatchEvent(new PageTransitionEvent("pageshow", { persisted: true }));
  expect(await store.load()).toMatchObject({ name: "Grace" });
  expect(mobileListener).toHaveBeenLastCalledWith(expect.objectContaining({ name: "Grace" }));
  expect(desktopListener).toHaveBeenLastCalledWith(null);

  unsubscribeMobile();
  document.dispatchEvent(new Event("visibilitychange"));
  window.dispatchEvent(new PageTransitionEvent("pageshow", { persisted: true }));
  expect(fetchMock).toHaveBeenCalledTimes(3);
});

test("retains the last confirmed session when a refresh returns a server error", async () => {
  vi.spyOn(globalThis, "fetch")
    .mockResolvedValueOnce(Response.json({ name: "Ada", avatar: "/media/ada.webp" }))
    .mockResolvedValueOnce(new Response(null, { status: 503 }));
  const listener = vi.fn();
  store.subscribe(listener);
  const session = await store.load();

  expect(await store.load({ force: true })).toBeUndefined();
  expect(store.current).toEqual(session);
  expect(store.readPreview()).toEqual({ name: "Ada", avatar: "/media/ada.webp" });
  expect(listener).toHaveBeenCalledExactlyOnceWith(session);
});

test("logout sends X-CSRFToken, clears session cache, and notifies listeners", async () => {
  document.cookie = "csrftoken=secret-csrf-token; path=/";
  const preview = { name: "Ada", avatar: "https://img.gsgfs.moe/mirror/11/22/ada.webp" };
  const fetchMock = vi
    .spyOn(globalThis, "fetch")
    .mockResolvedValueOnce(Response.json(preview))
    .mockResolvedValueOnce(new Response(null, { status: 204 }));
  await store.load();
  expect(store.readPreview()).toEqual(preview);
  const listener = vi.fn();
  const unsubscribe = store.subscribe(listener);

  const ok = await store.logout();
  unsubscribe();

  expect(ok).toBe(true);
  expect(fetchMock).toHaveBeenCalledWith(
    "/api/auth/oauth/logout",
    expect.objectContaining({
      method: "POST",
      credentials: "same-origin",
      headers: { "X-CSRFToken": "secret-csrf-token" },
    }),
  );
  expect(store.current).toBeNull();
  expect(store.readPreview()).toBeNull();
  expect(listener).toHaveBeenCalledWith(null);
});

test("discards a session response whose body finishes after logout", async () => {
  let resolveBody!: (body: unknown) => void;
  const body = new Promise<unknown>((resolve) => {
    resolveBody = resolve;
  });
  const response = new Response(null, { status: 200 });
  const readBody = vi.spyOn(response, "json").mockReturnValue(body);
  vi.spyOn(globalThis, "fetch")
    .mockResolvedValueOnce(response)
    .mockResolvedValueOnce(new Response(null, { status: 204 }));
  const listener = vi.fn();
  store.subscribe(listener);

  const pending = store.load({ force: true });
  await Promise.resolve();
  expect(readBody).toHaveBeenCalledOnce();

  expect(await store.logout()).toBe(true);
  resolveBody({ name: "Ada", avatar: "/media/ada.webp" });

  const result = await pending;
  expect(store.current).toBeNull();
  expect(store.readPreview()).toBeNull();
  expect(listener.mock.calls).toEqual([[null]]);
  expect(result).toBeUndefined();
});
