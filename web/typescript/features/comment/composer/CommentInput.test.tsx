import { fireEvent, render, screen } from "@solidjs/testing-library";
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
  expect(editor).toHaveAttribute("placeholder", "评论前请先登录");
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

test("renders reply bar, supports cancel, and posts reply_to_id", async () => {
  document.cookie = "csrftoken=test-csrf; path=/";
  const onCancelReply = vi.fn();
  const onPosted = vi.fn();
  const fetchMock = vi.spyOn(globalThis, "fetch").mockImplementation(async (url) => {
    if (url === "/api/comment/browser/captcha") {
      return Response.json({ mode: "none" });
    }
    if (url === "/api/comment/browser/new") {
      return Response.json({ id: 99 }, { status: 201 });
    }
    return Response.json({
      identity_id: 1,
      guest_id: "00000000-0000-0000-0000-000000000001",
      provider_key: "github",
      user_id: "42",
      name: "Alice",
      email: "alice@example.com",
      avatar: "",
    });
  });

  render(() => (
    <CommentInput
      defaultAvatarUrl={DEFAULT_AVATAR}
      postId={1}
      replyTarget={{
        id: 10,
        rootId: 5,
        floorLabel: "#1.1",
        guestName: "GSGFs7",
      }}
      onCancelReply={onCancelReply}
      onPosted={onPosted}
    />
  ));

  expect(screen.getByText("GSGFs7")).toBeInTheDocument();
  expect(screen.getByText("(#1.1)")).toBeInTheDocument();

  const editor = screen.getByRole("textbox", { name: "评论内容" });
  expect(editor).toHaveAttribute("placeholder", "写下你的回复……");

  fireEvent.click(screen.getByRole("button", { name: "取消回复" }));
  expect(onCancelReply).toHaveBeenCalledOnce();

  await vi.waitFor(() => expect(screen.getByRole("button", { name: "Submit" })).toBeEnabled());
  fireEvent.input(editor, { target: { value: "回你一条" } });
  fireEvent.submit(editor.closest("form")!);

  await vi.waitFor(() => expect(onPosted).toHaveBeenCalledWith(5));
  expect(fetchMock).toHaveBeenCalledWith(
    "/api/comment/browser/new",
    expect.objectContaining({
      body: JSON.stringify({ post_id: 1, content: "回你一条", reply_to_id: 10 }),
    }),
  );
  document.cookie = "csrftoken=; Max-Age=0; path=/";
});

test("rejects whitespace-only input, invalid postId, and preserves draft on submit error", async () => {
  document.cookie = "csrftoken=test-csrf; path=/";
  const onPosted = vi.fn();
  const fetchMock = vi.spyOn(globalThis, "fetch").mockImplementation(async (url) => {
    if (url === "/api/comment/browser/captcha") {
      return Response.json({ mode: "none" });
    }
    if (url === "/api/comment/browser/new") {
      return new Response(null, { status: 500 });
    }
    return Response.json({
      identity_id: 1,
      guest_id: "00000000-0000-0000-0000-000000000001",
      provider_key: "github",
      user_id: "42",
      name: "Alice",
      email: "alice@example.com",
      avatar: "",
    });
  });

  render(() => <CommentInput defaultAvatarUrl={DEFAULT_AVATAR} postId={1} onPosted={onPosted} />);
  const editor = screen.getByRole("textbox", { name: "评论内容" }) as HTMLTextAreaElement;
  await vi.waitFor(() => expect(screen.getByRole("button", { name: "Submit" })).toBeEnabled());

  fireEvent.input(editor, { target: { value: "   \n  " } });
  fireEvent.submit(editor.closest("form")!);

  expect(await screen.findByRole("alert")).toHaveTextContent("Enter a comment");
  expect(document.activeElement).toBe(editor);
  expect(fetchMock).not.toHaveBeenCalledWith("/api/comment/browser/new", expect.anything());

  fireEvent.input(editor, { target: { value: "保留草稿" } });
  fireEvent.submit(editor.closest("form")!);

  await vi.waitFor(() => expect(screen.getByRole("alert")).toHaveTextContent("Check if posted"));
  expect(editor.value).toBe("保留草稿");
  expect(onPosted).not.toHaveBeenCalled();

  document.cookie = "csrftoken=; Max-Age=0; path=/";
});

test("cancels reply on Escape only when editor is empty and rejects invalid postId", async () => {
  const onCancelReply = vi.fn();
  vi.spyOn(globalThis, "fetch").mockImplementation(async (url) => {
    if (url === "/api/comment/browser/captcha") {
      return Response.json({ mode: "none" });
    }
    return Response.json({
      identity_id: 1,
      guest_id: "00000000-0000-0000-0000-000000000001",
      provider_key: "github",
      user_id: "42",
      name: "Alice",
      email: "alice@example.com",
      avatar: "",
    });
  });

  render(() => (
    <CommentInput
      defaultAvatarUrl={DEFAULT_AVATAR}
      postId={0}
      replyTarget={{ id: 10, rootId: 5, floorLabel: "#1.1", guestName: "GSGFs7" }}
      onCancelReply={onCancelReply}
      onPosted={vi.fn()}
    />
  ));
  const editor = screen.getByRole("textbox", { name: "评论内容" }) as HTMLTextAreaElement;
  await vi.waitFor(() => expect(screen.getByRole("button", { name: "Submit" })).toBeEnabled());

  fireEvent.input(editor, { target: { value: "有内容" } });
  fireEvent.keyDown(editor, { key: "Escape" });
  expect(onCancelReply).not.toHaveBeenCalled();

  fireEvent.submit(editor.closest("form")!);
  expect(await screen.findByRole("alert")).toHaveTextContent("Reload to retry");

  fireEvent.input(editor, { target: { value: "   " } });
  fireEvent.keyDown(editor, { key: "Escape" });
  expect(onCancelReply).toHaveBeenCalledOnce();
});
