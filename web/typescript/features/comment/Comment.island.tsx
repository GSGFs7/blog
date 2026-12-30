import { createEffect, createMemo, createSignal, Loading, onCleanup, refresh } from "solid-js";

import { fetchComments } from "./api";
import { CommentInput } from "./composer/CommentInput";
import { clearCommentDraft, readCommentDraft, saveDraftReplyTarget } from "./composer/draft";
import { floatComposer } from "./composer/float-composer";
import { CommentList } from "./list/CommentList";
import { buildThreads, findReplyTargetInThreads } from "./list/threads";
import type { CommentReplyTarget } from "./types";

export function Comment(props: Readonly<{ id?: unknown; defaultAvatarUrl?: unknown }>) {
  const postId = () => Number(props.id);
  const defaultAvatarUrl = () =>
    typeof props.defaultAvatarUrl === "string" ? props.defaultAvatarUrl : "";

  let section!: HTMLDivElement;
  let composerSlot!: HTMLDivElement;
  const [inView, setInView] = createSignal(false);
  const [submitting, setSubmitting] = createSignal(false);
  const [editing, setEditing] = createSignal(false);
  const [replyTarget, setReplyTarget] = createSignal<CommentReplyTarget | null>(null);
  const [dockReply, setDockReply] = createSignal(false);
  const [expandedRoots, setExpandedRoots] = createSignal<ReadonlySet<number>>(new Set());

  createEffect(postId, (id) => {
    setEditing(false);
    setDockReply(false);
    setExpandedRoots(new Set<number>());

    const draft = readCommentDraft(id);
    setReplyTarget(draft?.replyTarget ?? null);

    if (typeof IntersectionObserver === "undefined") {
      setInView(true);
      return;
    }

    setInView(false);
    const observer = new IntersectionObserver((entries) => {
      if (entries.some((entry) => entry.isIntersecting)) {
        setInView(true);
        observer.disconnect();
      }
    });
    observer.observe(section);
    return () => observer.disconnect();
  });

  const comments = createMemo(async () => {
    const controller = new AbortController();
    onCleanup(() => controller.abort());
    return fetchComments(postId(), controller.signal);
  });

  const threads = createMemo(() => buildThreads(comments()));
  const visibleComments = createMemo(() => comments().filter((item) => !item.is_deleted));

  createEffect(
    () => ({ id: postId(), threads: threads(), current: replyTarget() }),
    ({ id, threads: loadedThreads, current }) => {
      if (!current) {
        return;
      }

      const matched = findReplyTargetInThreads(loadedThreads, current.id);
      if (!matched) {
        setReplyTarget(null);
        setDockReply(false);
        saveDraftReplyTarget(id, null);
      } else if (
        matched.rootId !== current.rootId ||
        matched.floorLabel !== current.floorLabel ||
        matched.guestName !== current.guestName
      ) {
        setReplyTarget(matched);
        saveDraftReplyTarget(id, matched);
      }
    },
  );

  const countSummary = createMemo(() => {
    const list = visibleComments();
    const total = list.length;
    const roots = list.filter((item) => item.root_id == null).length;
    const replies = total - roots;
    return `共 ${total} 条评论（${roots} 条主评论，${replies} 条回复）`;
  });

  createEffect(
    () => (dockReply() ? replyTarget()?.id : null) ?? (editing() ? "editing" : null),
    (mode) => {
      if (mode == null) {
        return;
      }
      return floatComposer(composerSlot, mode === "editing" ? undefined : mode);
    },
  );

  createEffect(editing, (active) => {
    if (!active) {
      return;
    }

    const leave = (event: Event) => {
      if (event.target instanceof Node && !composerSlot.contains(event.target)) {
        setEditing(false);
      }
    };
    document.addEventListener("click", leave, true);
    document.addEventListener("focusin", leave, true);

    return () => {
      document.removeEventListener("click", leave, true);
      document.removeEventListener("focusin", leave, true);
    };
  });

  function handleReply(target: CommentReplyTarget) {
    setEditing(false);
    const next = replyTarget()?.id === target.id ? null : target;
    setReplyTarget(next);
    setDockReply(next !== null);
    saveDraftReplyTarget(postId(), next);
  }

  function handleCancelReply() {
    setReplyTarget(null);
    setDockReply(false);
    saveDraftReplyTarget(postId(), null);
  }

  function handleToggleExpand(rootId: number) {
    setExpandedRoots((prev) => {
      const next = new Set(prev);
      if (next.has(rootId)) {
        next.delete(rootId);
      } else {
        next.add(rootId);
      }
      return next;
    });
  }

  function handlePosted(repliedRootId?: number | null) {
    setEditing(false);
    setReplyTarget(null);
    setDockReply(false);
    clearCommentDraft(postId());
    if (repliedRootId != null) {
      setExpandedRoots((prev) => {
        if (prev.has(repliedRootId)) {
          return prev;
        }
        const next = new Set(prev);
        next.add(repliedRootId);
        return next;
      });
    }
    refresh(comments);
  }

  return (
    <div
      id="comments"
      ref={(element) => (section = element)}
      class="mx-auto max-w-5xl px-4 md:px-0"
    >
      <div class="relative my-12 rounded-2xl border border-t border-gray-700">
        <span class="absolute top-0 left-[1%] flex -translate-y-4/7 items-baseline gap-2 text-2xl">
          <span>Comment</span>
          <Loading fallback={null}>
            <span aria-hidden="true" class="text-fg-muted">
              ·
            </span>
            <span class="cursor-help" title={countSummary()}>
              {visibleComments().length}
            </span>
          </Loading>
        </span>
      </div>

      <Loading fallback={null}>
        <CommentList
          comments={comments()}
          activeReplyId={replyTarget()?.id ?? null}
          onReply={submitting() ? undefined : handleReply}
          expandedRoots={expandedRoots()}
          onToggleExpand={handleToggleExpand}
        />
      </Loading>

      <div
        ref={(element) => (composerSlot = element)}
        class="mt-8 mb-4"
        onFocusIn={(event) => {
          if (event.target instanceof HTMLTextAreaElement && !dockReply()) setEditing(true);
        }}
      >
        <CommentInput
          defaultAvatarUrl={defaultAvatarUrl()}
          postId={postId()}
          prefetch={inView()}
          replyTarget={replyTarget()}
          autoFocusReply={dockReply()}
          onCancelReply={handleCancelReply}
          onSubmittingChange={setSubmitting}
          onPosted={handlePosted}
        />
      </div>
    </div>
  );
}

export default Comment;
