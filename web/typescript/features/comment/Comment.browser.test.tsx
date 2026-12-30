import { cleanup, render, screen } from "@solidjs/testing-library";
import { afterEach, expect, test, vi } from "vitest";
import { page, userEvent } from "vitest/browser";

import { oauthSession } from "@/features/auth/session";

import "@/styles/globals.css";

import { Comment } from "./Comment.island";

afterEach(() => {
  cleanup();
  window.sessionStorage.clear();
  oauthSession.reset();
  vi.restoreAllMocks();
});

test("scrolls the selected floor above the docked composer and releases it on cancel", async ({
  onTestFinished,
}) => {
  const { innerWidth, innerHeight } = window;
  onTestFinished(() => page.viewport(innerWidth, innerHeight));
  await page.viewport(1100, 750);
  const comments = [1, 2, 3].map((id) => ({
    id,
    post_id: 7,
    content: "<p>Hello</p>",
    guest_name: "Alice",
    is_anonymous: false,
    author_key: "alice",
    created_at: "2026-12-24T12:00:00Z",
    avatar: "",
  }));
  vi.spyOn(globalThis, "fetch").mockImplementation(async (url) =>
    url === "/api/comment/post/7/all"
      ? Response.json({ comments })
      : new Response(null, { status: 401 }),
  );

  render(() => (
    <div class="site-shell" style={{ "padding-top": "100vh" }}>
      <main class="site-main">
        <Comment id={7} />
      </main>
      <footer class="site-footer">Footer</footer>
    </div>
  ));
  const floor = await screen.findByRole("button", { name: "回复 Alice (#1)" });
  const entry = floor.closest("article")!;
  const form = screen.getByRole("textbox").closest("form")!;
  window.scrollTo({ top: document.documentElement.scrollHeight, behavior: "instant" });
  window.scrollBy({ top: -120, behavior: "instant" });
  const before = window.scrollY;
  floor.click();

  const bar = (await screen.findByRole("button", { name: "取消回复" })).parentElement!;
  await vi.waitFor(() => {
    const gap = bar.getBoundingClientRect().top - entry.getBoundingClientRect().bottom;
    expect(Math.abs(gap - 12)).toBeLessThan(1);
  });
  expect(window.scrollY).toBeLessThan(before);
  expect(window.innerHeight - form.getBoundingClientRect().bottom).toBeCloseTo(16);
  expect(document.documentElement.scrollWidth).toBeLessThanOrEqual(window.innerWidth);
  const formRect = form.getBoundingClientRect();
  expect(
    document.elementFromPoint(formRect.left + formRect.width / 2, window.innerHeight - 4),
  ).toBe(form);

  const aligned = window.scrollY;
  window.scrollBy({ top: 40, behavior: "instant" });
  expect(window.scrollY).toBeGreaterThan(aligned);
  expect(window.innerHeight - form.getBoundingClientRect().bottom).toBeCloseTo(16);

  const second = screen.getByRole("button", { name: "回复 Alice (#2)" });
  second.click();
  await screen.findByText("(#2)");
  expect(window.innerHeight - form.getBoundingClientRect().bottom).toBeCloseTo(16);

  await page.viewport(414, 460);
  await vi.waitFor(() => {
    expect(window.innerHeight - form.getBoundingClientRect().bottom).toBeCloseTo(12);
  });
  expect(document.documentElement.scrollWidth).toBeLessThanOrEqual(window.innerWidth);

  second.click();
  await vi.waitFor(() => expect(bar).not.toBeInTheDocument());
  expect(getComputedStyle(form).position).not.toBe("fixed");
});

test("keeps a draft docked at the page bottom and floats only when scrolled above it", async ({
  onTestFinished,
}) => {
  const { innerWidth, innerHeight } = window;
  onTestFinished(() => page.viewport(innerWidth, innerHeight));
  await page.viewport(1100, 750);
  const fetchMock = vi.spyOn(globalThis, "fetch").mockImplementation(async (url) => {
    if (url === "/api/auth/oauth/me") return Response.json({ guest_id: "guest", name: "Alice" });
    if (url === "/api/comment/browser/captcha")
      return Response.json({
        mode: "pow",
        authenticated: true,
        allow_comments: true,
        allow_anonymous: false,
        turnstile_site_key: "",
      });
    return Response.json({ comments: [] });
  });
  render(() => (
    <div class="site-shell" style={{ "padding-top": "150vh" }}>
      <main class="site-main">
        <Comment id={7} />
      </main>
      <footer class="site-footer">Footer</footer>
    </div>
  ));
  await screen.findByText("Alice");
  expect(fetchMock).not.toHaveBeenCalledWith("/api/comment/browser/captcha", expect.anything());

  window.scrollTo({ top: document.documentElement.scrollHeight, behavior: "instant" });
  const checkbox = await screen.findByRole("checkbox");
  const editor = screen.getByRole("textbox");
  const form = editor.closest("form")!;
  const footer = screen.getByText("Footer");

  const naturalTop = form.getBoundingClientRect().top;
  editor.focus();
  await userEvent.fill(editor, "草稿");
  expect(getComputedStyle(form).position).not.toBe("fixed");
  expect(form.getBoundingClientRect().top).toBeCloseTo(naturalTop);
  const footerRect = footer.getBoundingClientRect();
  expect(
    document.elementFromPoint(
      footerRect.left + footerRect.width / 2,
      footerRect.top + footerRect.height / 2,
    ),
  ).toBe(footer);

  window.scrollBy({ top: -200, behavior: "instant" });
  await vi.waitFor(() => expect(getComputedStyle(form).position).toBe("fixed"));
  const floatingTop = form.getBoundingClientRect().top;
  window.scrollBy({ top: -120, behavior: "instant" });
  checkbox.focus({ preventScroll: true });
  expect(form.getBoundingClientRect().top).toBeCloseTo(floatingTop);

  window.scrollTo({ top: document.documentElement.scrollHeight, behavior: "instant" });
  await vi.waitFor(() => expect(getComputedStyle(form).position).not.toBe("fixed"));
  expect(form.getBoundingClientRect().top).toBeCloseTo(naturalTop);

  window.scrollBy({ top: -200, behavior: "instant" });
  await vi.waitFor(() => expect(getComputedStyle(form).position).toBe("fixed"));
  screen.getByText("Comment").click();
  await vi.waitFor(() => expect(getComputedStyle(form).position).not.toBe("fixed"));
  expect(editor).toHaveValue("草稿");
});

test("keeps composer in-flow when replying to the bottom floor at page bottom", async ({
  onTestFinished,
}) => {
  const { innerWidth, innerHeight } = window;
  onTestFinished(() => page.viewport(innerWidth, innerHeight));
  await page.viewport(1100, 750);
  const comments = [1, 2, 3].map((id) => ({
    id,
    post_id: 7,
    content: "<p>Hello</p>",
    guest_name: "Alice",
    is_anonymous: false,
    author_key: "alice",
    created_at: "2026-12-24T12:00:00Z",
    avatar: "",
  }));
  vi.spyOn(globalThis, "fetch").mockImplementation(async (url) =>
    url === "/api/comment/post/7/all"
      ? Response.json({ comments })
      : new Response(null, { status: 401 }),
  );

  render(() => (
    <div class="site-shell" style={{ "padding-top": "100vh" }}>
      <main class="site-main">
        <Comment id={7} />
      </main>
      <footer class="site-footer">Footer</footer>
    </div>
  ));
  const lastFloor = await screen.findByRole("button", { name: "回复 Alice (#3)" });
  const form = screen.getByRole("textbox").closest("form")!;

  window.scrollTo({ top: document.documentElement.scrollHeight, behavior: "instant" });
  const beforeScroll = window.scrollY;
  const naturalTop = form.getBoundingClientRect().top;
  lastFloor.click();
  await screen.findByText("(#3)");
  expect(getComputedStyle(form).position).not.toBe("fixed");
  expect(form.getBoundingClientRect().top).toBeCloseTo(naturalTop);
  expect(window.scrollY).toBeCloseTo(beforeScroll);
});

test("locks the reply target while posting and restores the draft on failure", async ({
  onTestFinished,
}) => {
  document.cookie = "csrftoken=browser-test; path=/";
  onTestFinished(() => {
    document.cookie = "csrftoken=; Max-Age=0; path=/";
  });
  const pending = Promise.withResolvers<Response>();
  const comments = [1, 2].map((id) => ({
    id,
    post_id: 7,
    root_id: id === 2 ? 1 : null,
    content: "<p>Hello</p>",
    guest_name: "Alice",
    author_key: "alice",
    created_at: "2026-12-24T12:00:00Z",
    avatar: "",
  }));
  vi.spyOn(globalThis, "fetch").mockImplementation(async (url) => {
    if (url === "/api/auth/oauth/me") return Response.json({ identity_id: 1, name: "Alice" });
    if (url === "/api/comment/browser/captcha")
      return Response.json({
        mode: "none",
        authenticated: true,
        allow_comments: true,
        allow_anonymous: false,
        turnstile_site_key: "",
      });
    if (url === "/api/comment/browser/new") return pending.promise;
    return Response.json({ comments });
  });

  render(() => <Comment id={7} />);
  const root = await screen.findByRole("button", { name: "回复 Alice (#1)" });
  const reply = screen.getByRole("button", { name: "回复 Alice (#1.1)" });
  const submit = screen.getByRole("button", { name: "Submit" });
  await vi.waitFor(() => expect(submit).toBeEnabled());
  reply.click();
  const cancel = await screen.findByRole("button", { name: "取消回复" });
  const editor = screen.getByRole("textbox");
  await userEvent.fill(editor, "草稿");
  submit.click();
  await vi.waitFor(() => expect(root).toBeDisabled());
  expect(reply).toBeDisabled();
  expect(cancel).toBeDisabled();
  root.click();
  cancel.click();
  pending.resolve(new Response(null, { status: 429 }));
  await screen.findByRole("alert");
  expect(editor).toHaveValue("草稿");
  expect(reply).toHaveAttribute("aria-pressed", "true");
  expect(root).toBeEnabled();
  expect(cancel).toBeEnabled();
});

test("lets signed-out visitors draft a reply, links back to #comments, and restores draft after sign-in", async ({
  onTestFinished,
}) => {
  const originalUrl = window.location.pathname + window.location.search + window.location.hash;
  onTestFinished(() => window.history.replaceState(null, "", originalUrl));
  window.history.replaceState(null, "", "/blog/post-7");
  let signedIn = false;
  const comments = [
    {
      id: 1,
      post_id: 7,
      content: "<p>Hello</p>",
      guest_name: "Alice",
      is_anonymous: false,
      author_key: "alice",
      created_at: "2026-12-24T12:00:00Z",
      avatar: "",
    },
  ];
  const fetchMock = vi.spyOn(globalThis, "fetch").mockImplementation(async (url) => {
    if (url === "/api/auth/oauth/me") {
      return signedIn
        ? Response.json({ identity_id: 2, name: "Bob", avatar: "" })
        : new Response(null, { status: 401 });
    }
    if (url === "/api/comment/browser/captcha") {
      return Response.json({
        mode: "none",
        authenticated: signedIn,
        allow_comments: true,
        allow_anonymous: false,
        turnstile_site_key: "",
      });
    }
    return Response.json({ comments });
  });

  const first = render(() => <Comment id={7} />);
  expect(document.querySelector("#comments")).not.toBeNull();
  const loginLink = await screen.findByRole("link", { name: "未登录，前往登录" });
  expect(loginLink).toHaveAttribute("href", "/login?return_to=%2Fblog%2Fpost-7%23comments");

  const floor = await screen.findByRole("button", { name: "回复 Alice (#1)" });
  await userEvent.click(floor);
  const editor1 = screen.getByRole("textbox", { name: "评论内容" });
  await userEvent.fill(editor1, "先写好回复草稿");
  expect(screen.getByRole("button", { name: "Submit" })).toBeDisabled();
  first.unmount();

  oauthSession.reset();
  signedIn = true;
  render(() => <Comment id={7} />);
  const editor2 = await screen.findByRole("textbox", { name: "评论内容" });
  expect(editor2).toHaveValue("先写好回复草稿");
  expect(await screen.findByText("(#1)")).toBeInTheDocument();
  await vi.waitFor(() => expect(screen.getByRole("button", { name: "Submit" })).toBeEnabled());
  expect(fetchMock).not.toHaveBeenCalledWith("/api/comment/browser/new", expect.anything());
});
