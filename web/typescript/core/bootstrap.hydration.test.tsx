import { afterEach, beforeEach, expect, test, vi } from "vitest";

import { runPageSwap } from "@/test/page-lifecycle";

import { bootstrap, cleanup, setupIslands } from "./bootstrap";
import { APP_PAGE_EVENT, emitPageEvent } from "./navigation";

const solidWeb = vi.hoisted(() => {
  const dispose = vi.fn();
  return {
    dispose,
    hydrate: vi.fn(() => dispose),
    render: vi.fn(() => dispose),
  };
});

const loadIsland = vi.hoisted(() => vi.fn<(url: string) => Promise<() => null>>());

vi.mock("./island-loader", () => ({ loadIsland }));

vi.mock("@solidjs/web", async (importOriginal) => ({
  ...(await importOriginal<typeof import("@solidjs/web")>()),
  hydrate: solidWeb.hydrate,
  render: solidWeb.render,
}));

setupIslands();

function showIsland(html: string, url = "/example.js") {
  document.body.innerHTML = html;
  const registry = document.createElement("template");
  registry.id = "app-island-registry";
  registry.dataset.modules = JSON.stringify({ Example: url });
  document.body.append(registry);
}

beforeEach(() => {
  loadIsland.mockReset().mockResolvedValue(() => null);
  solidWeb.dispose.mockClear();
  solidWeb.hydrate.mockReset().mockReturnValue(solidWeb.dispose);
  solidWeb.render.mockReset().mockReturnValue(solidWeb.dispose);
  document.body.replaceChildren();
});

afterEach(() => {
  cleanup(document);
  document.body.replaceChildren();
  vi.restoreAllMocks();
});

test("uses hydration for server-rendered islands", async () => {
  showIsland(`
    <div data-solid-island="Example" data-solid-ssr data-props='{"initial":1024}'>
      <p>server markup</p>
    </div>
  `);

  const island = document.querySelector<HTMLElement>("[data-solid-island]");
  expect(island).not.toBeNull();
  const ssrRoot = island!.firstElementChild;

  bootstrap();

  await vi.waitFor(() => expect(solidWeb.hydrate).toHaveBeenCalledOnce());

  expect(solidWeb.hydrate).toHaveBeenCalledWith(expect.any(Function), island);
  expect(solidWeb.render).not.toHaveBeenCalled();
  expect(island?.firstElementChild).toBe(ssrRoot);
});

test("falls back to client rendering when hydration fails", async () => {
  const warning = vi.spyOn(console, "warn").mockImplementation(() => undefined);
  solidWeb.hydrate.mockImplementationOnce(() => {
    throw new Error("hydration failed");
  });
  showIsland(`
    <div data-solid-island="Example" data-solid-ssr>
      <p>server markup</p>
    </div>
  `);

  const island = document.querySelector<HTMLElement>("[data-solid-island]");
  expect(island).not.toBeNull();

  bootstrap();

  await vi.waitFor(() => expect(solidWeb.render).toHaveBeenCalledOnce());

  expect(island).toBeEmptyDOMElement();
  expect(warning).toHaveBeenCalledWith(
    "Failed to hydrate Solid island 'Example', falling back to CSR.",
    expect.any(Error),
  );
});

test("cleans up and mounts islands through the page lifecycle", async () => {
  showIsland('<div data-solid-island="Example"></div>');
  bootstrap();
  await vi.waitFor(() => expect(solidWeb.render).toHaveBeenCalledOnce());

  runPageSwap(() => {
    showIsland('<div data-solid-island="Example"></div>', "/next-example.js");
  });

  expect(solidWeb.dispose).toHaveBeenCalledOnce();
  await vi.waitFor(() => expect(solidWeb.render).toHaveBeenCalledTimes(2));
  expect(loadIsland.mock.calls).toEqual([["/example.js"], ["/next-example.js"]]);
});

test("does not mount an island whose page was replaced during component loading", async () => {
  let resolveComponent: ((component: () => null) => void) | undefined;
  loadIsland.mockImplementation(
    () =>
      new Promise((resolve) => {
        resolveComponent = resolve;
      }),
  );
  showIsland('<div data-solid-island="Example"></div>');

  bootstrap();
  emitPageEvent(document, APP_PAGE_EVENT.beforeSwap, {
    navigationId: 1,
    root: document.body,
    preservedRoots: [],
  });
  document.body.replaceChildren();
  resolveComponent?.(() => null);

  await vi.waitFor(() => expect(resolveComponent).toBeDefined());
  expect(solidWeb.hydrate).not.toHaveBeenCalled();
  expect(solidWeb.render).not.toHaveBeenCalled();
});

test("ignores a malformed island registry without throwing", () => {
  const error = vi.spyOn(console, "error").mockImplementation(() => {});
  const warning = vi.spyOn(console, "warn").mockImplementation(() => {});
  document.body.innerHTML =
    '<div data-solid-island="Example"></div>' +
    '<template id="app-island-registry" data-modules="{invalid"></template>';

  expect(() => bootstrap()).not.toThrow();
  expect(error).toHaveBeenCalledWith("Failed to parse island registry:", expect.any(SyntaxError));
  expect(warning).toHaveBeenCalledWith("Solid component 'Example' not found in registry.");
  expect(loadIsland).not.toHaveBeenCalled();
});
