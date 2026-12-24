import { Show } from "@solidjs/web";
import { createMemo, createSignal, For } from "solid-js";

import { CommentAvatar } from "../CommentAvatar";
import type { CommentListItem, CommentReplyTarget } from "../types";
import {
  buildThreads,
  formatCommentTime,
  groupConsecutiveEntries,
  type CommentEntry,
  type CommentGroup,
} from "./threads";

import "./comment-list.css";

const REPLY_COLLAPSE_LIMIT = 3;

function CommentGroupView(props: {
  group: CommentGroup;
  isReply: boolean;
  activeReplyId?: number | null;
  onReply?: (target: CommentReplyTarget) => void;
}) {
  function selectReply(entry: CommentEntry) {
    props.onReply?.({
      id: entry.comment.id,
      rootId: entry.rootId,
      floorLabel: entry.floorLabel,
      guestName: entry.comment.is_deleted ? "已删除评论" : entry.comment.guest_name,
    });
  }

  const isDeletedGroup = () =>
    props.group.entries.every((entry) => Boolean(entry.comment.is_deleted));

  return (
    <div
      class={[
        "comment-list__group",
        {
          "comment-list__group--reply": props.isReply,
          "comment-list__group--deleted": isDeletedGroup(),
        },
      ]}
    >
      <div class={["comment-list__author", { "comment-list__author--reply": props.isReply }]}>
        <CommentAvatar
          avatar={props.group.avatar}
          guestName={props.group.guestName}
          variant="vertical"
          size={props.isReply ? "sm" : "md"}
        />
      </div>

      <div class={["comment-list__entries", { "comment-list__entries--reply": props.isReply }]}>
        <For each={props.group.entries}>
          {(entry) => {
            const isDeleted = () => Boolean(entry.comment.is_deleted);
            const formattedTime = formatCommentTime(entry.comment.created_at);
            const showReplyTo = () =>
              !isDeleted() &&
              props.isReply &&
              entry.comment.reply_to_id != null &&
              entry.comment.reply_to_id !== entry.rootId;
            const isActive = () => props.activeReplyId === entry.comment.id;
            const replyAuthorLabel = () =>
              isDeleted() ? "已删除评论" : entry.comment.guest_name || "匿名用户";

            return (
              <article
                class={[
                  "comment-list__entry",
                  {
                    "comment-list__entry--reply": props.isReply,
                    "comment-list__entry--deleted": isDeleted(),
                  },
                ]}
                data-comment-id={entry.comment.id}
              >
                <div class="comment-list__body">
                  <Show when={showReplyTo()}>
                    <div class="comment-list__reply-to">
                      <span>reply @{entry.comment.reply_to_name || "匿名用户"}</span>
                      <Show when={entry.replyToFloorLabel}>
                        {(label) => <span class="comment-list__reply-to-floor">{label()}</span>}
                      </Show>
                    </div>
                  </Show>
                  <Show
                    when={!isDeleted()}
                    fallback={<p class="comment-list__deleted">该评论已删除</p>}
                  >
                    <div class="comment-list__content" innerHTML={entry.comment.content} />
                  </Show>
                </div>

                <Show when={!isDeleted() && formattedTime}>
                  <time
                    class="comment-list__time"
                    datetime={entry.comment.created_at}
                    title={entry.comment.created_at}
                  >
                    {formattedTime}
                  </time>
                </Show>

                <button
                  type="button"
                  class={[
                    "comment-list__index",
                    {
                      "comment-list__index--reply": props.isReply,
                    },
                  ]}
                  data-state={isActive() ? "active" : undefined}
                  disabled={!props.onReply}
                  aria-pressed={isActive() ? "true" : "false"}
                  aria-label={`回复 ${replyAuthorLabel()} (${entry.floorLabel})`}
                  title={isActive() ? "取消回复" : `回复 ${entry.floorLabel}`}
                  onClick={() => selectReply(entry)}
                >
                  <span>{entry.floorLabel}</span>
                </button>
              </article>
            );
          }}
        </For>
      </div>
    </div>
  );
}

export function CommentList(props: {
  comments: readonly CommentListItem[];
  activeReplyId?: number | null;
  onReply?: (target: CommentReplyTarget) => void;
  expandedRoots?: ReadonlySet<number>;
  onToggleExpand?: (rootId: number) => void;
}) {
  const [localExpanded, setLocalExpanded] = createSignal<ReadonlySet<number>>(new Set());
  const threads = createMemo(() => buildThreads(props.comments));

  const isExpanded = (rootId: number) =>
    props.expandedRoots ? props.expandedRoots.has(rootId) : localExpanded().has(rootId);

  function toggleExpanded(rootId: number) {
    if (props.onToggleExpand) {
      props.onToggleExpand(rootId);
      return;
    }
    setLocalExpanded((prev) => {
      const next = new Set(prev);
      if (next.has(rootId)) {
        next.delete(rootId);
      } else {
        next.add(rootId);
      }
      return next;
    });
  }

  return (
    <Show when={threads().length > 0}>
      <div class="comment-list">
        <For each={threads()}>
          {(thread) => {
            const expanded = () => isExpanded(thread.rootId);
            const hasMoreReplies = () => thread.replies.length > REPLY_COLLAPSE_LIMIT;
            const visibleReplies = createMemo(() =>
              hasMoreReplies() && !expanded()
                ? thread.replies.slice(0, REPLY_COLLAPSE_LIMIT)
                : thread.replies,
            );
            const replyGroups = createMemo(() => groupConsecutiveEntries(visibleReplies()));
            const hiddenCount = () => thread.replies.length - REPLY_COLLAPSE_LIMIT;

            return (
              <div class="comment-list__thread">
                <CommentGroupView
                  group={thread.group}
                  isReply={false}
                  activeReplyId={props.activeReplyId}
                  onReply={props.onReply}
                />

                <Show when={thread.replies.length > 0}>
                  <div class="comment-list__replies">
                    <For each={replyGroups()}>
                      {(replyGroup) => (
                        <CommentGroupView
                          group={replyGroup}
                          isReply={true}
                          activeReplyId={props.activeReplyId}
                          onReply={props.onReply}
                        />
                      )}
                    </For>

                    <Show when={hasMoreReplies()}>
                      <div class="comment-list__replies-control">
                        <button
                          type="button"
                          class="comment-list__replies-toggle"
                          aria-expanded={expanded() ? "true" : "false"}
                          onClick={() => toggleExpanded(thread.rootId)}
                        >
                          <svg
                            aria-hidden="true"
                            class={[
                              "comment-list__replies-chevron",
                              { "comment-list__replies-chevron--expanded": expanded() },
                            ]}
                            width="16"
                            height="16"
                            viewBox="0 0 24 24"
                            fill="none"
                            stroke="currentColor"
                            stroke-width="2"
                            stroke-linecap="round"
                            stroke-linejoin="round"
                          >
                            <path d="m6 9 6 6 6-6" />
                          </svg>
                          <span>
                            {expanded() ? "收起回复" : `展开其余 ${hiddenCount()} 条回复`}
                          </span>
                        </button>
                      </div>
                    </Show>
                  </div>
                </Show>
              </div>
            );
          }}
        </For>
      </div>
    </Show>
  );
}
