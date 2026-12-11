import { render, screen } from "@solidjs/testing-library";
import { afterEach, expect, test, vi } from "vitest";

import { oauthSession } from "@/features/auth/session";

import { CommentInput } from "./CommentInput";

const DEFAULT_AVATAR = "https://img.gsgfs.moe/default-avatar.png";

afterEach(() => {
  oauthSession.reset();
  vi.restoreAllMocks();
  window.history.replaceState(null, "", "/");
});

test("shows loading state then signed-out login link and disables editor", async () => {
  window.history.replaceState(null, "", "/blog/post-1?tab=comments");

  let resolveFetch!: (response: Response) => void;
  vi.spyOn(globalThis, "fetch").mockImplementation(
    () =>
      new Promise<Response>((resolve) => {
        resolveFetch = resolve;
      }),
  );

  render(() => <CommentInput defaultAvatarUrl={DEFAULT_AVATAR} postId={1} onPosted={vi.fn()} />);

  const editor = screen.getByRole("textbox", { name: "评论内容" });
  expect(editor).toHaveAttribute("placeholder", "留个评论？");
  expect(editor).not.toBeDisabled();

  const status = screen.getByRole("status");
  expect(status).toHaveTextContent("正在确认登录状态…");
  expect(status.closest("a")).toBeNull();
  expect(status.closest("[data-loading]")).not.toBeNull();

  resolveFetch(new Response(null, { status: 401 }));

  const loginLink = await screen.findByRole("link", { name: "未登录，前往登录" });
  expect(loginLink).toHaveAttribute("href", "/login?return_to=%2Fblog%2Fpost-1%3Ftab%3Dcomments");
  expect(loginLink).toHaveAttribute("hx-boost", "false");
  expect(loginLink).toHaveTextContent("未登录");
  expect(editor).toBeDisabled();
  expect(editor).toHaveAttribute("placeholder", "发表评论前请先登录");
  expect(screen.getByRole("button", { name: "Submit" })).toBeDisabled();
});

test("shows signed-in user identity and keeps editor enabled", async () => {
  vi.spyOn(globalThis, "fetch").mockImplementation(async (url) =>
    url === "/api/comment/browser/captcha"
      ? Response.json({ mode: "none" })
      : Response.json({
          identity_id: 1,
          guest_id: "00000000-0000-0000-0000-000000000001",
          provider_key: "github",
          user_id: "42",
          name: "Alice",
          email: "alice@example.com",
          avatar: "https://img.gsgfs.moe/avatars/alice.webp",
        }),
  );

  render(() => <CommentInput defaultAvatarUrl={DEFAULT_AVATAR} postId={1} onPosted={vi.fn()} />);

  const avatarImg = await screen.findByAltText("Alice's avatar");
  expect(avatarImg).toHaveAttribute("src", "https://img.gsgfs.moe/avatars/alice.webp");
  expect(avatarImg).toHaveAttribute("decoding", "async");
  expect(screen.getByText("Alice")).toBeInTheDocument();
  expect(screen.queryByRole("link")).not.toBeInTheDocument();

  const editor = screen.getByRole("textbox", { name: "评论内容" });
  expect(editor).not.toBeDisabled();
  expect(editor).toHaveAttribute("placeholder", "留个评论？");
  await vi.waitFor(() => expect(screen.getByRole("button", { name: "Submit" })).toBeEnabled());
  expect(screen.queryByRole("checkbox")).not.toBeInTheDocument();
});
