import { expect, test } from "vitest";

import type { CommentListItem } from "../types";
import { buildThreads, formatCommentTime, groupConsecutiveEntries } from "./threads";

function makeComment(overrides: Partial<CommentListItem> & { id: number }): CommentListItem {
  return {
    content: `<p>Comment ${overrides.id}</p>`,
    post_id: 7,
    root_id: null,
    reply_to_id: null,
    reply_to_name: null,
    author_key: "alice",
    guest_name: "Alice",
    is_anonymous: false,
    is_deleted: false,
    created_at: "2026-12-24T12:00:00Z",
    updated_at: "2026-12-24T12:00:00Z",
    avatar: "https://img.gsgfs.moe/avatars/alice.webp",
    ...overrides,
  };
}

test("formatCommentTime returns empty string for invalid timestamps", () => {
  expect(formatCommentTime("not-a-date")).toBe("");
  expect(formatCommentTime("2026-12-24T12:05:00Z")).toMatch(/^\d{4}-\d{2}-\d{2} \d{2}:\d{2}$/);
});

test("buildThreads ignores orphan replies and merges consecutive roots when the second has replies", () => {
  const threads = buildThreads([
    makeComment({ id: 1 }),
    makeComment({ id: 2 }),
    makeComment({
      id: 3,
      root_id: 2,
      reply_to_id: 2,
      reply_to_name: "Alice",
      author_key: "bob",
      guest_name: "Bob",
      avatar: "",
    }),
    makeComment({
      id: 4,
      root_id: 2,
      reply_to_id: 3,
      reply_to_name: "Bob",
      author_key: "bob",
      guest_name: "Bob",
      avatar: "",
    }),
    makeComment({
      id: 5,
      root_id: 999,
      reply_to_id: 999,
      reply_to_name: "Ghost",
    }),
  ]);

  expect(threads).toHaveLength(1);
  expect(threads[0].rootId).toBe(2);
  expect(threads[0].group.entries.map((entry) => entry.floorLabel)).toEqual(["#1", "#2"]);
  expect(threads[0].replies.map((reply) => [reply.floorLabel, reply.replyToFloorLabel])).toEqual([
    ["#2.1", null],
    ["#2.2", "#2.1"],
  ]);

  const replyGroups = groupConsecutiveEntries(threads[0].replies);
  expect(replyGroups).toHaveLength(1);
  expect(replyGroups[0].entries).toHaveLength(2);
});

test("uses an anonymous label for roots and replies after guest deletion", () => {
  const anonymous = { guest_name: "", author_key: null, is_anonymous: true, avatar: "" };
  const [thread] = buildThreads([
    makeComment({ id: 1, ...anonymous }),
    makeComment({ id: 2, root_id: 1, ...anonymous }),
  ]);
  expect(thread.group.guestName).toBe("匿名用户");
  expect(groupConsecutiveEntries(thread.replies)[0].guestName).toBe("匿名用户");
});
