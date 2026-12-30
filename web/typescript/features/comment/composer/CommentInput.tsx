import { Match, Show, Switch } from "@solidjs/web";
import { createEffect, createMemo, createSignal, onCleanup } from "solid-js";

import { buildLoginUrl } from "@/features/auth/url";
import { useOAuthSession } from "@/features/auth/use-session";

import { isValidPostId, submitComment } from "../api";
import { CommentCaptcha } from "../captcha/CommentCaptcha";
import { useCommentCaptcha } from "../captcha/use-captcha";
import { CommentAvatar } from "../CommentAvatar";
import { COMMENT_CLOSED_MESSAGE, formatCommentError } from "../errors";
import type { CommentReplyTarget } from "../types";
import { clearCommentDraft, readCommentDraft, saveDraftContent } from "./draft";

import "./comment-input.css";

export function CommentInput(
  props: Readonly<{
    defaultAvatarUrl: string;
    postId: number;
    onPosted: (repliedRootId?: number | null) => void;
    prefetch?: boolean;
    replyTarget?: CommentReplyTarget | null;
    autoFocusReply?: boolean;
    onSubmittingChange?: (value: boolean) => void;
    onCancelReply?: () => void;
  }>,
) {
  const { session: oauthSession, loading, refresh } = useOAuthSession();
  const [submitting, setLocalSubmitting] = createSignal(false);
  function setSubmitting(value: boolean) {
    setLocalSubmitting(value);
    props.onSubmittingChange?.(value);
  }
  const [submitError, setSubmitError] = createSignal("");
  const [sessionReady, setSessionReady] = createSignal(false);
  const [selfInView, setSelfInView] = createSignal(false);
  const [focused, setFocused] = createSignal(false);
  const identity = createMemo(() => oauthSession()?.identity_id ?? null);
  const submitScope = createMemo(() =>
    identity() === null ? null : `${props.postId}:${identity()}`,
  );
  const prefetchActive = createMemo(() => (props.prefetch ?? selfInView()) || focused());
  let form!: HTMLFormElement;
  let disposed = false;
  let authRefreshInFlight = 0;
  onCleanup(() => {
    disposed = true;
  });

  createEffect(loading, (isLoading) => {
    if (!isLoading) {
      setSessionReady(true);
    }
  });

  const captcha = useCommentCaptcha({
    postId: () => props.postId,
    identityId: identity,
    active: () => sessionReady() && prefetchActive(),
    onUnauthenticated: (source) => {
      authRefreshInFlight += 1;
      void refresh()
        .then((confirmed) => {
          if (
            !disposed &&
            source === "request" &&
            confirmed &&
            confirmed.identity_id === identity() &&
            captcha.authenticated() === false
          ) {
            void captcha.reload();
          }
        })
        .finally(() => {
          authRefreshInFlight -= 1;
        });
    },
  });

  createEffect(
    () => ({ session: oauthSession(), unauthenticated: captcha.authenticated() === false }),
    (next, prev) => {
      if (
        authRefreshInFlight === 0 &&
        prev !== undefined &&
        next.session !== null &&
        next.session !== prev.session &&
        next.unauthenticated
      ) {
        void captcha.reload();
      }
    },
  );
  const session = () => (captcha.authenticated() === false ? null : oauthSession());
  const commentsClosed = () => captcha.allowComments() === false;
  const error = () =>
    commentsClosed() ? COMMENT_CLOSED_MESSAGE : submitError() || captcha.error();

  const submitHint = createMemo(() => {
    if (loading()) return "Checking sign-in status…";
    if (commentsClosed()) return COMMENT_CLOSED_MESSAGE;
    if (!session()) return "Sign in to comment.";
    if (submitting()) return "Posting your comment…";
    if (captcha.verifying()) return "Wait for verification to finish.";
    if (captcha.loading() || captcha.mode() === undefined) {
      return error() || "Loading verification…";
    }
  });

  const placeholder = () => {
    if (!loading() && !session()) {
      return props.replyTarget ? "留个回复？" : "留个评论？";
    }
    return props.replyTarget ? "留个回复？" : "留个评论？";
  };

  let editor!: HTMLTextAreaElement;
  let captchaCheckbox: HTMLInputElement | undefined;
  let activeSubmit: AbortController | undefined;

  const usesExternalPrefetch = createMemo(() => props.prefetch !== undefined);

  createEffect(
    () => props.postId,
    (postId) => {
      setFocused(false);
      editor.value = readCommentDraft(postId)?.content ?? "";
    },
  );

  createEffect(
    () => ({ postId: props.postId, external: usesExternalPrefetch() }),
    ({ external }) => {
      if (external) {
        setSelfInView(false);
        return;
      }
      if (typeof IntersectionObserver === "undefined") {
        setSelfInView(true);
        return;
      }

      setSelfInView(false);
      const observer = new IntersectionObserver((entries) => {
        if (entries.some((entry) => entry.isIntersecting)) {
          setSelfInView(true);
          observer.disconnect();
        }
      });
      observer.observe(form);
      return () => observer.disconnect();
    },
  );

  createEffect(submitScope, () => {
    setSubmitError("");
    setSubmitting(false);
    return () => {
      activeSubmit?.abort();
      activeSubmit = undefined;
    };
  });

  createEffect(
    () => ({ id: props.replyTarget?.id, shouldFocus: props.autoFocusReply ?? true }),
    ({ id, shouldFocus }) => {
      if (id != null && shouldFocus) {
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
    if (submitHint() || activeSubmit) {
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
      if (captchaCheckbox?.isConnected) {
        captchaCheckbox.focus();
      }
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
      clearCommentDraft(props.postId);
      props.onPosted(replyTarget?.rootId ?? null);
    } catch (cause) {
      if (!controller.signal.aborted && !captcha.syncError(cause)) {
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
    <form ref={(element) => (form = element)} class="comment-input" onSubmit={post}>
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
          aria-label="评论内容"
          placeholder={placeholder()}
          class="comment-input__editor"
          name="content"
          onFocus={() => setFocused(true)}
          onInput={(event) => saveDraftContent(props.postId, event.currentTarget.value)}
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
                href={loading() ? undefined : buildLoginUrl(window.location, { hash: "comments" })}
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
            <Switch>
              <Match when={!commentsClosed() && captcha.mode() === "pow" && session()}>
                <CommentCaptcha
                  checkboxRef={(element) => (captchaCheckbox = element)}
                  verifying={captcha.verifying()}
                  verified={captcha.verified()}
                  disabled={submitting()}
                  error={error()}
                  onToggle={toggleVerification}
                />
              </Match>
              <Match when={captcha.configFailed()}>
                <button
                  type="button"
                  class="comment-input__retry"
                  disabled={captcha.loading()}
                  aria-busy={captcha.loading() ? "true" : undefined}
                  title={captcha.loading() ? undefined : "Click to retry"}
                  onClick={() => void captcha.reload()}
                >
                  <Show when={!captcha.loading()} fallback={<span role="status">Retrying…</span>}>
                    <span class="comment-input__error" role="alert">
                      {captcha.error()}
                    </span>
                  </Show>
                </button>
              </Match>
              <Match when={commentsClosed()}>
                <span class="comment-input__status" role="status" title={COMMENT_CLOSED_MESSAGE}>
                  {COMMENT_CLOSED_MESSAGE}
                </span>
              </Match>
              <Match when={error()}>
                {(message) => (
                  <span class="comment-input__error" role="alert" title={message()}>
                    {message()}
                  </span>
                )}
              </Match>
            </Switch>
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
