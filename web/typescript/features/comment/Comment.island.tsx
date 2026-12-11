import { createMemo, Loading, onCleanup, refresh } from "solid-js";

import { CommentInput } from "./CommentInput";
import { CommentList } from "./CommentList";
import type { CommentListResponse } from "./schema";

export function Comment(props: Readonly<{ id?: unknown; defaultAvatarUrl?: unknown }>) {
  const postId = () => Number(props.id);
  const defaultAvatarUrl = () =>
    typeof props.defaultAvatarUrl === "string" ? props.defaultAvatarUrl : "";

  const comments = createMemo(async () => {
    const controller = new AbortController();
    onCleanup(() => controller.abort());

    try {
      const response = await fetch(`/api/comment/post/${postId()}/all`, {
        signal: controller.signal,
      });
      if (!response.ok) {
        console.error("[Comment]: fetch error", response.status);
        return [];
      }

      const data: CommentListResponse = await response.json();
      return data.comments;
    } catch (error) {
      if (!controller.signal.aborted) {
        console.error("[Comment]: fetch error", error);
      }
      return [];
    }
  });

  return (
    <div class="mx-auto max-w-5xl">
      <div class="relative my-12 rounded-2xl border border-t border-gray-700">
        <span class="absolute top-0 left-[1%] flex -translate-y-4/7 items-baseline gap-2 text-2xl">
          <span>Comment</span>
          <Loading fallback={null}>
            <span aria-hidden="true" class="text-fg-muted">
              ·
            </span>
            <span>{comments().length}</span>
          </Loading>
        </span>
      </div>

      <Loading fallback={null}>
        <CommentList comments={comments()} />
      </Loading>

      <CommentInput
        defaultAvatarUrl={defaultAvatarUrl()}
        postId={postId()}
        onPosted={() => refresh(comments)}
      />
    </div>
  );
}

export default Comment;
