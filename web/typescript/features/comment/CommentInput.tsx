import { Show } from "@solidjs/web";
import { createEffect, createMemo, createSignal } from "solid-js";

import { buildLoginUrl } from "@/features/auth/url";
import { useOAuthSession } from "@/features/auth/use-session";

import { CommentAvatar } from "./CommentAvatar";
import { CommentCaptcha, useCommentCaptcha } from "./CommentCaptcha";
import { formatCommentError, isValidPostId, submitComment } from "./submit";

import "./comment-input.css";

export function CommentInput(
  props: Readonly<{ defaultAvatarUrl: string; postId: number; onPosted: () => void }>,
) {
  const { session, loading } = useOAuthSession();
  const [submitting, setSubmitting] = createSignal(false);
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

  function toggleVerification(input: HTMLInputElement) {
    setSubmitError("");
    captcha.toggle(input, submitting());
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

    const controller = new AbortController();
    activeSubmit = controller;
    setSubmitError("");
    captcha.clearError();
    setSubmitting(true);
    try {
      await submitComment(props.postId, content, verification.proof, controller.signal);
      controller.signal.throwIfAborted();
      editor.value = "";
      props.onPosted();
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
    <form class="comment-input my-8" onSubmit={post}>
      <textarea
        ref={(element) => (editor = element)}
        required
        maxlength={10000}
        readonly={submitting()}
        disabled={!loading() && !session()}
        aria-label="评论内容"
        placeholder={loading() || session() ? "留个评论？" : "评论前请先登录"}
        class="comment-input__editor"
        name="content"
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
    </form>
  );
}
