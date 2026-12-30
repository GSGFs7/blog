import { fireEvent, render, screen } from "@solidjs/testing-library";
import { afterEach, expect, test, vi } from "vitest";

import { oauthSession } from "@/features/auth/session";

import { CommentInput } from "./CommentInput";

const DEFAULT_AVATAR = "https://img.gsgfs.moe/default-avatar.png";

afterEach(() => {
  document.cookie = "csrftoken=; Max-Age=0; path=/";
  window.sessionStorage.clear();
  oauthSession.reset();
  vi.restoreAllMocks();
  window.history.replaceState(null, "", "/");
});

test("shows loading state then signed-out login link with #comments while keeping editor draftable", async () => {
  window.history.replaceState(null, "", "/blog/post-1?tab=comments");

  let resolveAuth!: (response: Response) => void;
  const fetchMock = vi.spyOn(globalThis, "fetch").mockImplementation((url) => {
    if (url === "/api/comment/browser/captcha") {
      return Promise.resolve(
        Response.json({
          mode: "pow",
          authenticated: false,
          allow_comments: true,
          allow_anonymous: false,
          turnstile_site_key: "",
        }),
      );
    }
    return new Promise<Response>((resolve) => {
      resolveAuth = resolve;
    });
  });

  render(() => <CommentInput defaultAvatarUrl={DEFAULT_AVATAR} postId={1} onPosted={vi.fn()} />);

  const editor = screen.getByRole("textbox", { name: "评论内容" });
  expect(editor).toHaveAttribute("placeholder", "留个评论？");
  expect(editor).not.toBeDisabled();

  const status = screen.getByRole("status");
  expect(status).toHaveTextContent("正在确认登录状态…");
  expect(status.closest("a")).toBeNull();
  expect(status.closest("[data-loading]")).not.toBeNull();

  resolveAuth(new Response(null, { status: 401 }));

  const loginLink = await screen.findByRole("link", { name: "未登录，前往登录" });
  expect(loginLink).toHaveAttribute(
    "href",
    "/login?return_to=%2Fblog%2Fpost-1%3Ftab%3Dcomments%23comments",
  );
  expect(loginLink).toHaveAttribute("hx-boost", "false");
  expect(loginLink).toHaveTextContent("未登录");
  expect(editor).not.toBeDisabled();
  expect(editor).toHaveAttribute("placeholder", "可先输入草稿，登录后发布……");
  expect(screen.getByRole("button", { name: "Submit" })).toBeDisabled();
  await vi.waitFor(() =>
    expect(fetchMock).toHaveBeenCalledWith(
      "/api/comment/browser/captcha",
      expect.objectContaining({ cache: "no-store" }),
    ),
  );
});

test("shows signed-in user identity and keeps editor enabled", async () => {
  vi.spyOn(globalThis, "fetch").mockImplementation(async (url) =>
    url === "/api/comment/browser/captcha"
      ? Response.json({
          mode: "none",
          authenticated: true,
          allow_comments: true,
          allow_anonymous: false,
          turnstile_site_key: "",
        })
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
      return Response.json({
        mode: "none",
        authenticated: true,
        allow_comments: true,
        allow_anonymous: false,
        turnstile_site_key: "",
      });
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
});

test("rejects whitespace-only input, invalid postId, and preserves draft on submit error", async () => {
  document.cookie = "csrftoken=test-csrf; path=/";
  const onPosted = vi.fn();
  const fetchMock = vi.spyOn(globalThis, "fetch").mockImplementation(async (url) => {
    if (url === "/api/comment/browser/captcha") {
      return Response.json({
        mode: "none",
        authenticated: true,
        allow_comments: true,
        allow_anonymous: false,
        turnstile_site_key: "",
      });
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
});

test("cancels reply on Escape only when editor is empty and rejects invalid postId", async () => {
  const onCancelReply = vi.fn();
  vi.spyOn(globalThis, "fetch").mockImplementation(async (url) => {
    if (url === "/api/comment/browser/captcha") {
      return Response.json({
        mode: "none",
        authenticated: true,
        allow_comments: true,
        allow_anonymous: false,
        turnstile_site_key: "",
      });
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

function mockCommentSession(mode: "pow" | "none", authenticated = true, allowComments = true) {
  document.cookie = "csrftoken=test-csrf; path=/";
  return vi
    .spyOn(globalThis, "fetch")
    .mockResolvedValueOnce(Response.json({ identity_id: 1, name: "Alice" }))
    .mockResolvedValueOnce(
      Response.json({
        mode,
        authenticated,
        allow_comments: allowComments,
        allow_anonymous: false,
      }),
    );
}

test.each(["pow", "none"] as const)(
  "shows closed comments without a bot check in %s mode",
  async (mode) => {
    mockCommentSession(mode, true, false);
    render(() => <CommentInput defaultAvatarUrl={DEFAULT_AVATAR} postId={1} onPosted={vi.fn()} />);

    expect(await screen.findByText("Comments closed")).toHaveAttribute("role", "status");
    expect(screen.queryByRole("checkbox")).not.toBeInTheDocument();
    const submit = screen.getByRole("button", { name: "Submit" });
    expect(submit).toBeDisabled();
    expect(submit.parentElement).toHaveAttribute("title", "Comments closed");
  },
);

test("disables further submissions when comments close during posting", async () => {
  mockCommentSession("none").mockResolvedValueOnce(
    Response.json({ code: "comments_disabled" }, { status: 403 }),
  );
  render(() => <CommentInput defaultAvatarUrl={DEFAULT_AVATAR} postId={1} onPosted={vi.fn()} />);
  const editor = screen.getByRole("textbox");
  const submit = screen.getByRole("button", { name: "Submit" });
  await vi.waitFor(() => expect(submit).toBeEnabled());
  fireEvent.input(editor, { target: { value: "保留草稿" } });
  fireEvent.submit(editor.closest("form")!);

  expect(await screen.findByText("Comments closed")).toHaveAttribute("role", "status");
  expect(submit).toBeDisabled();
  expect(editor).toHaveValue("保留草稿");
});

test.each(["config", "challenge", "submit"])(
  "refreshes expired login on %s and offers sign-in",
  async (stage) => {
    const fetchMock = mockCommentSession(stage === "submit" ? "none" : "pow", stage !== "config");
    if (stage !== "config") {
      fetchMock.mockResolvedValueOnce(
        Response.json({ code: "not_authenticated" }, { status: 401 }),
      );
    }
    fetchMock.mockResolvedValueOnce(new Response(null, { status: 401 }));
    render(() => <CommentInput defaultAvatarUrl={DEFAULT_AVATAR} postId={1} onPosted={vi.fn()} />);
    const editor = screen.getByRole("textbox");
    if (stage === "challenge") {
      fireEvent.click(await screen.findByRole("checkbox"));
    } else if (stage === "submit") {
      await vi.waitFor(() => expect(screen.getByRole("button", { name: "Submit" })).toBeEnabled());
      fireEvent.input(editor, { target: { value: "保留草稿" } });
      fireEvent.submit(editor.closest("form")!);
    }

    expect(await screen.findByRole("link", { name: "未登录，前往登录" })).toBeInTheDocument();
    expect(fetchMock.mock.calls.filter(([url]) => url === "/api/auth/oauth/me")).toHaveLength(2);
    expect(oauthSession.current).toBeNull();
    expect(screen.queryByRole("checkbox")).not.toBeInTheDocument();
    expect(editor).not.toBeDisabled();
    expect(screen.getByRole("button", { name: "Submit" })).toBeDisabled();
    if (stage === "submit") expect(editor).toHaveValue("保留草稿");
  },
);

test("reloads verification checkbox without losing draft when server requires captcha on submit", async () => {
  mockCommentSession("none")
    .mockResolvedValueOnce(Response.json({ code: "captcha_required" }, { status: 400 }))
    .mockResolvedValueOnce(
      Response.json({
        mode: "pow",
        authenticated: true,
        allow_comments: true,
        allow_anonymous: false,
      }),
    );

  render(() => <CommentInput defaultAvatarUrl={DEFAULT_AVATAR} postId={1} onPosted={vi.fn()} />);
  const editor = screen.getByRole("textbox");
  const submit = screen.getByRole("button", { name: "Submit" });
  await vi.waitFor(() => expect(submit).toBeEnabled());

  fireEvent.input(editor, { target: { value: "保留草稿" } });
  fireEvent.submit(editor.closest("form")!);

  expect(await screen.findByRole("checkbox")).not.toBeChecked();
  expect(screen.getByRole("alert")).toHaveTextContent("Verify first");
  expect(editor).toHaveValue("保留草稿");
});

test("restores signed-in composer after same-identity refresh confirms session", async () => {
  mockCommentSession("none")
    .mockResolvedValueOnce(Response.json({ code: "not_authenticated" }, { status: 401 }))
    .mockResolvedValueOnce(Response.json({ identity_id: 1, name: "Alice" }))
    .mockResolvedValueOnce(
      Response.json({
        mode: "none",
        authenticated: true,
        allow_comments: true,
        allow_anonymous: false,
      }),
    );

  render(() => <CommentInput defaultAvatarUrl={DEFAULT_AVATAR} postId={1} onPosted={vi.fn()} />);
  const editor = screen.getByRole("textbox");
  const submit = screen.getByRole("button", { name: "Submit" });
  await vi.waitFor(() => expect(submit).toBeEnabled());

  fireEvent.input(editor, { target: { value: "保留草稿" } });
  fireEvent.submit(editor.closest("form")!);

  await vi.waitFor(() => expect(submit).toBeEnabled());
  expect(screen.queryByRole("link")).not.toBeInTheDocument();
  expect(editor).not.toBeDisabled();
  expect(editor).toHaveValue("保留草稿");
});

test("restores signed-in composer on visibility refresh after failed auth refresh", async () => {
  const fetchMock = mockCommentSession("none", false)
    .mockResolvedValueOnce(new Response(null, { status: 500 }))
    .mockResolvedValueOnce(Response.json({ identity_id: 1, name: "Alice" }))
    .mockResolvedValueOnce(
      Response.json({
        mode: "none",
        authenticated: true,
        allow_comments: true,
        allow_anonymous: false,
      }),
    );

  render(() => <CommentInput defaultAvatarUrl={DEFAULT_AVATAR} postId={1} onPosted={vi.fn()} />);
  expect(await screen.findByRole("link", { name: "未登录，前往登录" })).toBeInTheDocument();
  expect(fetchMock.mock.calls.filter(([url]) => url === "/api/auth/oauth/me")).toHaveLength(2);

  Object.defineProperty(document, "visibilityState", {
    configurable: true,
    value: "visible",
  });
  document.dispatchEvent(new Event("visibilitychange"));

  await vi.waitFor(() => expect(screen.getByRole("button", { name: "Submit" })).toBeEnabled());
  expect(screen.queryByRole("link")).not.toBeInTheDocument();
  expect(screen.getByRole("textbox")).not.toBeDisabled();
});

test("defers captcha prefetch until prefetch prop is true or editor is focused", async () => {
  const fetchMock = vi.spyOn(globalThis, "fetch").mockImplementation(async (url) => {
    if (url === "/api/comment/browser/captcha") {
      return Response.json({
        mode: "none",
        authenticated: false,
        allow_comments: false,
        allow_anonymous: false,
        turnstile_site_key: "",
      });
    }
    return new Response(null, { status: 401 });
  });

  render(() => (
    <CommentInput
      defaultAvatarUrl={DEFAULT_AVATAR}
      postId={3}
      prefetch={false}
      onPosted={vi.fn()}
    />
  ));

  await screen.findByRole("link", { name: "未登录，前往登录" });
  expect(fetchMock).not.toHaveBeenCalledWith("/api/comment/browser/captcha", expect.anything());

  const editor = screen.getByRole("textbox", { name: "评论内容" });
  fireEvent.focus(editor);

  expect(await screen.findByText("Comments closed")).toHaveAttribute("role", "status");
  expect(
    fetchMock.mock.calls.filter(([url]) => url === "/api/comment/browser/captcha"),
  ).toHaveLength(1);
});

test("persists unauthenticated draft across remount without auto-posting and clears after 201", async () => {
  document.cookie = "csrftoken=test-csrf; path=/";
  let signedIn = false;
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
    if (url === "/api/comment/browser/new") {
      return Response.json({ id: 42 }, { status: 201 });
    }
    throw new Error(`Unexpected request ${String(url)}`);
  });

  const first = render(() => (
    <CommentInput defaultAvatarUrl={DEFAULT_AVATAR} postId={9} onPosted={vi.fn()} />
  ));
  await screen.findByRole("link", { name: "未登录，前往登录" });
  const editor1 = screen.getByRole("textbox", { name: "评论内容" });
  fireEvent.input(editor1, { target: { value: "回跳后保留的草稿" } });
  expect(window.sessionStorage.getItem("comment-draft-v1:9")).toContain("回跳后保留的草稿");
  first.unmount();

  oauthSession.reset();
  signedIn = true;
  const onPosted = vi.fn();
  render(() => <CommentInput defaultAvatarUrl={DEFAULT_AVATAR} postId={9} onPosted={onPosted} />);

  const editor2 = screen.getByRole("textbox", { name: "评论内容" });
  expect(editor2).toHaveValue("回跳后保留的草稿");
  await vi.waitFor(() => expect(screen.getByRole("button", { name: "Submit" })).toBeEnabled());
  expect(fetchMock).not.toHaveBeenCalledWith("/api/comment/browser/new", expect.anything());

  fireEvent.submit(editor2.closest("form")!);
  await vi.waitFor(() => expect(onPosted).toHaveBeenCalledOnce());
  expect(editor2).toHaveValue("");
  expect(window.sessionStorage.getItem("comment-draft-v1:9")).toBeNull();
});

test("shows retry button on unauthenticated 429 captcha error without losing draft", async () => {
  const fetchMock = vi
    .spyOn(globalThis, "fetch")
    .mockResolvedValueOnce(new Response(null, { status: 401 }))
    .mockResolvedValueOnce(Response.json({ code: "rate_limited" }, { status: 429 }))
    .mockResolvedValueOnce(
      Response.json({
        mode: "pow",
        authenticated: false,
        allow_comments: true,
        allow_anonymous: false,
        turnstile_site_key: "",
      }),
    );

  render(() => <CommentInput defaultAvatarUrl={DEFAULT_AVATAR} postId={11} onPosted={vi.fn()} />);
  const editor = screen.getByRole("textbox", { name: "评论内容" });
  fireEvent.input(editor, { target: { value: "草稿不能丢" } });

  const retry = await screen.findByRole("button", { name: "Try again soon" });
  fireEvent.click(retry);

  await vi.waitFor(() =>
    expect(screen.queryByRole("button", { name: "Try again soon" })).toBeNull(),
  );
  expect(editor).toHaveValue("草稿不能丢");
  expect(
    fetchMock.mock.calls.filter(([url]) => url === "/api/comment/browser/captcha"),
  ).toHaveLength(2);
});
