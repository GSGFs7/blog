import { fireEvent, render, screen } from "@solidjs/testing-library";
import { flush } from "solid-js";
import { expect, test, vi } from "vitest";

import { CommentList } from "./CommentList";

test("renders nothing when there are no comments", () => {
  const { container } = render(() => <CommentList comments={[]} />);
  expect(container).toBeEmptyDOMElement();
});

test("renders image when avatar exists and fallback initial when avatar is empty", () => {
  const longName = "Bob with a very long username";
  const comments = [
    {
      id: 1,
      content: "<p>With avatar</p>",
      post_id: 7,
      author_key: "0123456789abcdef",
      guest_name: "Alice",
      is_anonymous: false,
      created_at: "2026-11-27T00:00:00Z",
      updated_at: "2026-11-27T00:00:00Z",
      avatar: "https://img.gsgfs.moe/avatars/aa/bb/aabb.webp",
    },
    {
      id: 2,
      content: "<p>Without avatar</p>",
      post_id: 7,
      author_key: "fedcba9876543210",
      guest_name: longName,
      is_anonymous: false,
      created_at: "2026-11-27T00:00:00Z",
      updated_at: "2026-11-27T00:00:00Z",
      avatar: "",
    },
    {
      id: 3,
      content: "<p>Whitespace avatar</p>",
      post_id: 7,
      author_key: "abcdef0123456789",
      guest_name: "   ",
      is_anonymous: false,
      created_at: "2026-11-27T00:00:00Z",
      updated_at: "2026-11-27T00:00:00Z",
      avatar: "   ",
    },
  ];

  render(() => <CommentList comments={comments} />);

  const avatarImg = screen.getByAltText("Alice's avatar");
  expect(avatarImg).toHaveAttribute("src", "https://img.gsgfs.moe/avatars/aa/bb/aabb.webp");

  expect(screen.getAllByRole("img")).toHaveLength(1);
  expect(screen.queryByAltText(`${longName}'s avatar`)).not.toBeInTheDocument();
  expect(screen.getByText(longName)).toHaveAttribute("title", longName);
  expect(screen.getByText("B")).toBeInTheDocument();
  expect(screen.getByText("?")).toBeInTheDocument();

  fireEvent.error(avatarImg);
  flush();

  expect(screen.queryByAltText("Alice's avatar")).not.toBeInTheDocument();
  expect(screen.getByText("A")).toBeInTheDocument();
});

test("merges consecutive comments from the same author key and never merges anonymous comments", () => {
  const comments = [
    {
      id: 1,
      content: "<p>First</p>",
      post_id: 7,
      author_key: "0123456789abcdef",
      guest_name: "Alice",
      is_anonymous: false,
      created_at: "2026-11-27T00:00:00Z",
      updated_at: "2026-11-27T00:00:00Z",
      avatar: "https://img.gsgfs.moe/avatars/alice.webp",
    },
    {
      id: 2,
      content: "<p>Second</p>",
      post_id: 7,
      author_key: "0123456789abcdef",
      guest_name: "Alice",
      is_anonymous: false,
      created_at: "2026-11-27T00:05:00Z",
      updated_at: "2026-11-27T00:05:00Z",
      avatar: "https://img.gsgfs.moe/avatars/alice.webp",
    },
    {
      id: 3,
      content: "<p>Third</p>",
      post_id: 7,
      author_key: "fedcba9876543210",
      guest_name: "Bob",
      is_anonymous: false,
      created_at: "2026-11-27T00:10:00Z",
      updated_at: "2026-11-27T00:10:00Z",
      avatar: "https://img.gsgfs.moe/avatars/bob.webp",
    },
    {
      id: 4,
      content: "<p>Anon 1</p>",
      post_id: 7,
      author_key: null,
      guest_name: "",
      is_anonymous: true,
      created_at: "2026-11-27T00:15:00Z",
      updated_at: "2026-11-27T00:15:00Z",
      avatar: "",
    },
    {
      id: 5,
      content: "<p>Anon 2</p>",
      post_id: 7,
      author_key: null,
      guest_name: "",
      is_anonymous: true,
      created_at: "2026-11-27T00:20:00Z",
      updated_at: "2026-11-27T00:20:00Z",
      avatar: "",
    },
  ];

  const { container } = render(() => <CommentList comments={comments} />);

  expect(screen.getByText("First")).toBeInTheDocument();
  expect(screen.getAllByAltText("Alice's avatar")).toHaveLength(1);
  expect(screen.getAllByAltText("Bob's avatar")).toHaveLength(1);
  expect(container.querySelectorAll(".comment-list__group")).toHaveLength(4);
  expect(screen.getByText("#1")).toBeInTheDocument();
  expect(screen.getByText("#2")).toBeInTheDocument();
  expect(screen.getByText("#3")).toBeInTheDocument();
  expect(screen.getByText("#4")).toBeInTheDocument();
  expect(screen.getByText("#5")).toBeInTheDocument();
});

test("interrupts author grouping when a root comment has replies and supports #N.M reply selection", () => {
  const onReply = vi.fn();
  const comments = [
    {
      id: 1,
      content: "<p>你好</p>",
      post_id: 7,
      root_id: null,
      reply_to_id: null,
      reply_to_name: null,
      author_key: "alice-key",
      guest_name: "GSGFs7",
      is_anonymous: false,
      created_at: "2026-12-24T12:05:00Z",
      updated_at: "2026-12-24T12:05:00Z",
      avatar: "https://img.gsgfs.moe/avatars/alice.webp",
    },
    {
      id: 2,
      content: "<p>你也好呀！</p>",
      post_id: 7,
      root_id: 1,
      reply_to_id: 1,
      reply_to_name: "GSGFs7",
      author_key: "bob-key",
      guest_name: "GSGFs8",
      is_anonymous: false,
      created_at: "2026-12-24T12:06:00Z",
      updated_at: "2026-12-24T12:06:00Z",
      avatar: "https://img.gsgfs.moe/avatars/bob.webp",
    },
    {
      id: 3,
      content: "<p>回复子评论</p>",
      post_id: 7,
      root_id: 1,
      reply_to_id: 2,
      reply_to_name: "GSGFs8",
      author_key: "alice-key",
      guest_name: "GSGFs7",
      is_anonymous: false,
      created_at: "2026-12-24T12:06:30Z",
      updated_at: "2026-12-24T12:06:30Z",
      avatar: "https://img.gsgfs.moe/avatars/alice.webp",
    },
    {
      id: 4,
      content: "<p>生命、宇宙…</p>",
      post_id: 7,
      root_id: null,
      reply_to_id: null,
      reply_to_name: null,
      author_key: "alice-key",
      guest_name: "GSGFs7",
      is_anonymous: false,
      created_at: "2026-12-24T12:07:00Z",
      updated_at: "2026-12-24T12:07:00Z",
      avatar: "https://img.gsgfs.moe/avatars/alice.webp",
    },
    {
      id: 5,
      content: "<p>再加一个观点</p>",
      post_id: 7,
      root_id: null,
      reply_to_id: null,
      reply_to_name: null,
      author_key: "alice-key",
      guest_name: "GSGFs7",
      is_anonymous: false,
      created_at: "2026-12-24T12:08:00Z",
      updated_at: "2026-12-24T12:08:00Z",
      avatar: "https://img.gsgfs.moe/avatars/alice.webp",
    },
  ];

  const { container } = render(() => (
    <CommentList comments={comments} activeReplyId={2} onReply={onReply} />
  ));

  expect(container.querySelectorAll(".comment-list__thread")).toHaveLength(2);
  expect(
    container.querySelectorAll(".comment-list__group:not(.comment-list__group--reply)"),
  ).toHaveLength(2);
  expect(screen.getByRole("button", { name: "回复 GSGFs7 (#1)" })).toHaveTextContent("#1");
  expect(screen.getByRole("button", { name: "回复 GSGFs8 (#1.1)" })).toHaveTextContent("#1.1");
  expect(screen.getByRole("button", { name: "回复 GSGFs7 (#1.2)" })).toHaveTextContent("#1.2");
  expect(screen.getByRole("button", { name: "回复 GSGFs7 (#2)" })).toHaveTextContent("#2");
  expect(screen.getByRole("button", { name: "回复 GSGFs7 (#3)" })).toHaveTextContent("#3");

  expect(screen.queryByText("reply @GSGFs7")).not.toBeInTheDocument();
  expect(screen.getByText("reply @GSGFs8")).toBeInTheDocument();

  const replyBtn = screen.getByRole("button", { name: "回复 GSGFs8 (#1.1)" });
  expect(replyBtn).toHaveAttribute("aria-pressed", "true");

  fireEvent.click(replyBtn);
  expect(onReply).toHaveBeenCalledWith({
    id: 2,
    rootId: 1,
    floorLabel: "#1.1",
    guestName: "GSGFs8",
  });
});

test("collapses replies beyond 3 and expands on click", () => {
  const comments = [
    {
      id: 1,
      content: "<p>Root</p>",
      post_id: 7,
      root_id: null,
      reply_to_id: null,
      reply_to_name: null,
      author_key: "root-key",
      guest_name: "Root",
      is_anonymous: false,
      created_at: "2026-12-24T12:00:00Z",
      updated_at: "2026-12-24T12:00:00Z",
      avatar: "",
    },
    ...[1, 2, 3, 4, 5].map((index) => ({
      id: index + 1,
      content: `<p>Reply ${index}</p>`,
      post_id: 7,
      root_id: 1,
      reply_to_id: 1,
      reply_to_name: "Root",
      author_key: `key-${index}`,
      guest_name: `User${index}`,
      is_anonymous: false,
      created_at: `2026-12-24T12:0${index}:00Z`,
      updated_at: `2026-12-24T12:0${index}:00Z`,
      avatar: "",
    })),
  ];

  render(() => <CommentList comments={comments} />);

  expect(screen.getByText("Reply 1")).toBeInTheDocument();
  expect(screen.getByText("Reply 3")).toBeInTheDocument();
  expect(screen.queryByText("Reply 4")).not.toBeInTheDocument();

  const toggle = screen.getByRole("button", { name: "展开其余 2 条回复" });
  expect(toggle).toHaveAttribute("aria-expanded", "false");

  fireEvent.click(toggle);
  flush();

  expect(screen.getByText("Reply 4")).toBeInTheDocument();
  expect(screen.getByText("Reply 5")).toBeInTheDocument();
  expect(screen.getByRole("button", { name: "收起回复" })).toHaveAttribute("aria-expanded", "true");
});

test("renders deleted root comment as tombstone while keeping replies interactive", () => {
  const onReply = vi.fn();
  const comments = [
    {
      id: 1,
      content: "",
      post_id: 7,
      root_id: null,
      reply_to_id: null,
      reply_to_name: null,
      author_key: null,
      guest_name: "",
      is_anonymous: true,
      is_deleted: true,
      created_at: "2026-12-24T12:00:00Z",
      updated_at: "2026-12-24T12:00:00Z",
      avatar: "",
    },
    {
      id: 2,
      content: "<p>Still here</p>",
      post_id: 7,
      root_id: 1,
      reply_to_id: null,
      reply_to_name: null,
      author_key: "reply-key",
      guest_name: "Alice",
      is_anonymous: false,
      is_deleted: false,
      created_at: "2026-12-24T12:01:00Z",
      updated_at: "2026-12-24T12:01:00Z",
      avatar: "",
    },
  ];

  render(() => <CommentList comments={comments} onReply={onReply} />);

  expect(screen.getByText("已删除")).toBeInTheDocument();
  expect(screen.getByText("该评论已删除")).toBeInTheDocument();
  expect(screen.getByText("Still here")).toBeInTheDocument();

  const rootBtn = screen.getByRole("button", { name: "回复 已删除评论 (#1)" });
  fireEvent.click(rootBtn);
  expect(onReply).toHaveBeenCalledWith({
    id: 1,
    rootId: 1,
    floorLabel: "#1",
    guestName: "已删除评论",
  });

  const replyBtn = screen.getByRole("button", { name: "回复 Alice (#1.1)" });
  fireEvent.click(replyBtn);
  expect(onReply).toHaveBeenCalledWith({
    id: 2,
    rootId: 1,
    floorLabel: "#1.1",
    guestName: "Alice",
  });
});

test("falls back to 匿名用户 when a sub-reply targets an unnamed anonymous reply", () => {
  const comments = [
    {
      id: 1,
      content: "<p>Root</p>",
      post_id: 7,
      root_id: null,
      reply_to_id: null,
      reply_to_name: null,
      author_key: "root-key",
      guest_name: "Root",
      is_anonymous: false,
      created_at: "2026-12-24T12:00:00Z",
      updated_at: "2026-12-24T12:00:00Z",
      avatar: "",
    },
    {
      id: 2,
      content: "<p>Anonymous reply</p>",
      post_id: 7,
      root_id: 1,
      reply_to_id: 1,
      reply_to_name: "Root",
      author_key: null,
      guest_name: "",
      is_anonymous: true,
      created_at: "2026-12-24T12:01:00Z",
      updated_at: "2026-12-24T12:01:00Z",
      avatar: "",
    },
    {
      id: 3,
      content: "<p>Reply to anonymous</p>",
      post_id: 7,
      root_id: 1,
      reply_to_id: 2,
      reply_to_name: null,
      author_key: "alice-key",
      guest_name: "Alice",
      is_anonymous: false,
      created_at: "2026-12-24T12:02:00Z",
      updated_at: "2026-12-24T12:02:00Z",
      avatar: "",
    },
  ];

  render(() => <CommentList comments={comments} />);

  expect(screen.getByText("reply @匿名用户")).toBeInTheDocument();
  expect(screen.getByText("reply @匿名用户").parentElement).toHaveTextContent("#1.1");
});
