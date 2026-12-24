import { createEffect, createSignal } from "solid-js";

import {
  formatCommentError,
  getCommentCaptchaMode,
  isValidPostId,
  verifyComment,
  type CommentProof,
} from "../api";

export type CaptchaMode = "pow" | "none"; // TODO: Turnstile

export function useCommentCaptcha(postId: () => number | null) {
  const [mode, setMode] = createSignal<CaptchaMode>();
  const [verifying, setVerifying] = createSignal(false);
  const [proof, setProof] = createSignal<CommentProof>();
  const [error, setError] = createSignal("");

  let active: AbortController | undefined;
  let expiration: ReturnType<typeof setTimeout> | undefined;

  function clearProof() {
    clearTimeout(expiration);
    setProof(undefined);
  }

  function cancel() {
    active?.abort();
    active = undefined;
    clearProof();
    setVerifying(false);
  }

  createEffect(postId, (currentPostId) => {
    setMode(undefined);
    setError("");
    cancel();
    if (currentPostId === null) {
      return;
    }

    const controller = new AbortController();
    void getCommentCaptchaMode(controller.signal)
      .then((nextMode) => {
        if (!controller.signal.aborted) {
          setMode(nextMode);
        }
      })
      .catch((cause) => {
        if (!controller.signal.aborted) {
          // FIXME: Let users retry loading the captcha mode without losing their draft.
          setError(formatCommentError(cause));
        }
      });

    return () => {
      controller.abort();
      cancel();
    };
  });

  async function verify(currentPostId: number) {
    const controller = new AbortController();
    active = controller;
    setError("");
    setVerifying(true);
    try {
      const next = await verifyComment(currentPostId, controller.signal);
      controller.signal.throwIfAborted();
      setProof(next);
      expiration = setTimeout(clearProof, next.expiresAt - performance.now());
    } catch (cause) {
      if (!controller.signal.aborted) {
        setError(formatCommentError(cause));
      }
    } finally {
      if (active === controller) {
        active = undefined;
        setVerifying(false);
      }
    }
  }

  function toggle(input: HTMLInputElement, disabled: boolean) {
    if (!input.checked) {
      cancel();
      return;
    }

    const currentPostId = postId();
    if (disabled || active || currentPostId === null) {
      input.checked = false;
      return;
    }
    if (!isValidPostId(currentPostId)) {
      setError("Reload to retry");
      input.checked = false;
      return;
    }

    void verify(currentPostId);
  }

  function consumeProof(): { ok: true; proof: CommentProof | undefined } | { ok: false } {
    if (mode() === "none") {
      return { ok: true, proof: undefined };
    }

    const current = proof();
    clearProof();
    if (!current || current.expiresAt <= performance.now()) {
      return { ok: false };
    }

    return { ok: true, proof: current };
  }

  return {
    mode,
    verifying,
    verified: () => !!proof(),
    error,
    canSubmit: () => mode() === "none" || (mode() === "pow" && !!proof()),
    clearError: () => setError(""),
    toggle,
    consumeProof,
  };
}
