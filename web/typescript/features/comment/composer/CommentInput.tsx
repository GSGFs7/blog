import { Show } from "@solidjs/web";
import { createEffect, createMemo, createSignal } from "solid-js";

import { buildLoginUrl } from "@/features/auth/url";
import { useOAuthSession } from "@/features/auth/use-session";

import { formatCommentError, isValidPostId, submitComment } from "../api";
import { CommentCaptcha } from "../captcha/CommentCaptcha";
import { useCommentCaptcha } from "../captcha/use-captcha";
import { CommentAvatar } from "../CommentAvatar";
import type { CommentReplyTarget } from "../types";

import "./comment-input.css";

export function CommentInput(
  props: Readonly<{
    defaultAvatarUrl: string;
    postId: number;
    onPosted: (repliedRootId?: number | null) => void;
    replyTarget?: CommentReplyTarget | null;
    onSubmittingChange?: (value: boolean) => void;
    onCancelReply?: () => void;
  }>,
) {
  const { session, loading } = useOAuthSession();
  const [submitting, setLocalSubmitting] = createSignal(false);
  function setSubmitting(value: boolean) {
    setLocalSubmitting(value);
    props.onSubmittingChange?.(value);
  }
  const [submitError, setSubmitError] = createSignal("");
  const identity = createMemo(() => session()?.identity_id ?? null);
  const activePostId = () => (identity() === null ? null : props.postId);
  const captcha = useCommentCaptcha(activePostId);
  const error = () => submitError() || captcha.error();

  const submitHint = createMemo(() => {
    if (loading()) return "Checking sign-in status…";
    if (!session()) return "Sign in to comment.";
    if (submitting()) return "Posting your comment…";
    if (captcha.verifying()) return "Wait for verification to finish.";
    if (captcha.mode() === undefined) return error() || "Loading verification…";
    if (!captcha.canSubmit()) return "Complete the bot check first.";
  });

  const placeholder = () => {
    if (!loading() && !session()) {
      return "评论前请先登录";
    }
    return props.replyTarget ? "写下你的回复……" : "留个评论？";
  };

  let editor!: HTMLTextAreaElement;
  let activeSubmit: AbortController | undefined;

  createEffect(activePostId, () => {
    setSubmitError("");
    setSubmitting(false);
    return () => {
      activeSubmit?.abort();
      activeSubmit = undefined;
    };
  });

  createEffect(
    () => props.replyTarget?.id,
    (id) => {
      if (id != null && !editor.disabled) {
        editor.focus({ preventScroll: true });
      }
    },
  );

  function toggleVerification(input: HTMLInputElement) {
    setSubmitError("");
    captcha.toggle(input, submitting());
  }

  function handleEditorKeyDown(event: KeyboardEvent) {
    if (event.key === "Escape" && !submitting() && props.replyTarget && !editor.value.trim()) {
      props.onCancelReply?.();
    }
  }

  async function post(event: SubmitEvent) {
    event.preventDefault();
    if (!session() || submitting() || captcha.verifying() || !captcha.canSubmit()) {
      return;
    }

    const content = editor.value.trim();
    if (!content) {
      setSubmitError("Enter a comment");
      editor.focus();
      return;
    }
    if (!isValidPostId(props.postId)) {
      setSubmitError("Reload to retry");
      return;
    }

    const verification = captcha.consumeProof();
    if (!verification.ok) {
      return;
    }

    const replyTarget = props.replyTarget ?? null;
    const controller = new AbortController();
    activeSubmit = controller;
    setSubmitError("");
    captcha.clearError();
    setSubmitting(true);
    try {
      await submitComment(
        props.postId,
        content,
        verification.proof,
        controller.signal,
        replyTarget?.id,
      );
      controller.signal.throwIfAborted();
      editor.value = "";
      props.onPosted(replyTarget?.rootId ?? null);
    } catch (cause) {
      if (!controller.signal.aborted) {
        setSubmitError(formatCommentError(cause));
      }
    } finally {
      if (activeSubmit === controller) {
        activeSubmit = undefined;
        setSubmitting(false);
      }
    }
  }

  return (
    <form class="comment-input" onSubmit={post}>
      <Show when={props.replyTarget}>
        {(target) => (
          <div class="comment-input__reply-bar">
            <div class="comment-input__reply-heading">
              <svg
                aria-hidden="true"
                class="comment-input__reply-icon"
                width="14"
                height="14"
                viewBox="0 0 24 24"
                fill="none"
                stroke="currentColor"
                stroke-width="2"
                stroke-linecap="round"
                stroke-linejoin="round"
              >
                <polyline points="9 14 4 9 9 4" />
                <path d="M20 20v-7a4 4 0 0 0-4-4H4" />
              </svg>
              <span class="comment-input__reply-label">
                reply{" "}
                <strong class="comment-input__reply-author">
                  {target().guestName || "匿名用户"}
                </strong>
              </span>
              <span class="comment-input__reply-floor">({target().floorLabel})</span>
            </div>
            <button
              type="button"
              class="comment-input__reply-cancel"
              disabled={submitting()}
              aria-label="取消回复"
              title="取消回复"
              onClick={() => props.onCancelReply?.()}
            >
              <svg
                aria-hidden="true"
                width="16"
                height="16"
                viewBox="0 0 24 24"
                fill="none"
                stroke="currentColor"
                stroke-width="2"
                stroke-linecap="round"
                stroke-linejoin="round"
              >
                <path d="M18 6 6 18" />
                <path d="m6 6 12 12" />
              </svg>
            </button>
          </div>
        )}
      </Show>

      <div class="comment-input__frame">
        <textarea
          ref={(element) => (editor = element)}
          required
          maxlength={10000}
          readonly={submitting()}
          disabled={!loading() && !session()}
          aria-label="评论内容"
          placeholder={placeholder()}
          class="comment-input__editor"
          name="content"
          onKeyDown={handleEditorKeyDown}
        />

        <div class="comment-input__footer">
          <Show
            when={session()}
            fallback={
              <CommentAvatar
                avatar={props.defaultAvatarUrl}
                guestName={loading() ? "正在确认登录状态…" : "未登录"}
                variant="horizontal"
                href={loading() ? undefined : buildLoginUrl(window.location)}
                ariaLabel={loading() ? undefined : "未登录，前往登录"}
                loading={loading()}
              />
            }
          >
            {(user) => (
              <CommentAvatar
                avatar={user().avatar}
                guestName={user().name || "已登录"}
                variant="horizontal"
              />
            )}
          </Show>

          <div class="comment-input__actions">
            <Show
              when={captcha.mode() === "pow" && session()}
              fallback={
                <Show when={error()}>
                  <span class="comment-input__error" role="alert" title={error()}>
                    {error()}
                  </span>
                </Show>
              }
            >
              <CommentCaptcha
                verifying={captcha.verifying()}
                verified={captcha.verified()}
                disabled={submitting()}
                error={error()}
                onToggle={toggleVerification}
              />
            </Show>
            <span class="comment-input__submit" title={submitHint()}>
              <button
                class="comment-input__action"
                type="submit"
                aria-busy={submitting() ? "true" : undefined}
                disabled={!!submitHint()}
              >
                Submit
              </button>
            </span>
          </div>
        </div>
      </div>
    </form>
  );
}
