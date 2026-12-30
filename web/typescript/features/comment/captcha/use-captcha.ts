import { createEffect, createMemo, createSignal } from "solid-js";

import {
  getCommentCaptchaConfig,
  isValidPostId,
  verifyComment,
  type CommentCaptchaConfig,
  type CommentProof,
  type SupportedCaptchaMode,
} from "../api";
import { CommentApiError, isAbortError, toCommentApiError } from "../errors";

export type CaptchaMode = SupportedCaptchaMode;

export type UnauthenticatedSource = "config" | "request";

export interface UseCommentCaptchaOptions {
  postId: () => number | null;
  identityId: () => number | null;
  active?: () => boolean;
  onUnauthenticated?: (source: UnauthenticatedSource) => void;
}

type ConfigStatus = "idle" | "loading" | "retrying" | "ready" | "failed";
type VerificationState =
  | { status: "idle" }
  | { status: "verifying" }
  | { status: "verified"; proof: CommentProof };

interface CaptchaScope {
  postId: number;
  identityId: number | null;
}

export function useCommentCaptcha(options: UseCommentCaptchaOptions) {
  const [config, setConfig] = createSignal<CommentCaptchaConfig>();
  const [configStatus, setConfigStatus] = createSignal<ConfigStatus>("idle");
  const [verification, setVerification] = createSignal<VerificationState>({ status: "idle" });
  const [errorCause, setErrorCause] = createSignal<CommentApiError | null>(null);

  let configController: AbortController | undefined;
  let verifyController: AbortController | undefined;
  let expiration: ReturnType<typeof setTimeout> | undefined;
  let currentScope: CaptchaScope | null = null;
  let hasLoadedConfig = false;

  const loading = () => configStatus() === "loading" || configStatus() === "retrying";
  const configFailed = () => configStatus() === "failed" || configStatus() === "retrying";
  const verifying = () => verification().status === "verifying";
  const verified = () => verification().status === "verified";

  function clearProof() {
    clearTimeout(expiration);
    expiration = undefined;
    setVerification({ status: "idle" });
  }

  function cancelVerification() {
    verifyController?.abort();
    verifyController = undefined;
    clearProof();
  }

  function abortConfigLoad() {
    configController?.abort();
    configController = undefined;
  }

  const scope = createMemo<CaptchaScope | null>(
    () => {
      const postId = options.postId();
      if ((options.active && !options.active()) || postId === null) {
        return null;
      }
      return { postId, identityId: options.identityId() };
    },
    {
      equals: (prev, next) =>
        prev === next ||
        (prev !== null &&
          next !== null &&
          prev.postId === next.postId &&
          prev.identityId === next.identityId),
    },
  );

  async function loadConfig(loadOptions?: {
    preserveError?: boolean;
    expectedAuthenticated?: boolean;
    afterLoadError?: CommentApiError;
    reset?: boolean;
  }): Promise<CommentCaptchaConfig | undefined> {
    abortConfigLoad();
    cancelVerification();

    const controller = new AbortController();
    configController = controller;
    setConfigStatus((prev) =>
      !loadOptions?.reset && (prev === "failed" || prev === "retrying") ? "retrying" : "loading",
    );
    if (!loadOptions?.preserveError) {
      setErrorCause(null);
    }

    const expectAuth = loadOptions?.expectedAuthenticated ?? currentScope?.identityId != null;

    try {
      const next = await getCommentCaptchaConfig(controller.signal);
      if (controller.signal.aborted) {
        return undefined;
      }
      setConfig(next);
      hasLoadedConfig = true;
      setConfigStatus("ready");

      if (expectAuth && !next.authenticated) {
        cancelVerification();
        options.onUnauthenticated?.("config");
      } else if (expectAuth && next.allow_comments && next.mode !== "pow" && next.mode !== "none") {
        setErrorCause(new CommentApiError("unsupported_mode", "Can't verify"));
      } else if (next.allow_comments && loadOptions?.afterLoadError) {
        setErrorCause(loadOptions.afterLoadError);
      }
      return next;
    } catch (cause) {
      if (!isAbortError(cause, controller.signal)) {
        setConfig(undefined);
        hasLoadedConfig = false;
        setConfigStatus("failed");
        setErrorCause(toCommentApiError(cause));
      }
      return undefined;
    } finally {
      if (configController === controller) {
        configController = undefined;
      }
    }
  }

  createEffect(scope, (next, prev) => {
    currentScope = next;
    abortConfigLoad();
    cancelVerification();

    if (next === null) {
      setConfig(undefined);
      hasLoadedConfig = false;
      setErrorCause(null);
      setConfigStatus("idle");
      return;
    }

    if (
      prev !== undefined &&
      prev !== null &&
      next.postId === prev.postId &&
      prev.identityId !== null &&
      next.identityId === null &&
      hasLoadedConfig
    ) {
      setConfig((current) => (current ? { ...current, authenticated: false } : current));
      return () => {
        abortConfigLoad();
        cancelVerification();
      };
    }

    setConfig(undefined);
    hasLoadedConfig = false;
    setErrorCause(null);
    void loadConfig({ expectedAuthenticated: next.identityId !== null, reset: true });

    return () => {
      abortConfigLoad();
      cancelVerification();
    };
  });

  function syncError(cause: unknown): boolean {
    const apiError = toCommentApiError(cause);
    switch (apiError.code) {
      case "not_authenticated":
        cancelVerification();
        setConfig((prev) => (prev ? { ...prev, authenticated: false } : prev));
        setErrorCause(apiError);
        options.onUnauthenticated?.("request");
        return true;
      case "comments_disabled":
        cancelVerification();
        setConfig((prev) => (prev ? { ...prev, allow_comments: false } : prev));
        setErrorCause(apiError);
        return true;
      case "csrf":
        void loadConfig({
          afterLoadError: new CommentApiError("csrf", "Security check refreshed, retry", {
            status: apiError.status,
            cause: apiError,
          }),
        });
        return true;
      case "pow_disabled":
      case "captcha_required":
        setErrorCause(apiError);
        void loadConfig({ preserveError: true });
        return true;
      default:
        return false;
    }
  }

  async function verify(currentPostId: number) {
    const controller = new AbortController();
    verifyController = controller;
    setErrorCause(null);
    setVerification({ status: "verifying" });
    try {
      const next = await verifyComment(currentPostId, controller.signal);
      controller.signal.throwIfAborted();
      setVerification({ status: "verified", proof: next });
      expiration = setTimeout(clearProof, Math.max(0, next.expiresAt - performance.now()));
    } catch (cause) {
      if (isAbortError(cause, controller.signal)) {
        return;
      }
      setVerification({ status: "idle" });
      if (!syncError(cause)) {
        setErrorCause(toCommentApiError(cause));
      }
    } finally {
      if (verifyController === controller) {
        verifyController = undefined;
      }
    }
  }

  function toggle(input: HTMLInputElement, disabled: boolean) {
    if (!input.checked) {
      cancelVerification();
      return;
    }

    const currentPostId = options.postId();
    const currentConfig = config();
    if (
      disabled ||
      loading() ||
      verifyController ||
      currentPostId === null ||
      options.identityId() === null ||
      !currentConfig?.allow_comments ||
      !currentConfig.authenticated ||
      currentConfig.mode !== "pow"
    ) {
      input.checked = false;
      return;
    }
    if (!isValidPostId(currentPostId)) {
      setErrorCause(new CommentApiError("post_not_found", "Reload to retry"));
      input.checked = false;
      return;
    }

    void verify(currentPostId);
  }

  function consumeProof(): { ok: true; proof: CommentProof | undefined } | { ok: false } {
    if (loading()) {
      return { ok: false };
    }
    if (mode() === "none") {
      return { ok: true, proof: undefined };
    }

    const current = verification();
    clearProof();
    if (current.status !== "verified" || current.proof.expiresAt <= performance.now()) {
      return { ok: false };
    }

    return { ok: true, proof: current.proof };
  }

  const mode = createMemo<CaptchaMode | undefined>(() => {
    const current = config();
    if (!current) {
      return undefined;
    }
    return current.mode === "pow" || current.mode === "none" ? current.mode : undefined;
  });

  return {
    loading,
    configFailed,
    mode,
    allowComments: () => config()?.allow_comments,
    authenticated: () => config()?.authenticated,
    verifying,
    verified,
    error: () => errorCause()?.message ?? "",
    errorCode: () => errorCause()?.code,
    clearError: () => setErrorCause(null),
    syncError,
    reload: () => loadConfig(),
    toggle,
    consumeProof,
  };
}
