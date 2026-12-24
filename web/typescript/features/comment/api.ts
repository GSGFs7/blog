import { getCsrfToken } from "@/core/http/csrf";

import { solveCommentChallenge, type CommentChallenge } from "./captcha/pow";
import type { CommentListItem, CommentListResponse } from "./types";

const BROWSER_COMMENT = "/api/comment/browser";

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

export function formatCommentError(cause: unknown) {
  return cause instanceof Error && !(cause instanceof TypeError) ? cause.message : "Please retry";
}

function requestError(status: number) {
  switch (status) {
    case 401:
    case 403:
    case 404:
      return new Error("Reload to retry");
    case 409:
      return new Error("Check expired");
    case 429:
      return new Error("Try again soon");
    default:
      return new Error("Please retry");
  }
}

export async function submitComment(
  postId: number,
  content: string,
  proof: CommentProof | undefined,
  signal: AbortSignal,
  replyToId?: number,
) {
  const unknownOutcome = "Check if posted";
  const response = await fetch(`${BROWSER_COMMENT}/new`, {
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
  }).catch(() => {
    throw new Error(unknownOutcome);
  });

  if (response.status >= 500) {
    throw new Error(unknownOutcome);
  }
  if (response.status !== 201) {
    throw requestError(response.status);
  }
}

function commentHeaders() {
  const csrf = getCsrfToken();
  if (!csrf) {
    throw requestError(403);
  }
  return { "Content-Type": "application/json", "X-CSRFToken": csrf };
}

export async function getCommentCaptchaMode(signal: AbortSignal) {
  const captcha = await fetch(`${BROWSER_COMMENT}/captcha`, { signal, cache: "no-store" });
  if (!captcha.ok) {
    throw requestError(captcha.status);
  }

  const { mode } = (await captcha.json()) as { mode: string };
  if (mode !== "pow" && mode !== "none") {
    throw new Error("Can't verify");
  }
  return mode;
}

export interface CommentProof {
  token: string;
  nonce: number;
  expiresAt: number;
}

export async function verifyComment(postId: number, signal: AbortSignal): Promise<CommentProof> {
  const response = await fetch(`${BROWSER_COMMENT}/challenge`, {
    method: "POST",
    headers: commentHeaders(),
    signal,
    body: JSON.stringify({ post_id: postId }),
  });
  if (!response.ok) {
    throw requestError(response.status);
  }

  const receivedAt = performance.now();
  const serverTime = Date.parse(response.headers.get("Date") ?? "");
  const challenge = (await response.json()) as CommentChallenge;
  const expiresAt = receivedAt + challenge.expires_at * 1000 - (serverTime || Date.now());
  const nonce = await solveCommentChallenge(challenge, signal);
  if (!Number.isFinite(expiresAt) || expiresAt <= performance.now()) {
    throw new Error("Check expired");
  }

  return { token: challenge.token, nonce, expiresAt };
}
