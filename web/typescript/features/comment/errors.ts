const SERVER_ERROR_MESSAGES = {
  not_authenticated: "Sign in again",
  comments_disabled: "Comments closed",
  rate_limited: "Try again soon",
  pow_disabled: "Verification updated, retry",
  post_not_found: "Post not found",
  reply_target_not_found: "Reply target not found",
  captcha_required: "Verify first",
  captcha_invalid: "Check failed, retry",
  captcha_consumed: "Check expired",
  invalid_content: "Enter a valid comment",
  content_too_complex: "Comment too complex",
  captcha_unavailable: "Service unavailable",
  renderer_unavailable: "Service unavailable",
} as const;

export type CommentApiErrorCode = keyof typeof SERVER_ERROR_MESSAGES;

export type CommentErrorCode =
  | CommentApiErrorCode
  | "csrf"
  | "service_unavailable"
  | "unsupported_mode"
  | "unknown_outcome"
  | "network"
  | "unknown";

export const COMMENT_CLOSED_MESSAGE = SERVER_ERROR_MESSAGES.comments_disabled;

export class CommentApiError extends Error {
  readonly code: CommentErrorCode;
  readonly status?: number;

  constructor(
    code: CommentErrorCode,
    message: string,
    options?: {
      status?: number;
      cause?: unknown;
    },
  ) {
    super(message, options?.cause !== undefined ? { cause: options.cause } : undefined);
    this.name = "CommentApiError";
    this.code = code;
    this.status = options?.status;
  }
}

export function isCommentApiError(cause: unknown): cause is CommentApiError {
  return cause instanceof CommentApiError;
}

export function isAbortError(cause: unknown, signal?: AbortSignal): boolean {
  return Boolean(signal?.aborted) || (cause instanceof DOMException && cause.name === "AbortError");
}

export function toCommentApiError(cause: unknown): CommentApiError {
  if (isCommentApiError(cause)) {
    return cause;
  }
  if (cause instanceof TypeError) {
    return new CommentApiError("network", "Network error, retry", { cause });
  }
  if (cause instanceof Error) {
    return new CommentApiError("unknown", cause.message || "Please retry", { cause });
  }
  return new CommentApiError("unknown", "Please retry", { cause });
}

export function formatCommentError(cause: unknown) {
  if (isCommentApiError(cause)) {
    return cause.message;
  }
  return cause instanceof Error && !(cause instanceof TypeError) ? cause.message : "Please retry";
}

async function readServerErrorCode(
  response: Response,
  signal?: AbortSignal,
): Promise<CommentApiErrorCode | undefined> {
  try {
    const text = await response.text();
    if (!text) {
      return undefined;
    }

    const payload = JSON.parse(text) as { code?: unknown } | null;
    if (
      payload &&
      typeof payload === "object" &&
      typeof payload.code === "string" &&
      Object.hasOwn(SERVER_ERROR_MESSAGES, payload.code)
    ) {
      return payload.code as CommentApiErrorCode;
    }
  } catch (cause) {
    if (isAbortError(cause, signal)) {
      throw cause;
    }
  }
  return undefined;
}

export async function parseCommentError(
  response: Response,
  options?: { signal?: AbortSignal; unknownOutcomeOn5xx?: boolean },
): Promise<CommentApiError> {
  const { status } = response;
  const code = await readServerErrorCode(response, options?.signal);
  if (code) {
    return new CommentApiError(code, SERVER_ERROR_MESSAGES[code], { status });
  }

  if (status >= 500 && options?.unknownOutcomeOn5xx) {
    return new CommentApiError("unknown_outcome", "Check if posted", { status });
  }

  switch (status) {
    case 401:
      return new CommentApiError("not_authenticated", SERVER_ERROR_MESSAGES.not_authenticated, {
        status,
      });
    case 403:
      return new CommentApiError("csrf", "Security check expired", { status });
    case 409:
      return new CommentApiError("captcha_consumed", SERVER_ERROR_MESSAGES.captcha_consumed, {
        status,
      });
    case 429:
      return new CommentApiError("rate_limited", SERVER_ERROR_MESSAGES.rate_limited, { status });
    case 503:
      return new CommentApiError("service_unavailable", "Service unavailable", { status });
    default:
      return new CommentApiError("unknown", "Please retry", { status });
  }
}
