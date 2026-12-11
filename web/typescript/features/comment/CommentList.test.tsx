import { fireEvent, render, screen } from "@solidjs/testing-library";
import { flush } from "solid-js";
import { expect, test } from "vitest";

import { CommentList } from "./CommentList";

test("renders image when avatar exists and fallback initial when avatar is empty", () => {
  const comments = [
    {
      id: 1,
      content: "<p>With avatar</p>",
      post_id: 7,
      guest_id: "00000000-0000-0000-0000-000000000001",
      guest_name: "Alice",
      created_at: "2026-11-27T00:00:00Z",
      updated_at: "2026-11-27T00:00:00Z",
      avatar: "https://img.gsgfs.moe/avatars/aa/bb/aabb.webp",
    },
    {
      id: 2,
      content: "<p>Without avatar</p>",
      post_id: 7,
      guest_id: "00000000-0000-0000-0000-000000000002",
      guest_name: "bob",
      created_at: "2026-11-27T00:00:00Z",
      updated_at: "2026-11-27T00:00:00Z",
      avatar: "",
    },
    {
      id: 3,
      content: "<p>Whitespace avatar</p>",
      post_id: 7,
      guest_id: "00000000-0000-0000-0000-000000000003",
      guest_name: "   ",
      created_at: "2026-11-27T00:00:00Z",
      updated_at: "2026-11-27T00:00:00Z",
      avatar: "   ",
    },
  ];

  render(() => <CommentList comments={comments} />);

  const avatarImg = screen.getByAltText("Alice's avatar");
  expect(avatarImg).toHaveAttribute("src", "https://img.gsgfs.moe/avatars/aa/bb/aabb.webp");

  expect(screen.getAllByRole("img")).toHaveLength(1);
  expect(screen.queryByAltText("bob's avatar")).not.toBeInTheDocument();
  expect(screen.getByText("B")).toBeInTheDocument();
  expect(screen.getByText("?")).toBeInTheDocument();

  fireEvent.error(avatarImg);
  flush();

  expect(screen.queryByAltText("Alice's avatar")).not.toBeInTheDocument();
  expect(screen.getByText("A")).toBeInTheDocument();
});

test("merges consecutive comments from the same guest under one avatar", () => {
  const comments = [
    {
      id: 1,
      content: "<p>First</p>",
      post_id: 7,
      guest_id: "00000000-0000-0000-0000-000000000001",
      guest_name: "Alice",
      created_at: "2026-11-27T00:00:00Z",
      updated_at: "2026-11-27T00:00:00Z",
      avatar: "https://img.gsgfs.moe/avatars/alice.webp",
    },
    {
      id: 2,
      content: "<p>Second</p>",
      post_id: 7,
      guest_id: "00000000-0000-0000-0000-000000000001",
      guest_name: "Alice",
      created_at: "2026-11-27T00:05:00Z",
      updated_at: "2026-11-27T00:05:00Z",
      avatar: "https://img.gsgfs.moe/avatars/alice.webp",
    },
    {
      id: 3,
      content: "<p>Third</p>",
      post_id: 7,
      guest_id: "00000000-0000-0000-0000-000000000002",
      guest_name: "Bob",
      created_at: "2026-11-27T00:10:00Z",
      updated_at: "2026-11-27T00:10:00Z",
      avatar: "https://img.gsgfs.moe/avatars/bob.webp",
    },
  ];

  render(() => <CommentList comments={comments} />);

  expect(screen.getByText("First")).toBeInTheDocument();
  expect(screen.getAllByAltText("Alice's avatar")).toHaveLength(1);
  expect(screen.getAllByAltText("Bob's avatar")).toHaveLength(1);
  expect(screen.getByText("#1")).toBeInTheDocument();
  expect(screen.getByText("#2")).toBeInTheDocument();
  expect(screen.getByText("#3")).toBeInTheDocument();
});
