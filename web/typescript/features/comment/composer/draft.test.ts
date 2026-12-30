import { afterEach, expect, test } from "vitest";

import {
  clearCommentDraft,
  readCommentDraft,
  saveDraftContent,
  saveDraftReplyTarget,
  writeCommentDraft,
} from "./draft";

afterEach(() => {
  window.sessionStorage.clear();
});

test("persists content and replyTarget per postId and removes key when both are cleared", () => {
  const target = { id: 10, rootId: 5, floorLabel: "#1.1", guestName: "Alice" };

  saveDraftReplyTarget(7, target);
  expect(readCommentDraft(7)).toEqual({ content: "", replyTarget: target });

  saveDraftContent(7, "未登录草稿");
  expect(readCommentDraft(7)).toEqual({ content: "未登录草稿", replyTarget: target });

  saveDraftContent(8, "另一篇文章");
  expect(readCommentDraft(8)).toEqual({ content: "另一篇文章", replyTarget: null });

  saveDraftReplyTarget(7, null);
  expect(readCommentDraft(7)).toEqual({ content: "未登录草稿", replyTarget: null });

  saveDraftContent(7, "");
  expect(readCommentDraft(7)).toBeNull();
  expect(window.sessionStorage.getItem("comment-draft-v1:7")).toBeNull();
  expect(readCommentDraft(8)).toEqual({ content: "另一篇文章", replyTarget: null });

  clearCommentDraft(8);
  expect(readCommentDraft(8)).toBeNull();
});

test("ignores invalid post ids and malformed storage payloads", () => {
  writeCommentDraft(0, { content: "ignored", replyTarget: null });
  expect(readCommentDraft(0)).toBeNull();

  window.sessionStorage.setItem("comment-draft-v1:7", "{invalid json");
  expect(readCommentDraft(7)).toBeNull();

  window.sessionStorage.setItem(
    "comment-draft-v1:7",
    JSON.stringify({ content: "正文", replyTarget: { id: 0, rootId: 1 } }),
  );
  expect(readCommentDraft(7)).toEqual({ content: "正文", replyTarget: null });

  window.sessionStorage.setItem(
    "comment-draft-v1:7",
    JSON.stringify({ content: "", replyTarget: null }),
  );
  expect(readCommentDraft(7)).toBeNull();
});
