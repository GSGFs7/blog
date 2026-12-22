import { Show } from "@solidjs/web";
import { createMemo, For } from "solid-js";

import { CommentAvatar } from "./CommentAvatar";
import type { CommentListItem } from "./schema";

import "./comment-list.css";

interface CommentEntry {
  comment: CommentListItem;
  floor: number;
}

interface CommentGroup {
  authorKey: string | null;
  guestName: string;
  avatar: string;
  entries: CommentEntry[];
}

function formatCommentTime(iso: string): string {
  const date = new Date(iso);
  if (Number.isNaN(date.getTime())) {
    return "";
  }

  const pad = (n: number) => String(n).padStart(2, "0");
  return `${date.getFullYear()}-${pad(date.getMonth() + 1)}-${pad(date.getDate())} ${pad(date.getHours())}:${pad(date.getMinutes())}`;
}

function groupComments(items: readonly CommentListItem[]): CommentGroup[] {
  const groups: CommentGroup[] = [];
  for (let i = 0; i < items.length; i++) {
    const comment = items[i];
    const last = groups[groups.length - 1];
    const sameAuthor =
      last &&
      !comment.is_anonymous &&
      comment.author_key !== null &&
      comment.author_key !== "" &&
      last.authorKey === comment.author_key &&
      last.guestName === comment.guest_name &&
      last.avatar === comment.avatar;

    if (sameAuthor) {
      last.entries.push({ comment, floor: i + 1 });
    } else {
      groups.push({
        authorKey: comment.author_key,
        guestName: comment.guest_name,
        avatar: comment.avatar,
        entries: [{ comment, floor: i + 1 }],
      });
    }
  }
  return groups;
}

export function CommentList(props: { comments: readonly CommentListItem[] }) {
  const groups = createMemo(() => groupComments(props.comments));

  return (
    <Show when={props.comments.length > 0} fallback={<p class="comment-list__empty">暂无评论</p>}>
      <div class="comment-list">
        <For each={groups()}>
          {(group) => (
            <div class="comment-list__group">
              <div class="comment-list__author">
                <CommentAvatar
                  avatar={group.avatar}
                  guestName={group.guestName}
                  variant="vertical"
                />
              </div>

              <div class="comment-list__entries">
                <For each={group.entries}>
                  {({ comment, floor }) => {
                    const formattedTime = formatCommentTime(comment.created_at);
                    return (
                      <article class="comment-list__entry">
                        <div class="comment-list__content" innerHTML={comment.content} />
                        <Show when={formattedTime}>
                          <time
                            class="comment-list__time"
                            datetime={comment.created_at}
                            title={comment.created_at}
                          >
                            {formattedTime}
                          </time>
                        </Show>
                        <span class="comment-list__index">#{floor}</span>
                      </article>
                    );
                  }}
                </For>
              </div>
            </div>
          )}
        </For>
      </div>
    </Show>
  );
}
