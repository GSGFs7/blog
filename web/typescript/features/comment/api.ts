import { getCsrfToken } from "@/core/http/csrf";

import { solveCommentChallenge, type CommentChallenge } from "./captcha/pow";
import { CommentApiError, isAbortError, isCommentApiError, parseCommentError } from "./errors";
import type { CommentListItem, CommentListResponse } from "./types";

const BROWSER_COMMENT = "/api/comment/browser";

export type CommentCaptchaMode = "none" | "pow" | "turnstile";
export type SupportedCaptchaMode = "none" | "pow";

export interface CommentCaptchaConfig {
  mode: CommentCaptchaMode;
  authenticated: boolean;
  allow_comments: boolean;
  allow_anonymous: boolean;
  turnstile_site_key: string;
}

export interface SubmitCommentResult {
  id: number | null;
}

export interface CommentProof {
  token: string;
  nonce: number;
  expiresAt: number;
}

export async function fetchComments(
  postId: number,
  signal: AbortSignal,
): Promise<CommentListItem[]> {
  try {
    const response = await fetch(`/api/comment/post/${postId}/all`, { signal });
    if (!response.ok) {
      console.error("[Comment]: fetch error", response.status);
      return [];
    }

    const data: CommentListResponse = await response.json();
    return data.comments;
  } catch (error) {
    if (!signal.aborted) {
      console.error("[Comment]: fetch error", error);
    }
    return [];
  }
}

export function isValidPostId(postId: number) {
  return Number.isSafeInteger(postId) && postId > 0;
}

function commentHeaders() {
  const csrf = getCsrfToken();
  if (!csrf) {
    throw new CommentApiError("csrf", "Security check expired", { status: 403 });
  }
  return { "Content-Type": "application/json", "X-CSRFToken": csrf };
}

async function fetchComment(
  url: string,
  init: RequestInit,
  onNetworkError: (cause: unknown) => CommentApiError,
): Promise<Response> {
  try {
    return await fetch(url, init);
  } catch (cause) {
    if (isAbortError(cause, init.signal ?? undefined) || isCommentApiError(cause)) {
      throw cause;
    }
    throw onNetworkError(cause);
  }
}

async function readJson<T>(
  response: Response,
  signal: AbortSignal,
  fallback?: () => T,
): Promise<T> {
  try {
    return (await response.json()) as T;
  } catch (cause) {
    if (isAbortError(cause, signal)) {
      throw cause;
    }
    if (fallback) {
      return fallback();
    }
    throw new CommentApiError("unknown", "Please retry", { cause });
  }
}

export async function submitComment(
  postId: number,
  content: string,
  proof: CommentProof | undefined,
  signal: AbortSignal,
  replyToId?: number,
): Promise<SubmitCommentResult> {
  const response = await fetchComment(
    `${BROWSER_COMMENT}/new`,
    {
      method: "POST",
      headers: commentHeaders(),
      signal,
      body: JSON.stringify({
        post_id: postId,
        content,
        reply_to_id: replyToId,
        token: proof?.token,
        nonce: proof?.nonce,
      }),
    },
    (cause) => new CommentApiError("unknown_outcome", "Check if posted", { cause }),
  );

  if (response.status !== 201) {
    throw await parseCommentError(response, { signal, unknownOutcomeOn5xx: true });
  }

  const payload = await readJson<unknown>(response, signal, () => null);
  const id =
    payload && typeof payload === "object" && "id" in payload
      ? (payload as { id?: unknown }).id
      : undefined;
  return {
    id: typeof id === "number" && isValidPostId(id) ? id : null,
  };
}

export async function getCommentCaptchaConfig(signal: AbortSignal): Promise<CommentCaptchaConfig> {
  const response = await fetchComment(
    `${BROWSER_COMMENT}/captcha`,
    { signal, cache: "no-store" },
    (cause) => new CommentApiError("network", "Network error, retry", { cause }),
  );

  if (!response.ok) {
    throw await parseCommentError(response, { signal });
  }

  const data = await readJson<Partial<CommentCaptchaConfig>>(response, signal);
  if (
    !data ||
    typeof data !== "object" ||
    typeof data.authenticated !== "boolean" ||
    typeof data.allow_comments !== "boolean" ||
    typeof data.allow_anonymous !== "boolean" ||
    (data.turnstile_site_key !== undefined && typeof data.turnstile_site_key !== "string")
  ) {
    throw new CommentApiError("unknown", "Please retry");
  }

  if (data.mode !== "pow" && data.mode !== "none" && data.mode !== "turnstile") {
    throw new CommentApiError("unsupported_mode", "Can't verify");
  }

  return {
    mode: data.mode,
    authenticated: data.authenticated,
    allow_comments: data.allow_comments,
    allow_anonymous: data.allow_anonymous,
    turnstile_site_key: data.turnstile_site_key ?? "",
  };
}

export async function verifyComment(postId: number, signal: AbortSignal): Promise<CommentProof> {
  const response = await fetchComment(
    `${BROWSER_COMMENT}/challenge`,
    {
      method: "POST",
      headers: commentHeaders(),
      signal,
      body: JSON.stringify({ post_id: postId }),
    },
    (cause) => new CommentApiError("network", "Network error, retry", { cause }),
  );
  if (!response.ok) {
    throw await parseCommentError(response, { signal });
  }

  const receivedAt = performance.now();
  const serverTime = Date.parse(response.headers.get("Date") ?? "");
  const challenge = await readJson<Partial<CommentChallenge> | null>(response, signal);
  if (
    !challenge ||
    typeof challenge !== "object" ||
    typeof challenge.token !== "string" ||
    typeof challenge.difficulty !== "number" ||
    typeof challenge.expires_at !== "number"
  ) {
    throw new CommentApiError("unknown", "Please retry");
  }

  const expiresAt = receivedAt + challenge.expires_at * 1000 - (serverTime || Date.now());
  const nonce = await solveCommentChallenge(challenge as CommentChallenge, signal);
  if (!Number.isFinite(expiresAt) || expiresAt <= performance.now()) {
    throw new CommentApiError("captcha_consumed", "Check expired");
  }

  return { token: challenge.token, nonce, expiresAt };
}
